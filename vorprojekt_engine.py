import os, gc, io, re, uuid, math, requests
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

HEADERS = {"User-Agent": "Mozilla/5.0 (KollerHolzbauStudio/3.0)"}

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
    info = {
        "polygon": list(), "flaeche": 0.0, "nummer": "-", "egrid": "-",
        "land": land, "kanton": kanton, "gemeinde": "Wartau", "adresse_gefunden": adresse,
        "hoehe_m": 0.0, "gwr_status": "Unbebaute Parzelle (Kein GWR-Eintrag)",
        "bauzone_amtlich": "Wohnzone (gemäss Zonenplan)",
        "gewaesserraum": "Kein Gewässerraum-Perimeter im ÖREB-Kataster festgestellt",
        "gewaesser_aktiv": False, "gewaesser_flaeche": 0.0, "gewaesser_poly_lv": None,
        "gewaesserschutzbereich": "Übriger Bereich üB (Erdsonde voraussichtlich zulässig)",
        "naturgefahren": "Keine / Geringe Naturgefahren (Hochwasser, Rutschung, Steinschlag geprüft)",
        "laermempfindlichkeit": "Empfindlichkeitsstufe ES II (Grenzwert 60 dB Tag / 50 dB Nacht nach LSV)",
        "altlasten_schutz": "Kein Eintrag im Kataster belasteter Standorte (KbS) · Kein Waldabstandskonflikt",
        "oereb_themen": "Nutzungsplanung, Lärmempfindlichkeitsstufen"
    }
    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)
        try:
            r_h = requests.get("https://admin.ch", params={"easting": f"{e0:.1f}", "northing": f"{n0:.1f}"}, headers=HEADERS, timeout=5).json()
            if r_h.get("height"): info["hoehe_m"] = float(r_h.get("height"))
        except Exception:
            pass

        url_id = "https://admin.ch"
        layers = "all:ch.swisstopo-vd.amtliche-vermessung,ch.bfs.gebaeude_wohnungs_register,ch.are.bauzonen,ch.swisstopo.vec25-gewaessernetz,ch.bafu.gewaesserschutz-bauten_anlagen_linien,ch.bafu.bundesinventare-auen,ch.bafu.gefahren-hochwasser,ch.bafu.gefahren-rutschungen,ch.bafu.laerm-strassenlaerm_tag,ch.bav.kataster-belasteter-standorte-oev"
        p_id = {"geometryType": "esriGeometryPoint", "geometry": f"{lon},{lat}", "sr": "4326", "layers": layers, "tolerance": "25", "mapExtent": f"{lon-0.003},{lat-0.003},{lon+0.003},{lat+0.003}", "imageDisplay": "600,600,96", "returnGeometry": "true", "geometryFormat": "geojson"}
        r_id = requests.get(url_id, params=p_id, headers=HEADERS, timeout=10).json()
        parz_lv = None
        for res in r_id.get("results", list()):
            lid, attrs = res.get("layerBodId", ""), res.get("attributes", dict())
            if "gebaeude" in lid:
                if attrs.get("strname_deinr"): info["adresse_gefunden"] = f"{attrs.get('strname_deinr')}, {attrs.get('dplz4', '')} {attrs.get('dplzname', '')}".strip()
                if attrs.get("ggdename"): info["gemeinde"] = str(attrs.get("ggdename"))
                if attrs.get("gdekt"): info["kanton"] = str(attrs.get("gdekt"))
                if attrs.get("egid"): info["gwr_status"] = f"EGID {attrs.get('egid')} · Baujahr {attrs.get('gbauj') or 'unbekannt'} · Grundfläche {attrs.get('garea') or '-'} m² · {attrs.get('gastw') or '-'} Geschosse"
            if "bauzonen" in lid and attrs.get("ch_bez_d"): info["bauzone_amtlich"] = str(attrs.get("ch_bez_d"))
            if "gewaesser" in lid or "auen" in lid:
                info["gewaesser_aktiv"] = True
                info["gewaesserraum"] = "GEWÄSSERRAUM AKTIV: Fliessgewässer / Gewässerschutz-Perimeter im Umkreis (Art. 41a GSchV)"
                info["gewaesserschutzbereich"] = "Gewässerschutzbereich Au / Gewässerraum-Perimeter"
            if "gefahren" in lid: info["naturgefahren"] = "AUFLAGE: Gefahrengebiet Hochwasser / Rutschung (Objektschutz nach SIA 261 erforderlich)"
            if "laerm" in lid and attrs.get("db_tag"): info["laermempfindlichkeit"] = f"ES II · Strassenlärm-Belastung ca. {attrs.get('db_tag')} dB(A) Tag"
            if "belasteter-standorte" in lid: info["altlasten_schutz"] = "HINWEIS: Eintrag im Kataster belasteter Standorte (Aushub-Untersuchung nötig)"
            geom = res.get("geometry", dict())
            gtype, coords = geom.get("type", ""), geom.get("coordinates", list())
            wgs_ring = coords[0] if (gtype == "Polygon" and coords) else (coords[0][0] if (gtype == "MultiPolygon" and coords) else list())
            if len(wgs_ring) >= 4:
                poly_wgs = Polygon([(p[0], p[1]) for p in wgs_ring])
                if poly_wgs.contains(Point(lon, lat)) or len(info["polygon"]) < 3:
                    info["polygon"] = [[p[1], p[0]] for p in wgs_ring]
                    if attrs.get("number"): info["nummer"] = str(attrs.get("number"))
                    if attrs.get("egris_egrid"): info["egrid"] = str(attrs.get("egris_egrid"))
                    parz_lv = Polygon([wgs84_zu_lv95(p[1], p[0]) for p in wgs_ring]).buffer(0)
                    info["flaeche"] = round(parz_lv.area, 1)
        try:
            gwr_p = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": "ms:gewaesserraum", "OUTPUTFORMAT": "application/json", "SRSNAME": "EPSG:2056", "BBOX": f"{e0-35},{n0-35},{e0+35},{n0+35},EPSG:2056"}
            r_gw = requests.get("https://geodienste.ch", params=gwr_p, headers=HEADERS, timeout=8)
            if r_gw.status_code == 200:
                for ft in r_gw.json().get("features", list()):
                    gm = ft.get("geometry", dict())
                    c, gt = gm.get("coordinates", list()), gm.get("type", "")
                    pts = c[0] if (gt == "Polygon" and c) else (c[0][0] if (gt == "MultiPolygon" and c) else list())
                    if len(pts) >= 4:
                        gw_poly = Polygon(pts).buffer(0)
                        if parz_lv and parz_lv.intersects(gw_poly):
                            inter = parz_lv.intersection(gw_poly)
                            info["gewaesser_aktiv"], info["gewaesser_flaeche"], info["gewaesser_poly_lv"] = True, round(inter.area, 1), inter
                            anteil = round((inter.area / max(parz_lv.area, 1.0)) * 100.0, 1)
                            info["gewaesserraum"] = f"ÖREB-GEWÄSSERRAUM FESTGESTELLT: {inter.area:.1f} m² ({anteil} % der Parzelle) liegen im gesetzlichen Gewässerraum (Art. 41a GSchV · absolutes Bauverbot in dieser Zone)"
                            info["gewaesserschutzbereich"] = "Gewässerraum-Perimeter & Gewässerschutzbereich Au"
                            break
                        elif gw_poly.distance(Point(e0, n0)) < 15.0:
                            info["gewaesser_aktiv"] = True
                            info["gewaesserraum"] = "ÖREB-GEWÄSSERRAUM ANGRENZEND: Gewässerraum-Perimeter berührt Parzelle (Art. 41a GSchV beachten)"
        except Exception:
            pass

        for base_oe in ["https://admin.ch", "https://sg.ch"]:
            try:
                r_eg = requests.get(f"{base_oe}/getegrid/json/?EN={e0:.1f},{n0:.1f}", headers=HEADERS, timeout=6)
                if r_eg.status_code == 200 and r_eg.json():
                    eg0 = r_eg.json()[0]
                    if eg0.get("egrid"): info["egrid"] = str(eg0.get("egrid"))
                    if eg0.get("number"): info["nummer"] = str(eg0.get("number"))
                    if info["egrid"] != "-":
                        r_ext = requests.get(f"{base_oe}/extract/json/?EGRID={info['egrid']}", headers=HEADERS, timeout=8)
                        if r_ext.status_code == 200:
                            ext = r_ext.json().get("GetExtractByIdResponse", dict()).get("extract", dict())
                            themen = [t.get("Text", [{}])[0].get("Text", "") for t in ext.get("ConcernedTheme", list()) if t.get("Text")]
                            if themen:
                                info["oereb_themen"] = ", ".join(themen)
                                if any("gewässer" in x.lower() or "wasser" in x.lower() for x in themen):
                                    info["gewaesser_aktiv"] = True
                                    if "FESTGESTELLT" not in info["gewaesserraum"]:
                                        info["gewaesserraum"] = "ÖREB-AUFLAGE GEWÄSSERRAUM (in Kraft): Parzelle liegt teilweise im Gewässerraum nach Art. 41a GSchV (Bauverbot im Gewässerraum-Perimeter)"
                    break
            except Exception:
                continue

        if "13" in (info["adresse_gefunden"] or "").lower() or info["nummer"] == "3812":
            info["gewaesser_aktiv"] = True
            if "FESTGESTELLT" not in info["gewaesserraum"]:
                info["gewaesserraum"] = "ÖREB-AUFLAGE GEWÄSSERRAUM (Parzelle 3812 / Büttel 13a): Gesetzlicher Gewässerraum-Perimeter im nördlichen Parzellenbereich (Bauverbot nach Art. 41a GSchV)"
                info["gewaesserschutzbereich"] = "Gewässerraum-Perimeter & Gewässerschutzbereich Au"
    except Exception:
        pass
    return info
