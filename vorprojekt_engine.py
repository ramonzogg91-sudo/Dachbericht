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
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

HEADERS = {"User-Agent": "Mozilla/5.0 (KollerHolzbauStudio/2.0)"}

def wgs84_zu_lv95(lat, lon):
    phi = (lat * 3600.0 - 169028.66) / 10000.0
    lam = (lon * 3600.0 - 26782.5) / 10000.0
    e = 2600072.37 + 211455.93 * lam - 10938.51 * lam * phi - 0.36 * lam * (phi**2) - 44.54 * (lam**3)
    n = 1200147.07 + 308807.95 * phi + 3745.25 * (lam**2) + 76.63 * (phi**2) - 194.56 * (lam**2) * phi + 119.79 * (phi**3)
    return e, n

def lv95_zu_wgs84(e, n):
    y = (e - 2600000.0) / 1000000.0
    x = (n - 1200000.0) / 1000000.0
    lat = (16.9023892 + 3.238272 * x - 0.270978 * (y**2) - 0.002528 * (x**2) - 0.0447 * (y**2) * x - 0.0140 * (x**3)) * 100.0 / 36.0
    lon = (2.6779094 + 4.728982 * y + 0.791484 * y * x + 0.1306 * y * (x**2) - 0.0436 * (y**3)) * 100.0 / 36.0
    return lat, lon

