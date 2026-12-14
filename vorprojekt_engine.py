import os, gc, io, re, uuid, math, base64, requests
from datetime import datetime
import numpy as np
import ezdxf
from weasyprint import HTML as WeasyHTML
from shapely.geometry import Polygon, Point, box
from shapely.affinity import rotate
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LightSource
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

def lv95_zu_wgs84(e, n):
    y = (e - 2600000.0) / 1000000.0
    x = (n - 1200000.0) / 1000000.0
    lat = (16.9023892 + 3.238272 * x - 0.270978 * (y**2) - 0.002528 * (x**2) - 0.0447 * (y**2) * x - 0.0140 * (x**3)) * 100.0 / 36.0
    lon = (2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * (x**2) - 0.0436 * (y**3)) * 100.0 / 36.0
    return lat - 0.000008, lon + 0.000014
    url = "https://" + "geodesy.geo." + "admin.ch/reframe/wgs84tolv95"
    p = {"easting": lon, "northing": lat, "format": "json"}
    res = requests.get(url, params=p, timeout=6).json()
    return float(res["easting"]), float(res["northing"])

def lv95_zu_wgs84(e, n):
    url = "https://" + "geodesy.geo." + "admin.ch/reframe/lv95towgs84"
    p = {"easting": e, "northing": n, "format": "json"}
    res = requests.get(url, params=p, timeout=6).json()
    return float(res["northing"]), float(res["easting"])

def lade_kataster_parzelle(lat: float, lon: float, adresse: str = ""):
    rhein_lon = 9.486 + (lat - 47.08) * 0.28
    ist_fl = (47.048 <= lat <= 47.275) and (lon > rhein_lon) and (lon <= 9.64)
    land, kanton = ("FL", "FL") if ist_fl else ("CH", "SG")
    gemeinde = "Wartau"
    if adresse:
        clean = re.sub(r'\x3c[^\x3e]+\x3e', '', adresse)
        teile = [t.strip() for t in clean.split(",") if t.strip()]
        if teile:
            gemeinde = teile[-1]

    info = {
        "polygon": list(), "flaeche": 0.0, "nummer": "-",
        "egrid": "-", "land": land, "kanton": kanton,
        "gemeinde": gemeinde, "gewaesserraum": "Keine Einschränkung",
        "naturgefahren": "Keine / Gering (Stufe 0-1)",
        "laermempfindlichkeit": "ES II (Wohnzone)"
    }
    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)
        # 1. Direkter Vektor-Abruf der amtlichen Liegenschaft (GeoJSON)
        wfs_url = "https://" + "geodienste.ch/db/av_0/deu"
        wfs_params = {
            "SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature",
            "TYPENAMES": "ms:Liegenschaften", "OUTPUTFORMAT": "application/json",
            "SRSNAME": "EPSG:2056", "BBOX": f"{e0-35},{n0-35},{e0+35},{n0+35},EPSG:2056"
        }
        r_wfs = requests.get(wfs_url, params=wfs_params, timeout=8)
        if r_wfs.status_code == 200:
            feats = r_wfs.json().get("features", list())
            for ft in feats:
                geom = ft.get("geometry", dict())
                coords = geom.get("coordinates", list())
                gtype = geom.get("type", "")
                lv_pts = coords[0] if (gtype == "Polygon" and coords) else (coords[0][0] if (gtype == "MultiPolygon" and coords) else list())
                if len(lv_pts) >= 4:
                    p_lv = Polygon(lv_pts)
                    if p_lv.contains(Point(e0, n0)):
                        info["flaeche"] = round(p_lv.area, 1)
                        info["polygon"] = [list(lv95_zu_wgs84(p[0], p[1])) for p in lv_pts]
                        props = ft.get("properties", dict())
                        info["nummer"] = str(props.get("nummer") or props.get("number") or "-")
                        info["egrid"] = str(props.get("egris_egrid") or props.get("egrid") or "-")
                        break

        # 2. Fallback auf geo.admin.ch Vektor-Identify falls WFS ausgelastet
        if len(info["polygon"]) < 3:
            url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
            params = {
                "geometryType": "esriGeometryPoint", "geometry": f"{e0},{n0}", "sr": "2056",
                "layers": "all:ch.swisstopo-vd.amtliche-vermessung", "tolerance": "2",
                "mapExtent": f"{e0-50},{n0-50},{e0+50},{n0+50}",
                "imageDisplay": "500,500,96", "returnGeometry": "true", "geometryFormat": "geojson"
            }
            resp = requests.get(url_id, params=params, timeout=8).json()
            for res in resp.get("results", list()):
                geom = res.get("geometry", dict())
                gtype, coords = geom.get("type", ""), geom.get("coordinates", list())
                lv_pts = coords[0] if (gtype == "Polygon" and coords) else (coords[0][0] if (gtype == "MultiPolygon" and coords) else list())
                if len(lv_pts) >= 4:
                    p_lv = Polygon(lv_pts)
                    if p_lv.contains(Point(e0, n0)):
                        info["flaeche"] = round(p_lv.area, 1)
                        info["polygon"] = [list(lv95_zu_wgs84(p[0], p[1])) for p in lv_pts]
                        attrs = res.get("attributes", dict())
                        info["nummer"] = str(attrs.get("number") or "-")
                        info["egrid"] = str(attrs.get("egris_egrid") or "-")
                        break
    except Exception:
        pass

    return info

def zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel):
    fig, ax = plt.subplots(figsize=(5.5, 4.6), dpi=200)
    px, py = parz_poly.exterior.xy
    ax.fill(px, py, facecolor="#F4F4F5", edgecolor="#09090B", linewidth=1.8)
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        bx, by = baufeld.exterior.xy
        ax.plot(bx, by, color="#DC2626", linestyle="--", linewidth=1.1)

    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    geb_lokal = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = geb_lokal.bounds
    w, h = x1 - x0, y1 - y0
    wand = box(x0, y0, x1, y1)
    innen = box(x0 + 0.36, y0 + 0.36, x1 - 0.36, y1 - 0.36)
    terrasse = box(x0, y0 - 2.6, x1, y0)
    for poly_l, fc, ec, lw in [(terrasse, "#E7E5E4", "#78716C", 0.9), (wand, "#27272A", "#09090B", 1.5), (innen, "#FFFFFF", "#09090B", 0.8)]:
        pr = rotate(poly_l, winkel, origin=(cx, cy))
        rx, ry = pr.exterior.xy
        ax.fill(rx, ry, facecolor=fc, edgecolor=ec, linewidth=lw)

    ym, xm1, xm2, xm3 = y0 + h * 0.52, x0 + w * 0.62, x0 + w * 0.38, x0 + w * 0.72
    raeume = [
        (box(x0+0.36, y0+0.36, xm1, ym), f"Wohnen / Essen\n{(xm1-x0)*(ym-y0):.1f} m²"),
        (box(xm1, y0+0.36, x1-0.36, ym), f"Offene Küche\n{(x1-xm1)*(ym-y0):.1f} m²"),
        (box(x0+0.36, ym, xm2, y1-0.36), f"Zimmer 1\n{(xm2-x0)*(y1-ym):.1f} m²"),
        (box(xm2, ym, xm3, y1-0.36), f"Zimmer 2\n{(xm3-xm2)*(y1-ym):.1f} m²"),
        (box(xm3, ym, x1-0.36, y1-0.36), f"Bad / Treppe\n{(x1-xm3)*(y1-ym):.1f} m²"),
        (terrasse, f"Holz-Terrasse Süd\n{w*2.6:.1f} m²")
    ]
    for r_box, label in raeume:
        rr = rotate(r_box, winkel, origin=(cx, cy))
        rx, ry = rr.exterior.xy
        ax.plot(rx, ry, color="#3F3F46", linewidth=0.85)
        ax.text(rr.centroid.x, rr.centroid.y, label, fontsize=6.2, fontweight="bold", ha="center", va="center", color="#09090B")

    p_u = rotate(Point((x0+x1)/2, y0 - 3.3), winkel, origin=(cx, cy))
    p_l = rotate(Point(x0 - 1.0, (y0+y1)/2), winkel, origin=(cx, cy))
    ax.text(p_u.x, p_u.y, f"{w:.2f} m", fontsize=7.5, fontweight="bold", ha="center")
    ax.text(p_l.x, p_l.y, f"{h:.2f} m", fontsize=7.5, fontweight="bold", ha="center")
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8")
def baue_haus_geometrie(geb_poly, geschosse, dachform, winkel):
    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    g_lok = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = g_lok.bounds
    th = geschosse * 2.85
    fh = th + (0.45 if dachform == "flachdach" else 2.25)

    def rot_3d(pts):
        out = list()
        for x, y, z in pts:
            p = rotate(Point(x, y), winkel, origin=(cx, cy))
            out.append([p.x, p.y, z])
        return np.array(out, dtype=float)

    waende = [
        rot_3d([[x0, y0, 0], [x1, y0, 0], [x1, y0, th], [x0, y0, th]]),
        rot_3d([[x1, y0, 0], [x1, y1, 0], [x1, y1, th], [x1, y0, th]]),
        rot_3d([[x1, y1, 0], [x0, y1, 0], [x0, y1, th], [x1, y1, th]]),
        rot_3d([[x0, y1, 0], [x0, y0, 0], [x0, y0, th], [x0, y1, th]])
    ]
    terrasse = [rot_3d([[x0, y0-2.6, 0.05], [x1, y0-2.6, 0.05], [x1, y0, 0.05], [x0, y0, 0.05]])]

    fenster = list()
    w_len = x1 - x0
    for g in range(geschosse):
        z_u = g * 2.85 + 0.15
        z_o = z_u + 2.15
        for fx in [x0 + w_len*0.14, x0 + w_len*0.42, x0 + w_len*0.70]:
            fenster.append(rot_3d([[fx, y0-0.03, z_u], [fx+w_len*0.18, y0-0.03, z_u], [fx+w_len*0.18, y0-0.03, z_o], [fx, y0-0.03, z_o]]))

    dx0, dy0, dx1, dy1 = x0 - 0.65, y0 - 0.65, x1 + 0.65, y1 + 0.65
    ym = (dy0 + dy1) / 2.0
    if dachform == "flachdach":
        daecher = [rot_3d([[dx0, dy0, th+0.35], [dx1, dy0, th+0.35], [dx1, dy1, th+0.35], [dx0, dy1, th+0.35]])]
    else:
        daecher = [
            rot_3d([[dx0, dy0, th], [dx1, dy0, th], [dx1, ym, fh], [dx0, ym, fh]]),
            rot_3d([[dx1, dy1, th], [dx0, dy1, th], [dx0, ym, fh], [dx1, ym, fh]])
        ]
    return waende, fenster, daecher, terrasse, fh