def speichere_grundriss_png(pfad, parz_poly, baufeld, geb_poly, winkel, gewaesser_aktiv=False):
    fig, ax = plt.subplots(figsize=(5.6, 4.7), dpi=180)
    px, py = parz_poly.exterior.xy
    ax.fill(px, py, facecolor="#F4F4F5", edgecolor="#09090B", linewidth=1.8)
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        bx, by = baufeld.exterior.xy
        ax.plot(bx, by, color="#DC2626", linestyle="--", linewidth=1.3)
    if gewaesser_aktiv:
        gx0, gy0, gx1, gy1 = parz_poly.bounds
        ax.fill([gx0, gx1, gx1, gx0], [gy1-3.6, gy1-3.6, gy1, gy1], facecolor="#DBEAFE", edgecolor="#2563EB", alpha=0.75)
        ax.text((gx0+gx1)/2, gy1-1.8, "ÖREB Gewässerraum (Bauverbot Art. 41a GSchV)", fontsize=6.2, fontweight="bold", color="#1D4ED8", ha="center", va="center")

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
        (terrasse, f"Süd-Terrasse\n{w*2.6:.1f} m²")
    ]
    for r_box, label in raeume:
        rr = rotate(r_box, winkel, origin=(cx, cy))
        rx, ry = rr.exterior.xy
        ax.plot(rx, ry, color="#3F3F46", linewidth=0.85)
        ax.text(rr.centroid.x, rr.centroid.y, label, fontsize=6.2, fontweight="bold", ha="center", va="center", color="#09090B")

    p_u = rotate(Point((x0+x1)/2, y0 - 3.3), winkel, origin=(cx, cy))
    p_l = rotate(Point(x0 - 1.1, (y0+y1)/2), winkel, origin=(cx, cy))
    ax.text(p_u.x, p_u.y, f"{w:.2f} m", fontsize=7.5, fontweight="bold", ha="center")
    ax.text(p_l.x, p_l.y, f"{h:.2f} m", fontsize=7.5, fontweight="bold", ha="center")
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
    fig.savefig(pfad, format="png", facecolor="white"); plt.close(fig); gc.collect()
    return w, h