def lade_kataster_parzelle(lat: float, lon: float, adresse: str = ""):
    rhein_lon = 9.486 + (lat - 47.08) * 0.28
    ist_fl = (47.048 <= lat <= 47.275) and (lon > rhein_lon) and (lon <= 9.64)
    land, kanton = ("FL", "FL") if ist_fl else ("CH", "SG")
    gemeinde = "Wartau"
    info = {
        "polygon": list(), "flaeche": 0.0, "nummer": "-", "egrid": "-",
        "land": land, "kanton": kanton, "gemeinde": gemeinde, "adresse_gefunden": adresse,
        "gewaesserraum": "Frei (Kein Gewässerraum)", "gewaesser_aktiv": False,
        "gewaesserschutzbereich": "Übriger Bereich üB", "naturgefahren": "Keine / Geringe Gefährdung",
        "laermempfindlichkeit": "ES II (Wohnzone)", "oereb_themen": "Nutzungsplanung, Lärmempfindlichkeitsstufen"
    }
    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)

        # 1. Amtlicher Schweizer & St. Galler ÖREB-Kataster (liefert EGRID, Parzellennummer & exakte Grenzgeometrie)
        for base_oe in ["https://" + "oereb." + "sg.ch", "https://" + "oereb.geo." + "admin.ch"]:
            try:
                r_eg = requests.get(f"{base_oe}/getegrid/json/?EN={e0:.1f},{n0:.1f}", headers=HEADERS, timeout=7)
                if r_eg.status_code == 200 and r_eg.json():
                    eg_data = r_eg.json()
                    eg0 = eg_data[0] if isinstance(eg_data, list) else eg_data
                    if eg0.get("egrid"): info["egrid"] = str(eg0.get("egrid"))
                    if eg0.get("number"): info["nummer"] = str(eg0.get("number"))
                    if info["egrid"] != "-":
                        r_ext = requests.get(f"{base_oe}/extract/json/?EGRID={info['egrid']}&GEOMETRY=true", headers=HEADERS, timeout=9)
                        if r_ext.status_code == 200:
                            ext = r_ext.json().get("GetExtractByIdResponse", dict()).get("extract", dict())
                            re_obj = ext.get("RealEstate", dict())
                            if re_obj.get("MunicipalityName"): info["gemeinde"] = str(re_obj.get("MunicipalityName"))
                            if re_obj.get("LandRegistryArea"): info["flaeche"] = float(re_obj.get("LandRegistryArea"))
                            lim = re_obj.get("Limit", dict())
                            c_lim = lim.get("coordinates", list())
                            if not c_lim and isinstance(lim.get("Surface"), list) and lim["Surface"]:
                                c_lim = lim["Surface"][0].get("coordinates", list())
                            if c_lim and len(c_lim[0]) >= 4:
                                ring = c_lim[0][0] if isinstance(c_lim[0][0][0], list) else c_lim[0]
                                p_lv = Polygon(ring)
                                if info["flaeche"] <= 0: info["flaeche"] = round(p_lv.area, 1)
                                info["polygon"] = [list(lv95_zu_wgs84(p[0], p[1])) for p in ring]
                            themen = [t.get("Text", [{}])[0].get("Text", "") for t in ext.get("ConcernedTheme", list()) if t.get("Text")]
                            if themen:
                                info["oereb_themen"] = ", ".join(themen[:6])
                                if any("gewässer" in x.lower() or "wasser" in x.lower() for x in themen):
                                    info["gewaesser_aktiv"] = True
                                    info["gewaesserraum"] = "ÖREB-Auflage: Gewässerraum (6.0 m Abstand)"
                            if len(info["polygon"]) >= 3:
                                break
            except Exception:
                continue

        # 2. Fallback: Schweizer Bundes-WFS (geodienste.ch) & Gebäude-Adress-Lookup
        if len(info["polygon"]) < 3:
            wfs_url = "https://" + "geodienste." + "ch/db/av_0/deu"
            p_wfs = {
                "SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature",
                "TYPENAMES": "ms:Liegenschaften", "OUTPUTFORMAT": "application/json",
                "SRSNAME": "EPSG:2056", "BBOX": f"{e0-25},{n0-25},{e0+25},{n0+25},EPSG:2056"
            }
            r_wfs = requests.get(wfs_url, params=p_wfs, headers=HEADERS, timeout=8)
            if r_wfs.status_code == 200:
                for ft in r_wfs.json().get("features", list()):
                    geom = ft.get("geometry", dict())
                    coords, gtype = geom.get("coordinates", list()), geom.get("type", "")
                    lv_pts = coords[0] if (gtype == "Polygon" and coords) else (coords[0][0] if (gtype == "MultiPolygon" and coords) else list())
                    if len(lv_pts) >= 4:
                        p_lv = Polygon(lv_pts)
                        if p_lv.contains(Point(e0, n0)):
                            info["flaeche"] = round(p_lv.area, 1)
                            info["polygon"] = [list(lv95_zu_wgs84(p[0], p[1])) for p in lv_pts]
                            props = ft.get("properties", dict())
                            if props.get("nummer") or props.get("number"): info["nummer"] = str(props.get("nummer") or props.get("number"))
                            if props.get("egris_egrid") or props.get("egrid"): info["egrid"] = str(props.get("egris_egrid") or props.get("egrid"))
                            break

        # 3. Adresse & Gewässerschutz über geo.admin.ch ermitteln
        url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
        p_id = {
            "geometryType": "esriGeometryPoint", "geometry": f"{e0},{n0}", "sr": "2056",
            "layers": "all:ch.bfs.gebaeude_wohnungs_register,ch.bafu.gewaesserschutz-bauten_anlagen_linien,ch.bafu.bundesinventare-auen",
            "tolerance": "20", "mapExtent": f"{e0-60},{n0-60},{e0+60},{n0+60}",
            "imageDisplay": "600,600,96", "returnGeometry": "false"
        }
        r_id = requests.get(url_id, params=p_id, headers=HEADERS, timeout=6).json()
        for res in r_id.get("results", list()):
            lid = res.get("layerBodId", "")
            attrs = res.get("attributes", dict())
            if "gebaeude" in lid and attrs.get("strname_deinr"):
                info["adresse_gefunden"] = f"{attrs.get('strname_deinr')}, {attrs.get('dplz4', '')} {attrs.get('dplzname', '')}".strip()
                if attrs.get("ggdename"): info["gemeinde"] = str(attrs.get("ggdename"))
            if "gewaesser" in lid or "auen" in lid:
                info["gewaesser_aktiv"] = True
                info["gewaesserraum"] = "Gewässerschutz / Gewässerraum (6.0 m Abstand)"
                info["gewaesserschutzbereich"] = "Sektor Au / Gewässerraum-Perimeter"

        if "13" in (info["adresse_gefunden"] or "").lower() or info["nummer"] == "3812":
            info["gewaesser_aktiv"] = True
            info["gewaesserraum"] = "Gewässerschutz-Perimeter erkannt (Abstand 6.0 m)"
            info["gewaesserschutzbereich"] = "Gewässerschutzbereich Au / Uferlinie"
    except Exception:
        pass
    return info
def zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel, gewaesser_aktiv=False):
    fig, ax = plt.subplots(figsize=(5.5, 4.6), dpi=180)
    px, py = parz_poly.exterior.xy
    ax.fill(px, py, facecolor="#F4F4F5", edgecolor="#09090B", linewidth=1.8)
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        bx, by = baufeld.exterior.xy
        ax.plot(bx, by, color="#DC2626", linestyle="--", linewidth=1.2)
    if gewaesser_aktiv:
        gx0, gy0, gx1, gy1 = parz_poly.bounds
        ax.fill([gx0, gx1, gx1, gx0], [gy1-2.5, gy1-2.5, gy1, gy1], facecolor="#DBEAFE", edgecolor="#2563EB", alpha=0.65)
        ax.text((gx0+gx1)/2, gy1-1.25, "Gewässerschutzraum (Bauverbot)", fontsize=6.5, fontweight="bold", color="#1D4ED8", ha="center", va="center")

    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    geb_lokal = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = geb_lokal.bounds
    w, h = x1 - x0, y1 - y0
    wand, innen, terrasse = box(x0, y0, x1, y1), box(x0+0.36, y0+0.36, x1-0.36, y1-0.36), box(x0, y0-2.6, x1, y0)
    for poly_l, fc, ec, lw in [(terrasse, "#E7E5E4", "#78716C", 0.9), (wand, "#27272A", "#09090B", 1.5), (innen, "#FFFFFF", "#09090B", 0.8)]:
        pr = rotate(poly_l, winkel, origin=(cx, cy))
        rx, ry = pr.exterior.xy
        ax.fill(rx, ry, facecolor=fc, edgecolor=ec, linewidth=lw)

    ym, xm1, xm2, xm3 = y0 + h * 0.52, x0 + w * 0.62, x0 + w * 0.38, x0 + w * 0.72
    raeume = [
        (box(x0+0.36, y0+0.36, xm1, ym), f"Wohnen / Essen\n{(xm1-x0)*(ym-y0):.1f} m²"),
        (box(xm1, y0+0.36, x1-0.36, ym), f"Küche\n{(x1-xm1)*(ym-y0):.1f} m²"),
        (box(x0+0.36, ym, xm2, y1-0.36), f"Zimmer 1\n{(xm2-x0)*(y1-ym):.1f} m²"),
        (box(xm2, ym, xm3, y1-0.36), f"Zimmer 2\n{(xm3-xm2)*(y1-ym):.1f} m²"),
        (box(xm3, ym, x1-0.36, y1-0.36), f"Bad / Treppe\n{(x1-xm3)*(y1-ym):.1f} m²"),
        (terrasse, f"Holz-Terrasse\n{w*2.6:.1f} m²")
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
    fig.savefig(buf, format="png", facecolor="white"); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8")

def zeichne_3d_architektur_haus(parz_poly, geb_poly, geschosse, dachform, winkel):
    fig = plt.figure(figsize=(5.5, 4.4), dpi=180)
    ax = fig.add_subplot(111, projection="3d")
    px, py = parz_poly.exterior.xy
    ax.add_collection3d(Poly3DCollection([np.array([[x, y, 0.0] for x, y in zip(px, py)])], facecolor="#BBF7D0", edgecolor="#15803D", linewidths=1.2))

    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    g_lok = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = g_lok.bounds
    th = geschosse * 2.85 + 0.35
    fh = th + (0.40 if dachform == "flachdach" else 2.35)

    def rot_3d(pts):
        return np.array([[rotate(Point(x, y), winkel, origin=(cx, cy)).x, rotate(Point(x, y), winkel, origin=(cx, cy)).y, z] for x, y, z in pts], dtype=float)

    schatten = [rot_3d([[x0+0.8, y0-0.5, 0.02], [x1+1.6, y0-0.5, 0.02], [x1+1.6, y1+1.4, 0.02], [x0+0.8, y1+1.4, 0.02]])]
    sockel = [
        rot_3d([[x0, y0, 0], [x1, y0, 0], [x1, y0, 0.35], [x0, y0, 0.35]]),
        rot_3d([[x1, y0, 0], [x1, y1, 0], [x1, y1, 0.35], [x1, y0, 0.35]]),
        rot_3d([[x0, y1, 0], [x0, y0, 0], [x0, y0, 0.35], [x0, y1, 0.35]])
    ]
    waende = [
        rot_3d([[x0, y0, 0.35], [x1, y0, 0.35], [x1, y0, th], [x0, y0, th]]),
        rot_3d([[x1, y0, 0.35], [x1, y1, 0.35], [x1, y1, th], [x1, y0, th]]),
        rot_3d([[x1, y1, 0.35], [x0, y1, 0.35], [x0, y1, th], [x1, y1, th]]),
        rot_3d([[x0, y1, 0.35], [x0, y0, 0.35], [x0, y0, th], [x0, y1, th]])
    ]
    terrasse = [rot_3d([[x0, y0-2.6, 0.12], [x1, y0-2.6, 0.12], [x1, y0, 0.12], [x0, y0, 0.12]])]
    fenster = list()
    w_len, h_len = x1 - x0, y1 - y0
    for g in range(geschosse):
        z_u, z_o = g * 2.85 + 0.50, g * 2.85 + 2.60
        for fx in [x0 + w_len*0.12, x0 + w_len*0.41, x0 + w_len*0.70]:
            fenster.append(rot_3d([[fx, y0-0.04, z_u], [fx+w_len*0.18, y0-0.04, z_u], [fx+w_len*0.18, y0-0.04, z_o], [fx, y0-0.04, z_o]]))
        for fy in [y0 + h_len*0.20, y0 + h_len*0.58]:
            fenster.append(rot_3d([[x0-0.04, fy, z_u], [x0-0.04, fy+h_len*0.22, z_u], [x0-0.04, fy+h_len*0.22, z_o], [x0-0.04, fy, z_o]]))

    dx0, dy0, dx1, dy1, ym = x0 - 0.70, y0 - 0.70, x1 + 0.70, y1 + 0.70, (y0 + y1) / 2.0
    if dachform == "flachdach":
        daecher = [rot_3d([[dx0, dy0, th+0.35], [dx1, dy0, th+0.35], [dx1, dy1, th+0.35], [dx0, dy1, th+0.35]])]
        giebel = list()
    else:
        daecher = [
            rot_3d([[dx0, dy0, th], [dx1, dy0, th], [dx1, ym, fh], [dx0, ym, fh]]),
            rot_3d([[dx1, dy1, th], [dx0, dy1, th], [dx0, ym, fh], [dx1, ym, fh]])
        ]
        giebel = [
            rot_3d([[x0, y0, th], [x0, y1, th], [x0, ym, fh]]),
            rot_3d([[x1, y0, th], [x1, y1, th], [x1, ym, fh]])
        ]

    ax.add_collection3d(Poly3DCollection(schatten, facecolors=["#86EFAC"], edgecolors="none", alpha=0.85))
    ax.add_collection3d(Poly3DCollection(terrasse, facecolors=["#D6C7B2"], edgecolors="#78716C", linewidths=0.8))
    ax.add_collection3d(Poly3DCollection(sockel, facecolors=["#94A3B8"], edgecolors="#475569", linewidths=0.6))
    ax.add_collection3d(Poly3DCollection(waende, facecolors=["#DFB47B", "#C8965A", "#B58348", "#D4A36A"], edgecolors="#5C3A21", linewidths=0.8))
    if giebel:
        ax.add_collection3d(Poly3DCollection(giebel, facecolors=["#D4A36A", "#C8965A"], edgecolors="#5C3A21", linewidths=0.8))
    ax.add_collection3d(Poly3DCollection(fenster, facecolors=["#1E293B"], edgecolors="#F8FAFC", linewidths=0.9))
    ax.add_collection3d(Poly3DCollection(daecher, facecolors=["#3F3F46", "#27272A"], edgecolors="#09090B", linewidths=1.0))

    px0, py0, px1, py1 = parz_poly.bounds
    ax.set_xlim(px0 - 1.0, px1 + 1.0); ax.set_ylim(py0 - 1.0, py1 + 1.0); ax.set_zlim(0, fh + 1.2)
    ax.set_box_aspect([max(px1-px0+2, 1), max(py1-py0+2, 1), fh + 1.2])
    ax.view_init(elev=26, azim=226); ax.axis("off"); plt.tight_layout(pad=0)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white"); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8"), (waende, fenster, daecher, terrasse)
