import os, gc, uuid, math
from datetime import datetime
import numpy as np
import ezdxf
from weasyprint import HTML as WeasyHTML
from shapely.geometry import Polygon, box
from shapely.affinity import rotate
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPoly

def t_dach(tag, inhalt="", attr=""):
    a = (" " + attr) if attr else ""
    return chr(60) + tag + a + chr(62) + str(inhalt) + chr(60) + "/" + tag + chr(62)

def berechne_dach_flaechen(flaechen_raw, lat, lon, neigung_deg=28.0):
    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    rad = math.radians(neigung_deg)
    ergebnisse = list()
    for idx, pts in enumerate(flaechen_raw):
        if len(pts) < 3:
            continue
        poly_m = Polygon([((p[1] - lon) * m_lon, (p[0] - lat) * m_lat) for p in pts]).buffer(0)
        if poly_m.is_empty or poly_m.area < 2.0:
            continue
        coords = list(poly_m.exterior.coords)[:-1]
        best_l, winkel = -1.0, 0.0
        kanten = list()
        for i in range(len(coords)):
            p1, p2 = coords[i], coords[(i+1)%len(coords)]
            l = math.hypot(p2[0]-p1[0], p2[1]-p1[1])
            kanten.append(round(l, 2))
            if l > best_l:
                best_l, winkel = l, math.degrees(math.atan2(p2[1]-p1[1], p2[0]-p1[0]))
        azimut = (winkel + 180.0) % 360.0
        richtung = "Süd" if (135 <= azimut <= 225) else ("Ost" if (45 <= azimut < 135) else ("West" if (225 < azimut <= 315) else "Nord"))
        faktor_sol = 1.04 if richtung == "Süd" else (0.91 if richtung in ["Ost", "West"] else 0.72)
        grund_fl = poly_m.area
        geneigt_fl = grund_fl / math.cos(rad)
        module_anz = max(1, int((geneigt_fl * 0.78) / 1.95))
        kwp = module_anz * 0.435
        kwh = kwp * 1020.0 * faktor_sol
        ergebnisse.append({"nr": idx + 1, "poly": poly_m, "winkel": winkel, "richtung": richtung, "grund_fl": round(grund_fl, 1), "geneigt_fl": round(geneigt_fl, 1), "module": module_anz, "kwp": round(kwp, 2), "kwh": round(kwh, 0), "kanten": kanten, "neigung": neigung_deg})
    return ergebnisse
def zeichne_dach_plaene(work_dir, flaechen):
    fig, ax = plt.subplots(figsize=(5.6, 4.5), dpi=180)
    for i, f in enumerate(flaechen):
        px, py = f["poly"].exterior.xy
        ax.fill(px, py, facecolor="#FEF3C7", edgecolor="#0F172A", linewidth=1.8)
        cx, cy = f["poly"].centroid.x, f["poly"].centroid.y
        p_lok = rotate(f["poly"], -f["winkel"], origin=(cx, cy))
        x0, y0, x1, y1 = p_lok.bounds
        mx = x0 + 0.65
        while mx + 1.13 <= x1 - 0.65:
            my = y0 + 0.65
            while my + 1.72 <= y1 - 0.65:
                mod = rotate(box(mx, my, mx + 1.13, my + 1.72), f["winkel"], origin=(cx, cy))
                if f["poly"].contains(mod):
                    rx, ry = mod.exterior.xy
                    ax.fill(rx, ry, facecolor="#1E3A8A", edgecolor="#93C5FD", linewidth=0.55, alpha=0.90)
                my += 1.78
            mx += 1.18
        ax.text(cx, cy, f"Dach {f['nr']} ({f['richtung']})\n{f['geneigt_fl']} m² · {f['module']} PV-Module", fontsize=6.5, fontweight="bold", ha="center", va="center", bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#0F172A", alpha=0.92))
        coords = list(f["poly"].exterior.coords)[:-1]
        for k in range(len(coords)):
            p1, p2 = coords[k], coords[(k+1)%len(coords)]
            ax.text((p1[0]+p2[0])/2.0, (p1[1]+p2[1])/2.0, f"{f['kanten'][k]} m", fontsize=6.0, color="#1D4ED8", fontweight="bold", ha="center", va="center", bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.88))
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.15)
    fig.savefig(os.path.join(work_dir, "dach_plan.png"), format="png", facecolor="white"); plt.close(fig); gc.collect()

    fig3, ax3 = plt.subplots(figsize=(5.6, 4.5), dpi=180)
    for i, f in enumerate(flaechen):
        coords = list(f["poly"].exterior.coords)[:-1]
        ys = [p[1] for p in coords]
        y_min = min(ys) if ys else 0.0
        tan_a = math.tan(math.radians(f["neigung"]))
        pts_b = [(p[0], p[1]) for p in coords]
        pts_t = [(p[0] + ((p[1]-y_min)*tan_a)*0.35, p[1] + ((p[1]-y_min)*tan_a)*0.65 + 3.0) for p in coords]
        ax3.add_patch(MplPoly(pts_b, closed=True, facecolor="#94A3B8", edgecolor="#334155", alpha=0.45))
        for k in range(len(coords)):
            w_f = [pts_b[k], pts_b[(k+1)%len(coords)], pts_t[(k+1)%len(coords)], pts_t[k]]
            ax3.add_patch(MplPoly(w_f, closed=True, facecolor="#D4A36A", edgecolor="#5C3A21", linewidth=0.7, alpha=0.85))
        ax3.add_patch(MplPoly(pts_t, closed=True, facecolor="#1E3A8A", edgecolor="#0F172A", linewidth=1.3))
    ax3.autoscale(); ax3.set_aspect("equal"); ax3.axis("off"); plt.tight_layout(pad=0.15)
    fig3.savefig(os.path.join(work_dir, "dach_3d.png"), format="png", facecolor="white"); plt.close(fig3); gc.collect()