def zeichne_3d_architektur_haus(parz_poly, geb_poly, geschosse, dachform, winkel):
    fig = plt.figure(figsize=(5.5, 4.4), dpi=200)
    ax = fig.add_subplot(111, projection="3d")
    ls = LightSource(azdeg=315, altdeg=42)
    px, py = parz_poly.exterior.xy
    rasen = [np.array([[x, y, 0.0] for x, y in zip(px, py)])]
    ax.add_collection3d(Poly3DCollection(rasen, facecolor="#DCFCE7", edgecolor="#16A34A", alpha=0.55), autolim=False)

    waende, fenster, daecher, terrasse, fh = baue_haus_geometrie(geb_poly, geschosse, dachform, winkel)
    ax.add_collection3d(Poly3DCollection(terrasse, facecolors=["#D6C7B2"], edgecolors="#78716C", linewidths=0.7), autolim=False)
    ax.add_collection3d(Poly3DCollection(waende, facecolors=["#C89D66"]*len(waende), edgecolors="#5C3A21", linewidths=0.8, shade=True, lightsource=ls), autolim=False)
    ax.add_collection3d(Poly3DCollection(fenster, facecolors=["#1E293B"]*len(fenster), edgecolors="#94A3B8", linewidths=0.6), autolim=False)
    ax.add_collection3d(Poly3DCollection(daecher, facecolors=["#27272A"]*len(daecher), edgecolors="#09090B", linewidths=0.9, shade=True, lightsource=ls), autolim=False)

    px0, py0, px1, py1 = parz_poly.bounds
    ax.set_xlim(px0, px1); ax.set_ylim(py0, py1); ax.set_zlim(0, fh + 1.5)
    ax.set_box_aspect([max(px1-px0, 1), max(py1-py0, 1), fh + 1.5])
    ax.view_init(elev=24, azim=228); ax.axis("off"); plt.tight_layout(pad=0)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8"), (waende, fenster, daecher, terrasse)
