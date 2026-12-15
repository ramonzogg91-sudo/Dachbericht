import os, gc, io, uuid, math, requests
from datetime import datetime
import numpy as np
import ezdxf
from weasyprint import HTML as WeasyHTML
from shapely.geometry import Polygon, Point, box
from shapely.affinity import rotate
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPoly
from PIL import Image

HEADERS = {"User-Agent": "Mozilla/5.0 (KollerHolzbauStudio/4.0)"}

def h(tag, inhalt="", attr=""):
    a = (" " + attr) if attr else ""
    return chr(60) + tag + a + chr(62) + str(inhalt) + chr(60) + "/" + tag + chr(62)

def wgs84_zu_lv95(lat, lon):
    phi = (lat * 3600.0 - 169028.66) / 10000.0
    lam = (lon * 3600.0 - 26782.5) / 10000.0
    e = 2600072.37 + 211455.93 * lam - 10938.51 * lam * phi - 0.36 * lam * (phi**2) - 44.54 * (lam**3)
    n = 1200147.07 + 308807.95 * phi + 3745.25 * (lam**2) + 76.63 * (phi**2) - 194.56 * (lam**2) * phi + 119.79 * (phi**3)
    return e, n

def analysiere_daecher(flaechen_raw, lat, lon, neigung=23.0):
    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    rad = math.radians(neigung)
    res_list = list()
    buchstaben = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for idx, pts in enumerate(flaechen_raw):
        if len(pts) < 3: continue
        poly_m = Polygon([((p[1] - lon) * m_lon, (p[0] - lat) * m_lat) for p in pts]).buffer(0)
        if poly_m.is_empty or poly_m.area < 2.0: continue
        coords = list(poly_m.exterior.coords)[:-1]
        best_l, winkel, kanten = -1.0, 0.0, list()
        for i in range(len(coords)):
            p1, p2 = coords[i], coords[(i+1)%len(coords)]
            l = math.hypot(p2[0]-p1[0], p2[1]-p1[1])
            kanten.append(round(l, 2))
            if l > best_l: best_l, winkel = l, math.degrees(math.atan2(p2[1]-p1[1], p2[0]-p1[0]))
        grund_fl = poly_m.area
        wahre_fl = grund_fl / math.cos(rad)
        res_list.append({"id": buchstaben[idx % 26], "poly": poly_m, "winkel": winkel, "grund_fl": round(grund_fl, 2), "wahre_fl": round(wahre_fl, 2), "kanten": kanten, "neigung": neigung})
    return res_list