def erstelle_dachbericht_logic(body: dict):
    adresse = body.get("adresse", "Dachprojekt")
    lat, lon = float(body.get("lat", 47.095)), float(body.get("lon", 9.475))
    neigung = float(body.get("neigung", 28.0))
    flaechen = berechne_dach_flaechen(body.get("flaechen", list()), lat, lon, neigung)
    auftrag_id = "DB-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 6; msp = doc.modelspace()
    doc.layers.add("01_DACH_TRAUFE", color=3); doc.layers.add("02_DACH_3D", color=1); doc.layers.add("03_PV_MODULE", color=5)
    for f in flaechen:
        coords = list(f["poly"].exterior.coords)
        msp.add_lwpolyline(coords, close=True, dxfattribs={"layer": "01_DACH_TRAUFE"})
        ys = [p[1] for p in coords[:-1]]
        y_min = min(ys) if ys else 0.0
        pts3d = [(float(p[0]), float(p[1]), float(3.0 + (p[1]-y_min)*math.tan(math.radians(neigung)))) for p in coords[:-1]]
        if len(pts3d) >= 3: msp.add_3dface(pts3d[:4], dxfattribs={"layer": "02_DACH_3D"})
    doc.saveas(os.path.join(work_dir, "Dach_3D.dxf"))

    if flaechen: zeichne_dach_plaene(work_dir, flaechen)
    tot_fl, tot_mod, tot_kwp, tot_kwh = sum(f["geneigt_fl"] for f in flaechen), sum(f["module"] for f in flaechen), sum(f["kwp"] for f in flaechen), sum(f["kwh"] for f in flaechen)
    inv_brutto = round((tot_kwp * 1950.0) / 500.0) * 500.0
    foerder = round(tot_kwp * 380.0, 0)
    inv_netto = max(0.0, inv_brutto - foerder)
    ersparnis = round(tot_kwh * 0.25, 0)
    amort = round(inv_netto / max(ersparnis, 1.0), 1)
    datum = datetime.now().strftime("%d.%m.%Y")

    hdr1 = t_dach("div", t_dach("div", "KOLLER HOLZBAU · SOLAR & DACH-CAD", 'class="brand-s"') + t_dach("div", f"Solarpotenzial- & Aufmassstudie | {datum}", 'class="sub-s"') + t_dach("div", "Photovoltaik- & Dachflächenanalyse", 'class="title-s"') + t_dach("div", f"Objektstandort: {adresse}", 'class="addr-s"'), 'class="header-solar"')
    kpis = t_dach("tr", t_dach("td", t_dach("div", f"{tot_fl:.1f} m²", 'class="kpi-val-s"') + t_dach("div", "Dachfläche geneigt", 'class="kpi-lbl-s"'), 'class="kpi-s"') + t_dach("td", t_dach("div", f"{tot_mod} Stk. ({tot_kwp:.1f} kWp)", 'class="kpi-val-s"') + t_dach("div", "PV-Modulleistung", 'class="kpi-lbl-s"'), 'class="kpi-s"') + t_dach("td", t_dach("div", f"{int(tot_kwh):,} kWh/a", 'class="kpi-val-s"') + t_dach("div", "Jahresertrag Solar", 'class="kpi-lbl-s"'), 'class="kpi-s"') + t_dach("td", t_dach("div", f"CHF {int(ersparnis):,}.-/a", 'class="kpi-val-s"') + t_dach("div", "Ertrag / Einsparung", 'class="kpi-lbl-s"'), 'class="kpi-s"'))
    img1 = chr(60) + 'img src="dach_plan.png" style="width:235px;height:195px;"' + chr(62)
    img2 = chr(60) + 'img src="dach_3d.png" style="width:235px;height:195px;"' + chr(62)
    plaene = t_dach("tr", t_dach("td", t_dach("div", "Dach-Aufmassplan & PV-Belegungsraster", 'class="plan-cap-s"') + img1, 'class="plan-box-s"') + t_dach("td", t_dach("div", "3D-Dachmodell & Neigungsgeometrie", 'class="plan-cap-s"') + img2, 'class="plan-box-s"'))
    rows = t_dach("tr", t_dach("th", "Teilfläche") + t_dach("th", "Ausrichtung") + t_dach("th", "Grundriss / Geneigt") + t_dach("th", "Kantenlängen (m)") + t_dach("th", "Module · kWp · kWh/a"))
    for f in flaechen:
        rows += t_dach("tr", t_dach("td", f"Dach {f['nr']}") + t_dach("td", f"{f['richtung']} ({f['neigung']:.0f}°)") + t_dach("td", f"{f['grund_fl']} / {f['geneigt_fl']} m²") + t_dach("td", " · ".join(str(k) for k in f["kanten"])) + t_dach("td", f"{f['module']} Stk. · {f['kwp']} kWp · {int(f['kwh'])} kWh/a"))
    s1 = t_dach("div", hdr1 + t_dach("table", kpis, 'class="kpi-table"') + t_dach("table", plaene, 'class="plan-table"') + t_dach("div", "1. Aufmass- & Solarauswertung nach Dachflächen", 'class="sec-h-s"') + t_dach("table", rows, 'class="reg-table"') + t_dach("div", t_dach("span", "KOLLER HOLZBAU GMBH · Dachsanierung & Photovoltaik") + t_dach("span", "Seite 1 von 2"), 'class="footer-s"'), 'class="page"')

    hdr2 = t_dach("div", t_dach("div", "KOLLER HOLZBAU · SOLAR & DACH-CAD", 'class="brand-s"') + t_dach("div", f"Wirtschaftlichkeit & Systemdaten | {datum}", 'class="sub-s"') + t_dach("div", "Wirtschaftlichkeits- & Ökobilanz-Berechnung", 'class="title-s"') + t_dach("div", f"Objektstandort: {adresse}", 'class="addr-s"'), 'class="header-solar"')
    eco = t_dach("div", t_dach("strong", "Hohe Wirtschaftlichkeit & CO₂-Einsparung: ") + f"Ihre geplante Photovoltaikanlage erzeugt jährlich rund {int(tot_kwh):,} kWh sauberen Solarstrom und spart damit ca. {int(tot_kwh*0.42):,} kg CO₂ pro Jahr ein. Die Amortisationszeit beträgt ca. {amort} Jahre.", 'class="eco-box"')
    w_rows = (
        t_dach("tr", t_dach("th", "Kosten- & Ertragsposition", 'style="width:42%;"') + t_dach("th", "Kalkulationswert (Richtwerte Schweiz)")) +
        t_dach("tr", t_dach("td", t_dach("strong", "PV-Module & Unterkonstruktion")) + t_dach("td", f"{tot_mod} Stk. Monokristalline Glas-Glas-Module à 435 Wp ({tot_kwp:.2f} kWp)")) +
        t_dach("tr", t_dach("td", t_dach("strong", "Investitionskosten brutto (inkl. Montage & Wechselrichter)")) + t_dach("td", f"CHF {int(inv_brutto):,}.00")) +
        t_dach("tr", t_dach("td", t_dach("strong", "Abzüglich Pronovo-Einmalvergütung (KLEIV Bund)")) + t_dach("td", f"- CHF {int(foerder):,}.00")) +
        t_dach("tr", t_dach("td", t_dach("strong", "Netto-Investition nach Förderung")) + t_dach("td", t_dach("strong", f"CHF {int(inv_netto):,}.00"))) +
        t_dach("tr", t_dach("td", t_dach("strong", "Jährlicher Stromertrag & Ersparnis (25 Rp./kWh)")) + t_dach("td", f"{int(tot_kwh):,} kWh/a · CHF {int(ersparnis):,}.00 / Jahr (Amortisation ca. {amort} Jahre)")) +
        t_dach("tr", t_dach("td", t_dach("strong", "3D-CAD & Ausführungsplanung")) + t_dach("td", "Inklusive 3D-DXF-Dachmodell (Dach_3D.dxf) für Zimmerei-Abbund & Spenglerarbeiten"))
    )
    s2 = t_dach("div", hdr2 + eco + t_dach("div", "2. Investitions-, Förder- & Amortisationsrechnung", 'class="sec-h-s"') + t_dach("table", w_rows, 'class="reg-table"') + t_dach("div", t_dach("span", "KOLLER HOLZBAU GMBH · 3D-CAD Dach_3D.dxf inklusive") + t_dach("span", "Seite 2 von 2"), 'class="footer-s"'), 'class="page"')

    vorlage = open("dach_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", (s1 + s2).replace(",", "'")), base_url=work_dir).write_pdf(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))
    return auftrag_id