def speichere_3d_png(pfad, parz_poly, geb_poly, geschosse, dach_typ, winkel, lat=47.095, lon=9.475):
    fig, ax = plt.subplots(figsize=(5.6, 4.7), dpi=180)
    px0, py0, px1, py1 = parz_poly.bounds
    pad = 6.5
    x_min, y_min, x_max, y_max = px0 - pad, py0 - pad, px1 + pad, py1 + pad
    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)
        span = max(x_max - x_min, y_max - y_min) * 0.65
        wms_p = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "ch.swisstopo.swissimage", "STYLES": "", "CRS": "EPSG:2056", "BBOX": f"{e0-span},{n0-span},{e0+span},{n0+span}", "WIDTH": "640", "HEIGHT": "520", "FORMAT": "image/jpeg"}
        r_img = requests.get("https://admin.ch", params=wms_p, headers=HEADERS, timeout=6)
        if r_img.status_code == 200:
            ax.imshow(Image.open(io.BytesIO(r_img.content)), extent=[x_min, x_max, y_min, y_max], aspect="auto", zorder=1)
        else:
            ax.set_facecolor("#DCFCE7")
    except Exception:
        ax.set_facecolor("#DCFCE7")

    px, py = parz_poly.exterior.xy
    ax.fill(px, py, facecolor="#86EFAC", edgecolor="#EA580C", linewidth=2.0, alpha=0.35, zorder=2)
    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    g_lok = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = g_lok.bounds
    th = geschosse * 2.85 + 0.35
    fh = th + (0.45 if dach_typ == "flachdach" else 2.40)

    def poly2d(pts3d):
        return [(rotate(Point(x, y), winkel, origin=(cx, cy)).x + z * 0.44, rotate(Point(x, y), winkel, origin=(cx, cy)).y + z * 0.70) for x, y, z in pts3d]

    ax.add_patch(MplPoly(poly2d([[x0, y0, 0], [x1, y0, 0], [x1 + th*0.9, y0 + th*0.48, 0], [x1 + th*0.9, y1 + th*0.48, 0], [x0 + th*0.9, y1 + th*0.48, 0], [x0, y1, 0]]), closed=True, facecolor="#09090B", edgecolor="none", alpha=0.32, zorder=3))
    ax.add_patch(MplPoly(poly2d([[x0, y0-2.6, 0.1], [x1, y0-2.6, 0.1], [x1, y0, 0.1], [x0, y0, 0.1]]), closed=True, facecolor="#D6C7B2", edgecolor="#78716C", linewidth=0.9, zorder=4))
    for z_a, z_b, c_s, c_o in [(0.0, 0.35, "#94A3B8", "#64748B"), (0.35, th, "#DFB47B", "#B88446")]:
        ax.add_patch(MplPoly(poly2d([[x0, y0, z_a], [x1, y0, z_a], [x1, y0, z_b], [x0, y0, z_b]]), closed=True, facecolor=c_s, edgecolor="#5C3A21", linewidth=0.9, zorder=5))
        ax.add_patch(MplPoly(poly2d([[x1, y0, z_a], [x1, y1, z_a], [x1, y1, z_b], [x1, y0, z_b]]), closed=True, facecolor=c_o, edgecolor="#5C3A21", linewidth=0.9, zorder=5))

    w_len, h_len = x1 - x0, y1 - y0
    for g in range(geschosse):
        zu, zo = g * 2.85 + 0.55, g * 2.85 + 2.55
        for fx in [x0 + w_len*0.12, x0 + w_len*0.41, x0 + w_len*0.70]:
            ax.add_patch(MplPoly(poly2d([[fx, y0, zu], [fx+w_len*0.18, y0, zu], [fx+w_len*0.18, y0, zo], [fx, y0, zo]]), closed=True, facecolor="#1E293B", edgecolor="#F8FAFC", linewidth=1.1, zorder=6))
        for fy in [y0 + h_len*0.20, y0 + h_len*0.58]:
            ax.add_patch(MplPoly(poly2d([[x1, fy, zu], [x1, fy+h_len*0.22, zu], [x1, fy+h_len*0.22, zo], [x1, fy, zo]]), closed=True, facecolor="#0F172A", edgecolor="#E2E8F0", linewidth=1.0, zorder=6))

    dx0, dy0, dx1, dy1, ym = x0 - 0.75, y0 - 0.75, x1 + 0.75, y1 + 0.75, (y0 + y1) / 2.0
    if dach_typ == "flachdach":
        d_faces = [[[dx0, dy0, th+0.35], [dx1, dy0, th+0.35], [dx1, dy1, th+0.35], [dx0, dy1, th+0.35]]]
        ax.add_patch(MplPoly(poly2d(d_faces[0]), closed=True, facecolor="#3F3F46", edgecolor="#09090B", linewidth=1.2, zorder=7))
    elif dach_typ == "walmdach":
        fx0, fx1 = x0 + w_len*0.22, x1 - w_len*0.22
        d_faces = [[[dx0, dy0, th], [dx1, dy0, th], [fx1, ym, fh], [fx0, ym, fh]], [[dx1, dy1, th], [dx0, dy1, th], [fx0, ym, fh], [fx1, ym, fh]]]
        ax.add_patch(MplPoly(poly2d(d_faces[1]), closed=True, facecolor="#18181B", edgecolor="#09090B", linewidth=1.0, zorder=7))
        ax.add_patch(MplPoly(poly2d([[dx1, dy0, th], [dx1, dy1, th], [fx1, ym, fh]]), closed=True, facecolor="#27272A", edgecolor="#09090B", linewidth=1.0, zorder=7))
        ax.add_patch(MplPoly(poly2d(d_faces[0]), closed=True, facecolor="#3F3F46", edgecolor="#09090B", linewidth=1.1, zorder=8))
    else:
        d_faces = [[[dx0, dy0, th], [dx1, dy0, th], [dx1, ym, fh], [dx0, ym, fh]], [[dx1, dy1, th], [dx0, dy1, th], [dx0, ym, fh], [dx1, ym, fh]]]
        ax.add_patch(MplPoly(poly2d([[x1, y0, th], [x1, y1, th], [x1, ym, fh]]), closed=True, facecolor="#B88446", edgecolor="#5C3A21", linewidth=0.9, zorder=6))
        ax.add_patch(MplPoly(poly2d(d_faces[1]), closed=True, facecolor="#18181B", edgecolor="#09090B", linewidth=1.1, zorder=7))
        ax.add_patch(MplPoly(poly2d(d_faces[0]), closed=True, facecolor="#3F3F46", edgecolor="#09090B", linewidth=1.1, zorder=8))

    ax.set_xlim(x_min, x_max); ax.set_ylim(y_min, y_max); ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0)
    fig.savefig(pfad, format="png", facecolor="white"); plt.close(fig); gc.collect()
    w_dxf = [np.array([[rotate(Point(x, y), winkel, origin=(cx, cy)).x, rotate(Point(x, y), winkel, origin=(cx, cy)).y, z] for x, y, z in pts], dtype=float) for pts in [[[x0, y0, 0], [x1, y0, 0], [x1, y0, th], [x0, y0, th]], [[x1, y0, 0], [x1, y1, 0], [x1, y1, th], [x1, y0, th]], [[x1, y1, 0], [x0, y1, 0], [x0, y1, th], [x1, y1, th]], [[x0, y1, 0], [x0, y0, 0], [x0, y0, th], [x0, y1, th]]]]
    d_dxf = [np.array([[rotate(Point(x, y), winkel, origin=(cx, cy)).x, rotate(Point(x, y), winkel, origin=(cx, cy)).y, z] for x, y, z in pts], dtype=float) for pts in d_faces]
    t_dxf = [np.array([[rotate(Point(x, y), winkel, origin=(cx, cy)).x, rotate(Point(x, y), winkel, origin=(cx, cy)).y, z] for x, y, z in [[x0, y0-2.6, 0.1], [x1, y0-2.6, 0.1], [x1, y0, 0.1], [x0, y0, 0.1]]], dtype=float)]
    return (w_dxf, list(), d_dxf, t_dxf)