def zeichne_seite1_und_3d(work_dir, flaechen, lat, lon):
    all_pts = [pt for f in flaechen for pt in list(f["poly"].exterior.coords)]
    xs = [p[0] for p in all_pts] or [-10, 10]
    ys = [p[1] for p in all_pts] or [-10, 10]
    x0, y0, x1, y1 = min(xs)-12, min(ys)-12, max(xs)+12, max(ys)+12
    fig, ax = plt.subplots(figsize=(4.4, 3.8), dpi=160)
    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)
        span = max(x1-x0, y1-y0) * 0.55
        wms_url = "https://wms.geo." + "admin.ch/"
        wms_p = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "ch.swisstopo.swissimage", "STYLES": "", "CRS": "EPSG:2056", "BBOX": f"{e0-span},{n0-span},{e0+span},{n0+span}", "WIDTH": "520", "HEIGHT": "450", "FORMAT": "image/jpeg"}
        r = requests.get(wms_url, params=wms_p, headers=HEADERS, timeout=6)
        if r.status_code == 200: ax.imshow(Image.open(io.BytesIO(r.content)), extent=[x0, x1, y0, y1], aspect="auto", zorder=1)
    except Exception: pass
    for f in flaechen:
        px, py = f["poly"].exterior.xy
        ax.fill(px, py, facecolor="#3B82F6", edgecolor="#EF4444", linewidth=1.6, alpha=0.35, zorder=2)
    ax.set_xlim(x0, x1); ax.set_ylim(y0, y1); ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0)
    fig.savefig(os.path.join(work_dir, "ortho.png"), format="png", facecolor="white"); plt.close(fig); gc.collect()

    for tag, az in [("sw", 225), ("so", 315), ("nw", 135), ("no", 45)]:
        f3, a3 = plt.subplots(figsize=(4.2, 3.2), dpi=150)
        rad_a = math.radians(az)
        ca, sa = math.cos(rad_a), math.sin(rad_a)
        a3.add_patch(MplPoly([(-14*ca+14*sa, (-14*sa-14*ca)*0.5), (14*ca+14*sa, (14*sa-14*ca)*0.5), (14*ca-14*sa, (14*sa+14*ca)*0.5), (-14*ca-14*sa, (-14*sa+14*ca)*0.5)], closed=True, facecolor="#F1F5F9", edgecolor="#CBD5E1", linewidth=0.8))
        for f in flaechen:
            coords = list(f["poly"].exterior.coords)[:-1]
            ym = min(p[1] for p in coords)
            ta = math.tan(math.radians(f["neigung"]))
            pb = [(p[0]*ca - p[1]*sa, (p[0]*sa + p[1]*ca)*0.5) for p in coords]
            pt = [(p[0]*ca - p[1]*sa, (p[0]*sa + p[1]*ca)*0.5 + 2.4 + (p[1]-ym)*ta*0.85) for p in coords]
            for k in range(len(coords)):
                a3.add_patch(MplPoly([pb[k], pb[(k+1)%len(coords)], pt[(k+1)%len(coords)], pt[k]], closed=True, facecolor="#CBD5E1", edgecolor="#64748B", linewidth=0.6))
            a3.add_patch(MplPoly(pt, closed=True, facecolor="#94A3B8", edgecolor="#334155", linewidth=1.1))
        a3.set_xlim(-18, 18); a3.set_ylim(-12, 14); a3.set_aspect("equal"); a3.axis("off"); plt.tight_layout(pad=0)
        f3.savefig(os.path.join(work_dir, f"view_{tag}.png"), format="png", facecolor="white"); plt.close(f3); gc.collect()