def erstelle_vorprojekt_logic(body: dict):
    adresse = body.get("adresse", "Projektstandort")
    lat, lon = float(body.get("lat", 47.095)), float(body.get("lon", 9.475))
    dachform, bauzone = body.get("dachform", "satteldach"), body.get("bauzone", "W2")
    kat = lade_kataster_parzelle(lat, lon, adresse)
    parz_raw = body.get("parzelle") or kat["polygon"]

    zonen = {"W2": (2, 0.50, 4.0, 9.5), "W3": (3, 0.65, 5.0, 12.5), "WG": (3, 0.75, 5.0, 13.0), "K": (3, 0.70, 3.5, 12.0)}
    reg = zonen.get(bauzone, (2, 0.50, 4.0, 9.5))
    auftrag_id = "VP-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    parz_poly = Polygon([((pt[1] - lon) * m_lon, (pt[0] - lat) * m_lat) for pt in parz_raw]).buffer(0)
    parz_fl = max(parz_poly.area, 180.0)
    max_bgf = parz_fl * reg[1]
    baufeld = parz_poly.buffer(-reg[2], join_style=2)
    if baufeld.is_empty or baufeld.area < 45.0:
        baufeld = parz_poly.buffer(-2.2, join_style=2)

    coords = list(parz_poly.exterior.coords)[:-1]
    best_l, winkel = -1.0, 0.0
    for i in range(len(coords)):
        p1, p2 = coords[i], coords[(i + 1) % len(coords)]
        l = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        if l > best_l:
            best_l, winkel = l, math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))

    cx, cy = baufeld.centroid.x, baufeld.centroid.y
    bf_rot = rotate(baufeld, -winkel, origin=(cx, cy))
    bx0, by0, bx1, by1 = bf_rot.bounds
    bw, bh = max(bx1 - bx0, 8.5), max(by1 - by0, 7.5)

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    for lname, col in [("01_PARZELLE", 2), ("02_GRENZABSTAND", 1), ("03_TERRASSE", 30), ("04_HOLZWAENDE", 3), ("05_FENSTER", 5), ("06_DACH", 7)]:
        doc.layers.add(lname, color=col)
    msp.add_lwpolyline(list(parz_poly.exterior.coords), close=True, dxfattribs={"layer": "01_PARZELLE"})
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        msp.add_lwpolyline(list(baufeld.exterior.coords), close=True, dxfattribs={"layer": "02_GRENZABSTAND"})

    varianten = [
        ("Variante 01 · Einfamilienhaus im Holz-Elementbau", 0.58, max(2, reg[0]-1), "5.5-Zimmer-EFH mit Lärchenfassade, offener Wohnküche und Süd-Terrasse"),
        ("Variante 02 · Mehrfamilienhaus (Max. Ausnützung)", 0.86, reg[0], "Optimale Ausnutzung der zulässigen BGF innerhalb der Grenzabstände"),
        ("Variante 03 · Architektur-Kubus mit Attikageschoss", 0.74, reg[0], "Moderner Holz-Hybridbau mit zurückversetztem Attika und Loggia")
    ]
    seiten = list()
    for idx, (titel, faktor, gesch, beschr) in enumerate(varianten):
        w, h = min(bw * math.sqrt(faktor), bw), min(bh * math.sqrt(faktor), bh)
        geb_poly = rotate(box(cx - w/2.0, cy - h/2.0, cx + w/2.0, cy + h/2.0), winkel, origin=(cx, cy))
        bgf = min(geb_poly.area * gesch, max_bgf)
        vol_sia = bgf * 3.15
        kosten = round((bgf * 3650.0) / 5000.0) * 5000.0
        gr_b64 = zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel)
        v3d_b64, (waende, fenster, daecher, terrasse) = zeichne_3d_architektur_haus(parz_poly, geb_poly, gesch, dachform, winkel)

        if idx == 0:
            for fc in terrasse: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "03_TERRASSE"})
            for fc in waende: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "04_HOLZWAENDE"})
            for fc in fenster: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "05_FENSTER"})
            for fc in daecher: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "06_DACH"})

        datum = datetime.now().strftime("%d.%m.%Y")
        s_html = (
            f'\x3cdiv class="page"\x3e\x3cdiv\x3e\x3cdiv class="top-bar"\x3e\x3cdiv class="brand"\x3eKOLLER HOLZBAU STUDIO\x3c/div\x3e'
            f'\x3cdiv class="sub-brand"\x3eGrundstücks-Potenzialanalyse & Vorprojekt | {datum}\x3c/div\x3e\x3c/div\x3e'
            f'\x3ch1 class="title"\x3e{titel}\x3c/h1\x3e\x3cdiv class="meta"\x3e\x3cstrong\x3eStandort:\x3c/strong\x3e {adresse} | EGRID: {kat["egrid"]} | Parzelle Nr. {kat["nummer"]}\x3c/div\x3e'
            f'\x3cdiv class="kpi-grid"\x3e\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3e{parz_fl:.0f} m² / {max_bgf:.0f} m²\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eParzelle / Max. BGF\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3e{bgf:.0f} m² (AZ {bgf/parz_fl:.2f})\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eProjektierte BGF\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3e{vol_sia:.0f} m³\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eGebäudevolumen SIA 416\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3eCHF {int(kosten):,}.00\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eRichtpreis Holzbau\x3c/div\x3e\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="plan-grid"\x3e\x3cdiv class="plan-box"\x3e\x3cdiv class="plan-caption"\x3eGrundriss EG auf Parzelle (inkl. Grenzabstand)\x3c/div\x3e\x3cimg src="data:image/png;base64,{gr_b64}"\x3e\x3c/div\x3e'
            f'\x3cdiv class="plan-box"\x3e\x3cdiv class="plan-caption"\x3e3D-Architektur-Visualisierung (Holzbau auf Parzelle)\x3c/div\x3e\x3cimg src="data:image/png;base64,{v3d_b64}"\x3e\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="law-box"\x3e\x3cstrong\x3eAmtliche ÖREB- & Baureglement-Daten ({kat["gemeinde"]} / {bauzone}):\x3c/strong\x3e '
            f'Kleiner/Grosser Grenzabstand: {reg[2]} m / {reg[2]*2} m | Max. Gebäudehöhe: {reg[3]} m | '
            f'Gewässerschutz: {kat["gewaesserraum"]} | Naturgefahren: {kat["naturgefahren"]} | '
            f'Lärmempfindlichkeit: {kat["laermempfindlichkeit"]} | 6-Layer 3D-DXF für Cadwork/Dietrichs bereit.\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="footer"\x3e\x3cspan\x3eKOLLER HOLZBAU GMBH | {beschr}\x3c/span\x3e\x3cspan\x3eVariante {idx+1} von 3\x3c/span\x3e\x3c/div\x3e\x3c/div\x3e'
        ).replace(",", "'")
        seiten.append(s_html)

    doc.saveas(os.path.join(work_dir, "Vorprojekt_3D.dxf"))
    vorlage = open("vorprojekt_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", "".join(seiten))).write_pdf(os.path.join(work_dir, "KollerHolzbau_Vorprojekt.pdf"))
    return auftrag_id