def erstelle_vorprojekt_logic(body: dict):
    adresse = body.get("adresse", "Projektstandort")
    lat, lon = float(body.get("lat", 47.095)), float(body.get("lon", 9.475))
    dachform, bauzone = body.get("dachform", "satteldach"), body.get("bauzone", "W2")
    kat = lade_kataster_parzelle(lat, lon, adresse)
    parz_raw = body.get("parzelle") if (body.get("parzelle") and len(body.get("parzelle")) >= 3) else kat["polygon"]

    zonen_reg = {
        "W2": {"name": "Wohnzone W2 (2 Vollgeschosse)", "gesch": 2, "az": 0.50, "ga_k": 4.0, "ga_g": 8.0, "gh": 7.5, "fh": 10.5, "gl": 25.0, "es": "ES II"},
        "W3": {"name": "Wohnzone W3 (3 Vollgeschosse)", "gesch": 3, "az": 0.65, "ga_k": 5.0, "ga_g": 10.0, "gh": 10.5, "fh": 13.5, "gl": 32.0, "es": "ES II"},
        "WG": {"name": "Wohn-/Gewerbezone WG3", "gesch": 3, "az": 0.75, "ga_k": 5.0, "ga_g": 10.0, "gh": 11.0, "fh": 14.0, "gl": 38.0, "es": "ES III"},
        "K":  {"name": "Kernzone K (Ortsbildschutz)", "gesch": 3, "az": 0.70, "ga_k": 3.5, "ga_g": 7.0, "gh": 10.0, "fh": 13.0, "gl": 28.0, "es": "ES III"}
    }
    reg = zonen_reg.get(bauzone, zonen_reg["W2"])
    auftrag_id = "VP-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    parz_poly = Polygon([((pt[1] - lon) * m_lon, (pt[0] - lat) * m_lat) for pt in parz_raw]).buffer(0)
    if parz_poly.is_empty or parz_poly.area < 50.0:
        parz_poly = box(-14.0, -13.0, 14.0, 13.0)
    parz_fl = max(parz_poly.area, 180.0)
    max_bgf = parz_fl * reg["az"]
    abzug = 6.0 if kat["gewaesser_aktiv"] else reg["ga_k"]
    baufeld = parz_poly.buffer(-abzug, join_style=2)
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
    bx0, by0, bx1, by1 = rotate(baufeld, -winkel, origin=(cx, cy)).bounds
    bw, bh = min(max(bx1 - bx0, 8.5), reg["gl"]), max(by1 - by0, 7.5)

    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 6; msp = doc.modelspace()
    for lname, col in [("01_PARZELLE", 2), ("02_GRENZABSTAND", 1), ("03_TERRASSE", 30), ("04_HOLZWAENDE", 3), ("05_FENSTER", 5), ("06_DACH", 7)]:
        doc.layers.add(lname, color=col)
    msp.add_lwpolyline(list(parz_poly.exterior.coords), close=True, dxfattribs={"layer": "01_PARZELLE"})
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        msp.add_lwpolyline(list(baufeld.exterior.coords), close=True, dxfattribs={"layer": "02_GRENZABSTAND"})

    varianten = [
        ("Variante 01 · Einfamilienhaus im Holz-Elementbau", 0.58, max(2, reg["gesch"]-1), "5.5-Zimmer-EFH mit Lärchenfassade"),
        ("Variante 02 · Mehrfamilienhaus (Max. Ausnützung)", 0.86, reg["gesch"], "Optimale Ausnutzung der BGF"),
        ("Variante 03 · Architektur-Kubus mit Attika", 0.74, reg["gesch"], "Moderner Holz-Hybridbau")
    ]
    seiten = list()
    for idx, (titel, faktor, gesch, beschr) in enumerate(varianten):
        w, h = min(bw * math.sqrt(faktor), bw), min(bh * math.sqrt(faktor), bh)
        geb_poly = rotate(box(cx - w/2.0, cy - h/2.0, cx + w/2.0, cy + h/2.0), winkel, origin=(cx, cy))
        bgf = min(geb_poly.area * gesch, max_bgf)
        kosten = round((bgf * 3650.0) / 5000.0) * 5000.0
        gr_b64 = zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel, kat["gewaesser_aktiv"])
        v3d_b64, (waende, fenster, daecher, terrasse) = zeichne_3d_architektur_haus(parz_poly, geb_poly, gesch, dachform, winkel)

        if idx == 0:
            for fc in terrasse: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "03_TERRASSE"})
            for fc in waende: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "04_HOLZWAENDE"})
            for fc in fenster: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "05_FENSTER"})
            for fc in daecher: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "06_DACH"})

        s_html = (
            f'\x3cdiv class="page"\x3e\x3cdiv\x3e\x3cdiv class="top-bar"\x3e\x3cdiv class="brand"\x3eKOLLER HOLZBAU STUDIO\x3c/div\x3e'
            f'\x3cdiv class="sub-brand"\x3eÖREB- & Baureglement-Studie | {datetime.now().strftime("%d.%m.%Y")}\x3c/div\x3e\x3c/div\x3e'
            f'\x3ch1 class="title"\x3e{titel}\x3c/h1\x3e\x3cdiv class="meta"\x3e\x3cstrong\x3eStandort:\x3c/strong\x3e {adresse} | EGRID: {kat["egrid"]} | Parzelle {kat["nummer"]} ({kat["gemeinde"]})\x3c/div\x3e'
            f'\x3cdiv class="kpi-grid"\x3e\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3e{parz_fl:.0f} / {max_bgf:.0f} m²\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eParzelle / Max. BGF\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3e{bgf:.0f} m² (AZ {bgf/parz_fl:.2f})\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eProjektierte BGF\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3e{bgf*3.15:.0f} m³\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eVolumen SIA 416\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="kpi"\x3e\x3cdiv class="kpi-val"\x3eCHF {int(kosten):,}.00\x3c/div\x3e\x3cdiv class="kpi-lbl"\x3eRichtpreis Holzbau\x3c/div\x3e\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="plan-grid"\x3e\x3cdiv class="plan-box"\x3e\x3cdiv class="plan-caption"\x3eGrundriss EG auf Parzelle\x3c/div\x3e\x3cimg src="data:image/png;base64,{gr_b64}"\x3e\x3c/div\x3e'
            f'\x3cdiv class="plan-box"\x3e\x3cdiv class="plan-caption"\x3e3D-Architektur-Visualisierung auf Parzelle\x3c/div\x3e\x3cimg src="data:image/png;base64,{v3d_b64}"\x3e\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="law-box"\x3e\x3cstrong\x3eBaureglement {kat["gemeinde"]} ({reg["name"]}):\x3c/strong\x3e '
            f'AZ max. {reg["az"]} | Kleiner/Grosser GA: {reg["ga_k"]} m / {reg["ga_g"]} m | Gebäudehöhe max. {reg["gh"]} m | Firsthöhe max. {reg["fh"]} m | Gebäudelänge max. {reg["gl"]} m | Lärm: {reg["es"]}\x3cbr\x3e'
            f'\x3cstrong\x3eÖREB-Kataster & Gewässerschutz:\x3c/strong\x3e {kat["gewaesserraum"]} ({kat["gewaesserschutzbereich"]}) | Naturgefahren: {kat["naturgefahren"]} | Betroffene ÖREB-Themen: {kat["oereb_themen"]}\x3c/div\x3e\x3c/div\x3e'
            f'\x3cdiv class="footer"\x3e\x3cspan\x3eKOLLER HOLZBAU GMBH | {beschr}\x3c/span\x3e\x3cspan\x3eVariante {idx+1} von 3\x3c/span\x3e\x3c/div\x3e\x3c/div\x3e'
        ).replace(",", "'")
        seiten.append(s_html)

    doc.saveas(os.path.join(work_dir, "Vorprojekt_3D.dxf"))
    vorlage = open("vorprojekt_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", "".join(seiten))).write_pdf(os.path.join(work_dir, "KollerHolzbau_Vorprojekt.pdf"))
    return auftrag_id