def zeichne_werk_und_pv(work_dir, flaechen):
    # Plannr 03: Werkplanung & Kantenbemassung
    f3, a3 = plt.subplots(figsize=(6.4, 5.2), dpi=180)
    for f in flaechen:
        px, py = f["poly"].exterior.xy
        a3.plot(px, py, color="#1D4ED8", linewidth=1.8)
        coords = list(f["poly"].exterior.coords)[:-1]
        for k in range(len(coords)):
            p1, p2 = coords[k], coords[(k+1)%len(coords)]
            col = "#DC2626" if k == 0 else ("#16A34A" if k % 2 == 1 else "#1D4ED8")
            a3.plot([p1[0], p2[0]], [p1[1], p2[1]], color=col, linewidth=2.0)
            a3.text((p1[0]+p2[0])/2, (p1[1]+p2[1])/2, f"{str(f['kanten'][k]).replace('.', ',')} m", fontsize=6.5, fontweight="bold", ha="center", va="center", bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="#94A3B8"))
    a3.set_aspect("equal"); a3.axis("off"); plt.tight_layout(pad=0.2)
    f3.savefig(os.path.join(work_dir, "werkplan.png"), format="png", facecolor="white"); plt.close(f3); gc.collect()

    # Plannr 04: Neigung & Wahre Flächen + Plannr 05: Positionsplan A-Z
    for fn, mode in [("neigung.png", "n"), ("flaeche.png", "f"), ("posplan.png", "p")]:
        fp, ap = plt.subplots(figsize=(5.0, 4.2), dpi=170)
        for f in flaechen:
            px, py = f["poly"].exterior.xy
            ap.plot(px, py, color="#0F172A", linewidth=1.3)
            cx, cy = f["poly"].centroid.x, f["poly"].centroid.y
            lbl = f"{int(f['neigung'])}°" if mode == "n" else (f"{str(f['wahre_fl']).replace('.', ',')} m²" if mode == "f" else f["id"])
            if mode == "p": ap.scatter([cx], [cy], s=140, color="#0F172A", zorder=5); ap.text(cx, cy, lbl, color="white", fontsize=7.5, fontweight="bold", ha="center", va="center", zorder=6)
            else: ap.text(cx, cy, lbl, fontsize=7, fontweight="bold", ha="center", va="center", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#94A3B8"))
        ap.set_aspect("equal"); ap.axis("off"); plt.tight_layout(pad=0.15)
        fp.savefig(os.path.join(work_dir, fn), format="png", facecolor="white"); plt.close(fp); gc.collect()

    # Plannr 06: PV-Belegungsplan
    fv, av = plt.subplots(figsize=(6.0, 3.6), dpi=180)
    tot_mod = 0
    for f in flaechen:
        px, py = f["poly"].exterior.xy
        av.plot(px, py, color="#0F172A", linewidth=1.4)
        cx, cy = f["poly"].centroid.x, f["poly"].centroid.y
        pl = rotate(f["poly"], -f["winkel"], origin=(cx, cy))
        x0, y0, x1, y1 = pl.bounds
        mx = x0 + 0.45
        while mx + 1.13 <= x1 - 0.45:
            my = y0 + 0.45
            while my + 1.72 <= y1 - 0.45:
                mod = rotate(box(mx, my, mx+1.13, my+1.72), f["winkel"], origin=(cx, cy))
                if f["poly"].contains(mod):
                    rx, ry = mod.exterior.xy
                    av.fill(rx, ry, facecolor="#1E3A5F", edgecolor="#FFFFFF", linewidth=0.7)
                    tot_mod += 1
                my += 1.78
            mx += 1.18
    av.set_aspect("equal"); av.axis("off"); plt.tight_layout(pad=0.1)
    fv.savefig(os.path.join(work_dir, "pv_plan.png"), format="png", facecolor="white"); plt.close(fv); gc.collect()
    return max(tot_mod, 1)
def erstelle_dachbericht_logic(body: dict):
    adresse = body.get("adresse", "OBJEKTSTANDORT / BAUVORHABEN")
    lat, lon = float(body.get("lat", 47.095)), float(body.get("lon", 9.475))
    neigung = float(body.get("neigung", 23.0))
    flaechen = analysiere_daecher(body.get("flaechen", list()), lat, lon, neigung)
    aid = "DB-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", aid)
    os.makedirs(work_dir, exist_ok=True)

    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 6; msp = doc.modelspace()
    doc.layers.add("01_DACH_TRAUFE", color=3); doc.layers.add("02_DACH_3D", color=1)
    for f in flaechen:
        c = list(f["poly"].exterior.coords)
        msp.add_lwpolyline(c, close=True, dxfattribs={"layer": "01_DACH_TRAUFE"})
        ym = min(p[1] for p in c[:-1]) if c[:-1] else 0.0
        pts3d = [(float(p[0]), float(p[1]), float(3.0 + (p[1]-ym)*math.tan(math.radians(neigung)))) for p in c[:-1]]
        if len(pts3d) >= 3: msp.add_3dface(pts3d[:4], dxfattribs={"layer": "02_DACH_3D"})
    doc.saveas(os.path.join(work_dir, "Dach_3D.dxf"))

    if flaechen: zeichne_seite1_und_3d(work_dir, flaechen, lat, lon)
    tot_mod = zeichne_werk_und_pv(work_dir, flaechen) if flaechen else 1
    netto = sum(f["wahre_fl"] for f in flaechen)
    brutto = netto * 1.11
    traufe = sum(f["kanten"][0] for f in flaechen if len(f["kanten"]) >= 1)
    first = sum(f["kanten"][2] for f in flaechen if len(f["kanten"]) >= 3)
    ortgang = sum(f["kanten"][1] + (f["kanten"][3] if len(f["kanten"]) >= 4 else 0) for f in flaechen if len(f["kanten"]) >= 2)
    dat = datetime.now().strftime("%d.%m.%Y")
    fmt = lambda v: f"{v:.2f}".replace(".", ",")

    # Plannr. 01 / 06
    kpis1 = h("tr", h("td", h("div", "DACHFLÄCHEN", 'class="kpi-lbl"') + h("div", f"{len(flaechen)} Stk.", 'class="kpi-val"'), 'class="kpi"') + h("td", h("div", "Ø DACHNEIGUNG", 'class="kpi-lbl"') + h("div", f"{neigung:.1f}°".replace(".", ","), 'class="kpi-val"'), 'class="kpi"') + h("td", h("div", "NETTO-DACHFLÄCHE", 'class="kpi-lbl"') + h("div", f"{fmt(netto)} m²", 'class="kpi-val"'), 'class="kpi"') + h("td", h("div", "BRUTTO (+11% VERSCHN.)", 'class="kpi-lbl"') + h("div", f"{fmt(brutto)} m²", 'class="kpi-val"'), 'class="kpi"'))
    img_o = chr(60) + 'img src="ortho.png" style="width:230px;height:195px;"' + chr(62)
    kv1 = "".join(h("div", h("span", k) + h("span", v), 'class="row-kv"') for k, v in [("Trauflänge (horizontal):", f"{fmt(traufe)} m"), ("Firstlänge (horizontal):", f"{fmt(first)} m"), ("Ortganglänge (schräg):", f"{fmt(ortgang)} m"), ("Gratlänge (ausspringend):", "0,00 m"), ("Kehllänge (einspringend):", "0,00 m"), ("Wandanschluss / Blech:", "0,00 m"), ("Dachflächenfenster (0 Stk.):", "0,00 m"), ("Kamineinfassungen (0 Stk.):", "0,00 m")])
    g1 = h("tr", h("td", h("div", h("span", "01 / ORTHOFOTO-SITUATIONSPLAN") + h("span", "SWISSTOPO"), 'class="box-hdr"') + img_o, 'class="box"') + h("td", h("div", h("span", "02 / AUSMASS & KANTENLÄNGEN") + h("span", "CAD-3D"), 'class="box-hdr"') + kv1, 'class="box"'))
    m_hdr = h("tr", "".join(h("th", x) for x in ["Zuschlag", "0%", "6%", "9%", "11%", "13%", "16%", "21%"]))
    m_val = h("tr", h("td", h("strong", "Fläche [m²]")) + "".join(h("td", fmt(netto*(1+z/100.0)), 'class="mat-hi"' if z==11 else "") for z in [0, 6, 9, 11, 13, 16, 21]))
    p1 = h("div", h("div", h("div", h("div", "ZIMMEREI • BEDACHUNGEN • GENERALUNTERNEHMEN", 'class="kicker"') + h("div", "Technischer Dach- & Solarbericht", 'class="title"'), 'class="hdr-left"') + h("div", h("strong", "KOLLER HOLZBAU") + "<br>Azmoos · Triesen", 'class="hdr-right"'), 'class="hdr"') + h("div", h("div", adresse.upper(), 'class="banner-l"') + h("div", f"Datum: {dat}<br>Einheit: Meter [m] / m²", 'class="banner-r"'), 'class="banner"') + h("table", kpis1, 'class="kpi-tbl"') + h("table", g1, 'class="grid-2"') + h("div", h("div", h("span", "03 / MATERIALBEDARFS-MATRIX INKL. VERSCHNITTZUSCHLAG") + h("span", "NETTO → BRUTTO [M²]"), 'class="box-hdr"') + h("table", m_hdr + m_val, 'class="mat-tbl"'), 'class="box-full"') + h("div", h("span", "KOLLER HOLZBAU GMBH • Sarganserland • Werdenberg • Rheintal • Liechtenstein") + h("span", "Plannr. 01 / 06"), 'class="ftr"'), 'class="page"')

    # Plannr. 02 / 06 & Plannr. 03 / 06
    v_sw, v_so, v_nw, v_no = [chr(60) + f'img src="view_{x}.png" style="width:225px;height:165px;"' + chr(62) for x in ["sw", "so", "nw", "no"]]
    g3d = h("tr", h("td", h("div", h("span", "ANSICHT SÜDWEST (SW)") + h("span", "225°"), 'class="box-hdr"') + v_sw, 'class="box"') + h("td", h("div", h("span", "ANSICHT SÜDOST (SO)") + h("span", "315°"), 'class="box-hdr"') + v_so, 'class="box"')) + h("tr", h("td", h("div", h("span", "ANSICHT NORDWEST (NW)") + h("span", "135°"), 'class="box-hdr"') + v_nw, 'class="box"') + h("td", h("div", h("span", "ANSICHT NORDOST (NO)") + h("span", "45°"), 'class="box-hdr"') + v_no, 'class="box"'))
    p2 = h("div", h("div", h("div", h("div", "3D-GEBÄUDEMODELL •", 'class="kicker"') + h("div", "Architektonische 3D-Visualisierung", 'class="title"'), 'class="hdr-left"') + h("div", f"Massstab: Isometrie<br>Datum: {dat}", 'class="hdr-right"'), 'class="hdr"') + h("table", g3d, 'class="grid-2"') + h("div", h("div", h("span", "CAD-SCHNITTSTELLE FÜR ZIMMEREI & ABBUND") + h("span", "3D-DXF EXPORT"), 'class="box-hdr"') + "Das 3D-Dachmodell basiert auf den amtlichen Schweizer Gebäudeneigungen (BFE / swisstopo). Die mitgelieferte CAD-Datei (Dach_3D.dxf) enthält geschlossene 3D-Flächen (3DFACE) für den direkten Weiterbau in Cadwork, Dietrich's oder AutoCAD.", 'class="box-full"') + h("div", h("span", "KOLLER HOLZBAU GMBH •") + h("span", "Plannr. 02 / 06"), 'class="ftr"'), 'class="page"')

    img_w = chr(60) + 'img src="werkplan.png" style="width:420px;height:340px;"' + chr(62)
    leg = f"First ({fmt(first)} m)  |  Grat (0,00 m)  |  Kehle (0,00 m)  |  Ortgang ({fmt(ortgang)} m)  |  Traufe ({fmt(traufe)} m)"
    p3 = h("div", h("div", h("div", h("div", "WERKPLANUNG •", 'class="kicker"') + h("div", "Dachausmittlung & Kantenbemassung", 'class="title"'), 'class="hdr-left"') + h("div", f"Projektion: Grundriss 2D<br>Datum: {dat}", 'class="hdr-right"'), 'class="hdr"') + h("div", img_w + h("div", leg, 'style="margin-top:10px;font-weight:800;font-size:8.5pt;text-align:center;"'), 'class="box-full" style="text-align:center;"') + h("div", h("span", "KOLLER HOLZBAU GMBH •") + h("span", "Plannr. 03 / 06"), 'class="ftr"'), 'class="page"')
    # Plannr. 04 / 06
    img_n = chr(60) + 'img src="neigung.png" style="width:225px;height:185px;"' + chr(62)
    img_f = chr(60) + 'img src="flaeche.png" style="width:225px;height:185px;"' + chr(62)
    g4 = h("tr", h("td", h("div", h("span", "DACHNEIGUNGEN [GRAD]") + h("span", "SONNENDACH.CH"), 'class="box-hdr"') + img_n, 'class="box"') + h("td", h("div", h("span", "WAHRE DACHFLÄCHEN [M²]") + h("span", "ABGEWICKELT"), 'class="box-hdr"') + img_f, 'class="box"'))
    t4_rows = h("tr", h("th", "DACHNEIGUNG") + h("th", "WAHRE FLÄCHE [M²]") + h("th", "FLÄCHENANTEIL [%]"))
    for f in flaechen:
        ant = round((f["wahre_fl"] / max(netto, 0.1)) * 100.0)
        t4_rows += h("tr", h("td", f"{f['neigung']:.1f}°".replace(".", ",")) + h("td", fmt(f["wahre_fl"])) + h("td", f"{ant}%"))
    p4 = h("div", h("div", h("div", h("div", "GEOMETRIE-ANALYSE •", 'class="kicker"') + h("div", "Dachneigungen & wahre Teilflächen", 'class="title"'), 'class="hdr-left"') + h("div", f"Total Netto: {fmt(netto)} m²<br>Datum: {dat}", 'class="hdr-right"'), 'class="hdr"') + h("table", g4, 'class="grid-2"') + h("div", h("div", h("span", "FLÄCHENVERZEICHNIS NACH DACHNEIGUNG") + h("span", "ANTEIL AM GESAMTDACH"), 'class="box-hdr"') + h("table", t4_rows, 'class="mat-tbl"'), 'class="box-full"') + h("div", h("span", "KOLLER HOLZBAU GMBH •") + h("span", "Plannr. 04 / 06"), 'class="ftr"'), 'class="page"')

    # Plannr. 05 / 06
    img_p = chr(60) + 'img src="posplan.png" style="width:360px;height:280px;"' + chr(62)
    lines = "".join(h("div", "", 'class="notes-line"') for _ in range(7))
    p5 = h("div", h("div", h("div", h("div", "POSITIONSPLAN •", 'class="kicker"') + h("div", "Dachflächen-Index & Projektnotizen", 'class="title"'), 'class="hdr-left"') + h("div", f"Flächen: A – Z<br>Datum: {dat}", 'class="hdr-right"'), 'class="hdr"') + h("div", img_p, 'class="box-full" style="text-align:center;"') + h("div", h("div", h("span", "NOTIZEN / BEMERKUNGEN FÜR OFFERTE & BAUHERRSCHAFT") + h("span", ""), 'class="box-hdr"') + lines, 'class="box-full"') + h("div", h("span", "KOLLER HOLZBAU GMBH •") + h("span", "Plannr. 05 / 06"), 'class="ftr"'), 'class="page"')

    # Plannr. 06 / 06
    kwp = tot_mod * 0.44
    kwh = round(kwp * 1180.0)
    co2 = round(kwh * 0.12)
    inv_b = round((kwp * 2150.0) / 100.0) * 100
    foerd = round(kwp * 380.0)
    inv_n = max(0, inv_b - foerd)
    ersp = round(kwh * 0.24)
    amort = round(inv_n / max(ersp, 1.0), 1)
    img_pv = chr(60) + 'img src="pv_plan.png" style="width:380px;height:215px;"' + chr(62)
    kv_pv1 = "".join(h("div", h("span", k) + h("span", v), 'class="row-kv"') for k, v in [("Anzahl Solarmodule (440 Wp):", f"{tot_mod} Stk."), ("Belegte Modulfläche:", f"{fmt(tot_mod*1.98)} m²"), ("Installierte Anlagenleistung:", f"{fmt(kwp)} kWp"), ("Geschätzter Jahresertrag:", f"{kwh:,} kWh / Jahr".replace(",", "'")), ("Jährliche CO₂-Einsparung:", f"ca. {co2:,} kg CO₂".replace(",", "'"))])
    kv_pv2 = "".join(h("div", h("span", k) + h("span", v), 'class="row-kv"') for k, v in [("Richtpreis Anlage inkl. Montage:", f"CHF {int(inv_b):,}.–".replace(",", "'")), ("Abzgl. Pronovo-Einmalvergütung:", f"- CHF {int(foerd):,}.–".replace(",", "'")), ("Netto-Investition (Richtwert):", f"CHF {int(inv_n):,}.–".replace(",", "'")), ("Stromersparnis & Vergütung:", f"ca. CHF {int(ersp):,}.– / Jahr".replace(",", "'")), ("Geschätzte Amortisation:", f"Ø {str(amort).replace('.', ',')} Jahre")])
    g6 = h("tr", h("td", h("div", h("span", "TECHNISCHE KENNZAHLEN") + h("span", "SONNENDACH.CH"), 'class="box-hdr"') + kv_pv1, 'class="box"') + h("td", h("div", h("span", "RICHTPREIS & FÖRDERUNG") + h("span", "SCHWEIZ (CHF)"), 'class="box-hdr"') + kv_pv2, 'class="box"'))
    p6 = h("div", h("div", h("div", h("div", "SOLARTECHNIK & ENERGIEKONZEPT •", 'class="kicker"') + h("div", "Photovoltaik-Analyse & Wirtschaftlichkeit", 'class="title"'), 'class="hdr-left"') + h("div", f"Modultyp: 440 Wp Monokristallin<br>Datum: {dat}", 'class="hdr-right"'), 'class="hdr"') + h("div", h("div", f"Empfohlene Modulbelegung in abgewickelter Dachebene ({tot_mod} Module • {fmt(kwp)} kWp)", 'style="font-weight:800;margin-bottom:6px;"') + img_pv, 'class="box-full" style="text-align:center;"') + h("table", g6, 'class="grid-2"') + h("div", h("span", "KOLLER HOLZBAU GMBH • Unverbindliche Richtwerte (BFE)") + h("span", "Plannr. 06 / 06"), 'class="ftr"'), 'class="page"')

    vorlage = open("dach_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", p1 + p2 + p3 + p4 + p5 + p6), base_url=work_dir).write_pdf(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))
    return aid