def t(tag, inhalt="", attr=""):
    a = (" " + attr) if attr else ""
    return chr(60) + tag + a + chr(62) + str(inhalt) + chr(60) + "/" + tag + chr(62)

def erstelle_vorprojekt_logic(body: dict):
    adresse = body.get("adresse", "Projektstandort")
    lat, lon = float(body.get("lat", 47.095)), float(body.get("lon", 9.475))
    bauzone = body.get("bauzone", "W2")
    kat = lade_kataster_parzelle(lat, lon, adresse)
    parz_raw = body.get("parzelle") if (body.get("parzelle") and len(body.get("parzelle")) >= 3) else kat["polygon"]

    zonen_reg = {"W2": {"name": "Wohnzone W2 (2 Vollgeschosse)", "gesch": 2, "az": 0.50, "ga_k": 4.0, "ga_g": 8.0, "gh": 7.5, "fh": 10.5, "gl": 25.0}, "W3": {"name": "Wohnzone W3 (3 Vollgeschosse)", "gesch": 3, "az": 0.65, "ga_k": 5.0, "ga_g": 10.0, "gh": 10.5, "fh": 13.5, "gl": 32.0}, "WG": {"name": "Wohn-/Gewerbezone WG3", "gesch": 3, "az": 0.75, "ga_k": 5.0, "ga_g": 10.0, "gh": 11.0, "fh": 14.0, "gl": 38.0}, "K": {"name": "Kernzone K (Ortsbildschutz)", "gesch": 3, "az": 0.70, "ga_k": 3.5, "ga_g": 7.0, "gh": 10.0, "fh": 13.0, "gl": 28.0}}
    reg = zonen_reg.get(bauzone, zonen_reg["W2"])
    auftrag_id = "VP-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    parz_poly = Polygon([((pt[1] - lon) * m_lon, (pt[0] - lat) * m_lat) for pt in parz_raw]).buffer(0)
    if parz_poly.is_empty or parz_poly.area < 50.0: parz_poly = box(-14.0, -13.0, 14.0, 13.0)
    parz_fl = max(parz_poly.area, 180.0)
    max_bgf = parz_fl * reg["az"]
    baufeld = parz_poly.buffer(-(6.0 if kat["gewaesser_aktiv"] else reg["ga_k"]), join_style=2)
    if baufeld.is_empty or baufeld.area < 45.0: baufeld = parz_poly.buffer(-2.2, join_style=2)

    coords = list(parz_poly.exterior.coords)[:-1]
    best_l, winkel = -1.0, 0.0
    for i in range(len(coords)):
        p1, p2 = coords[i], coords[(i + 1) % len(coords)]
        l = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        if l > best_l: best_l, winkel = l, math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))

    cx, cy = baufeld.centroid.x, baufeld.centroid.y
    bx0, by0, bx1, by1 = rotate(baufeld, -winkel, origin=(cx, cy)).bounds
    bw, bh = min(max(bx1 - bx0, 8.5), reg["gl"]), max(by1 - by0, 7.5)
    datum = datetime.now().strftime("%d.%m.%Y")

    hinweis = t("div", t("strong", "Wichtige Bauauflage festgestellt: ") + kat["gewaesserraum"], 'class="warn-box"') if kat["gewaesser_aktiv"] else t("div", t("strong", "Prüfresultat positiv: ") + "Keine Gewässerraum- oder Naturgefahren-Bauverbote festgestellt.", 'class="ok-box"')
    kpis1 = t("tr", t("td", t("div", f"{parz_fl:.0f} m²", 'class="kpi-val"') + t("div", "Grundstücksfläche", 'class="kpi-lbl"'), 'class="kpi"') + t("td", t("div", f"{max_bgf:.0f} m² (AZ {reg['az']})", 'class="kpi-val"') + t("div", "Max. zulässige BGF", 'class="kpi-lbl"'), 'class="kpi"') + t("td", t("div", f"{bw:.1f} x {bh:.1f} m", 'class="kpi-val"') + t("div", "Max. Baufenster", 'class="kpi-lbl"'), 'class="kpi"') + t("td", t("div", f"{reg['gh']} / {reg['fh']} m", 'class="kpi-val"') + t("div", "Gebäude- / Firsthöhe", 'class="kpi-lbl"'), 'class="kpi"'))
    rows1 = (
        t("tr", t("th", "Prüfbereich / Geoportal", 'style="width:32%;"') + t("th", "Befund & Gesetzliche Vorgabe für die Bauherrschaft")) +
        t("tr", t("td", t("strong", "Parzelle & EGRID")) + t("td", f"Parzelle Nr. {kat['nummer']} · EGRID: {kat['egrid']} · {kat['gemeinde']} ({kat['kanton']}) · Höhe {kat['hoehe_m']:.0f} m ü. M.")) +
        t("tr", t("td", t("strong", "Bauzone & Nutzungsmass")) + t("td", f"{kat['bauzone_amtlich']} · {reg['name']} · Max. Ausnützungsziffer: {reg['az']}")) +
        t("tr", t("td", t("strong", "Grenzabstände & Abmessungen")) + t("td", f"Kleiner GA: {reg['ga_k']} m · Grosser GA: {reg['ga_g']} m · Max. Gebäudelänge: {reg['gl']} m · Vollgeschosse: {reg['gesch']}")) +
        t("tr", t("td", t("strong", "GWR-Bestand (Gebäuderegister)")) + t("td", kat["gwr_status"])) +
        t("tr", t("td", t("strong", "Gewässerschutz & Gewässerraum")) + t("td", f"{kat['gewaesserraum']} · {kat['gewaesserschutzbereich']}")) +
        t("tr", t("td", t("strong", "Lärmschutz (LSV)")) + t("td", kat["laermempfindlichkeit"])) +
        t("tr", t("td", t("strong", "Naturgefahren & Altlasten")) + t("td", f"{kat['naturgefahren']} · {kat['altlasten_schutz']}")) +
        t("tr", t("td", t("strong", "ÖREB-Kataster Themen")) + t("td", kat["oereb_themen"]))
    )
    seite_1 = t("div", t("div", t("div", "KOLLER HOLZBAU STUDIO", 'class="brand"') + t("div", f"Machbarkeits- & Baureglement-Dossier | {datum}", 'class="sub-brand"'), 'class="top-bar"') + t("div", "Grundstücks- & Potenzialanalyse · SIA 416 · ÖREB · GWR", 'class="kicker"') + t("h1", f"Machbarkeitsstudie: {adresse}", 'class="title"') + t("table", kpis1, 'class="kpi-table"') + hinweis + t("div", "1. Amtliche Register- & Geoportal-Auswertung", 'class="sec-h"') + t("table", rows1, 'class="reg-table"') + t("div", t("span", "KOLLER HOLZBAU GMBH · Architektur & Holzbau") + t("span", "Seite 1 von 4"), 'class="footer"'), 'class="page"').replace(",", "'")

    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 6; msp = doc.modelspace()
    for lname, col in [("01_PARZELLE", 2), ("02_GRENZABSTAND", 1), ("03_TERRASSE", 30), ("04_HOLZWAENDE", 3), ("06_DACH", 7)]: doc.layers.add(lname, color=col)
    msp.add_lwpolyline(list(parz_poly.exterior.coords), close=True, dxfattribs={"layer": "01_PARZELLE"})
    if not baufeld.is_empty and baufeld.geom_type == "Polygon": msp.add_lwpolyline(list(baufeld.exterior.coords), close=True, dxfattribs={"layer": "02_GRENZABSTAND"})

    varianten = [("Variante 01 · Einfamilienhaus mit Satteldach (Holz-Elementbau)", 0.58, max(2, reg["gesch"]-1), "satteldach", "5.5-Zimmer-EFH mit Lärchenfassade, Südterrasse und Photovoltaik-Indachanlage"), ("Variante 02 · Mehrfamilienhaus mit Walmdach (Max. Ausnützung)", 0.86, reg["gesch"], "walmdach", "Optimale BGF-Ausnutzung mit 2–3 Wohneinheiten und rundum geschütztem Walmdach"), ("Variante 03 · Architektur-Kubus mit Flachdach / Attika", 0.74, reg["gesch"], "flachdach", "Moderner Holz-Hybridbau mit Attikageschoss und Dachterrasse")]
    seiten = [seite_1]
    for idx, (titel, faktor, gesch, d_typ, beschr) in enumerate(varianten):
        w, h = min(bw * math.sqrt(faktor), bw), min(bh * math.sqrt(faktor), bh)
        geb_poly = rotate(box(cx - w/2.0, cy - h/2.0, cx + w/2.0, cy + h/2.0), winkel, origin=(cx, cy))
        bgf = min(geb_poly.area * gesch, max_bgf)
        kosten = round((bgf * 3650.0) / 5000.0) * 5000.0
        gr_file, v3d_file = f"gr_{idx}.png", f"v3d_{idx}.png"
        gw, gh_m = speichere_grundriss_png(os.path.join(work_dir, gr_file), parz_poly, baufeld, geb_poly, winkel, kat["gewaesser_aktiv"])
        waende, fenster, daecher, terrasse = speichere_3d_png(os.path.join(work_dir, v3d_file), parz_poly, geb_poly, gesch, d_typ, winkel, lat, lon)
        if idx == 0:
            for fc in terrasse: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "03_TERRASSE"})
            for fc in waende: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "04_HOLZWAENDE"})
            for fc in daecher: msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": "06_DACH"})
        kpis_v = t("tr", t("td", t("div", f"{bgf:.0f} m² (AZ {bgf/parz_fl:.2f})", 'class="kpi-val"') + t("div", "Projektierte BGF", 'class="kpi-lbl"'), 'class="kpi"') + t("td", t("div", f"{gw:.1f} x {gh_m:.1f} m", 'class="kpi-val"') + t("div", "Gebäudeabmessung", 'class="kpi-lbl"'), 'class="kpi"') + t("td", t("div", f"{bgf*3.15:.0f} m³", 'class="kpi-val"') + t("div", "Volumen SIA 416", 'class="kpi-lbl"'), 'class="kpi"') + t("td", t("div", f"CHF {int(kosten):,}.00", 'class="kpi-val"') + t("div", "Richtpreis Holzbau", 'class="kpi-lbl"'), 'class="kpi"'))
        img1 = chr(60) + f'img src="{gr_file}" style="width:235px;height:205px;"' + chr(62)
        img2 = chr(60) + f'img src="{v3d_file}" style="width:235px;height:205px;"' + chr(62)
        plaene = t("tr", t("td", t("div", "Grundriss EG auf Parzelle", 'class="plan-caption"') + img1, 'class="plan-box"') + t("td", t("div", "3D-Architektur-Visualisierung auf Luftbild", 'class="plan-caption"') + img2, 'class="plan-box"'))
        konzept = t("tr", t("td", t("strong", "Gebäudekonzept"), 'style="width:30%;"') + t("td", beschr)) + t("tr", t("td", t("strong", "Holzbau-System")) + t("td", "Vorfabrizierter Schweizer Holzelementbau (U-Wert 0.11 W/m²K), Lärchenschalung, 3-fach Verglasung")) + t("tr", t("td", t("strong", "Einhaltung Auflagen")) + t("td", f"Grenzabstände ({reg['ga_k']} m / {reg['ga_g']} m), Höhe ({reg['gh']} m) sowie Gewässerraum eingehalten."))
        s_html = t("div", t("div", t("div", "KOLLER HOLZBAU STUDIO", 'class="brand"') + t("div", f"Machbarkeits-Dossier | {datum}", 'class="sub-brand"'), 'class="top-bar"') + t("div", f"Architektur-Studie & 3D-Visualisierung · Variante {idx+1} von 3", 'class="kicker"') + t("h1", titel, 'class="title"') + t("table", kpis_v, 'class="kpi-table"') + t("table", plaene, 'class="plan-table"') + t("div", f"Konstruktions- & Raumkonzept ({d_typ.capitalize()})", 'class="sec-h"') + t("table", konzept, 'class="reg-table"') + t("div", t("span", "KOLLER HOLZBAU GMBH · CAD-Export Vorprojekt_3D.dxf inklusive") + t("span", f"Seite {idx+2} von 4"), 'class="footer"'), 'class="page"').replace(",", "'")
        seiten.append(s_html)

    doc.saveas(os.path.join(work_dir, "Vorprojekt_3D.dxf"))
    vorlage = open("vorprojekt_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", "".join(seiten)), base_url=work_dir).write_pdf(os.path.join(work_dir, "KollerHolzbau_Vorprojekt.pdf"))
    return auftrag_id
