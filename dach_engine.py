import os, gc, io, re, uuid, math, base64, requests
from datetime import datetime
import numpy as np
import ezdxf
from weasyprint import HTML as WeasyHTML
from shapely.geometry import Polygon, Point, box
from shapely.affinity import rotate
from shapely.ops import triangulate, unary_union
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.image as mpimg
from matplotlib.colors import LightSource
from matplotlib.patches import Polygon as MplPolygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from vorprojekt_engine import wgs84_zu_lv95

FIRMENNAME = "KOLLER HOLZBAU GMBH"
LOGO_DATEI = "logo.png"

cdn_pfad = "https://" + "cdnjs.cloudflare." + "com/ajax/libs/leaflet/1.9.4/"
if not os.path.exists("leaflet.css") or os.path.getsize("leaflet.css") < 5000:
    open("leaflet.css", "wb").write(requests.get(cdn_pfad + "leaflet.min.css", timeout=15).content)
if not os.path.exists("leaflet.js") or os.path.getsize("leaflet.js") < 5000:
    open("leaflet.js", "wb").write(requests.get(cdn_pfad + "leaflet.min.js", timeout=15).content)

def adresse_suchen_proxy(q: str):
    if not q or len(q.strip()) < 3:
        return {"results": list()}
    url_ch = "https://" + "api3.geo." + "admin.ch/rest/services/api/SearchServer"
    params = {"searchText": q, "type": "locations", "origins": "address", "limit": 6}
    return requests.get(url_ch, params=params, timeout=8).json()

def render_download(titel, pdf_url, pdf_text, dxf_url, dxf_text):
    tpl = open("download_vorlage.html", "r", encoding="utf-8").read()
    tpl = tpl.replace("{{TITEL}}", titel)
    tpl = tpl.replace("{{PDF_URL}}", pdf_url).replace("{{PDF_TEXT}}", pdf_text)
    return tpl.replace("{{DXF_URL}}", dxf_url).replace("{{DXF_TEXT}}", dxf_text)

def hole_sonnendach_daten(lat, lon):
    url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
    params = {
        "geometryType": "esriGeometryPoint", "geometry": f"{lon},{lat}", "sr": "4326",
        "layers": "all:ch.bfe.solarenergie-eignung-daecher", "tolerance": "8",
        "mapExtent": f"{lon-0.001},{lat-0.001},{lon+0.001},{lat+0.001}",
        "imageDisplay": "500,500,96", "returnGeometry": "false"
    }
    try:
        resp = requests.get(url_id, params=params, timeout=8).json()
        results = resp.get("results", list())
        if results:
            attrs = results[0].get("attributes", dict())
            neig = float(attrs.get("neigung", 25.0))
            ausr = (float(attrs.get("ausrichtung", 0.0)) + 180.0) % 360.0
            stra = float(attrs.get("gstrahlung", 1150.0))
            return neig, ausr, stra, True
    except Exception:
        pass
    return 25.0, 180.0, 1150.0, False

def hole_swisstopo_luftbild_daten(lat, lon, radius_m=22.0):
    try:
        e, n = wgs84_zu_lv95(lat, lon)
        rx = max(radius_m, 16.0)
        ry = rx * 0.80
        wms = "https://" + "wms.geo." + "admin.ch/?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap"
        bbox = f"{e-rx},{n-ry},{e+rx},{n+ry}"
        img_url = f"{wms}&LAYERS=ch.swisstopo.swissimage&STYLES=default&CRS=EPSG:2056&BBOX={bbox}&WIDTH=560&HEIGHT=448&FORMAT=image/jpeg"
        resp = requests.get(img_url, timeout=8)
        if resp.status_code == 200 and len(resp.content) > 2000:
            return base64.b64encode(resp.content).decode("utf-8"), resp.content, (e, n, rx, ry)
    except Exception:
        pass
    return "", None, None

def erkenne_dachhindernisse(poly, img_bytes, bbox_info, center_lat, center_lon, daten_lat, daten_lon):
    if not img_bytes or not bbox_info:
        return list()
    try:
        img = mpimg.imread(io.BytesIO(img_bytes), format="jpeg").astype(float)
        gray = 0.299 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.114 * img[:, :, 2] if img.ndim == 3 else img
        h_px, w_px = gray.shape
        _, _, rx, ry = bbox_info
        m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(daten_lat))
        dx_c, dy_c = (center_lon - daten_lon) * m_lon, (center_lat - daten_lat) * m_lat
        poly_innen = poly.buffer(-0.60)
        if poly_innen.is_empty:
            return list()
        dach_werte, kand = list(), list()
        for py in range(0, h_px, 2):
            ym = dy_c + ry - (py / float(h_px)) * (2.0 * ry)
            for px in range(0, w_px, 2):
                xm = dx_c - rx + (px / float(w_px)) * (2.0 * rx)
                if poly_innen.contains(Point(xm, ym)):
                    dach_werte.append(gray[py, px]); kand.append((xm, ym, gray[py, px]))
        if len(dach_werte) < 25:
            return list()
        med, std = float(np.median(dach_werte)), max(float(np.std(dach_werte)), 14.0)
        sperr = [box(xm - 0.55, ym - 0.55, xm + 0.55, ym + 0.55) for xm, ym, val in kand if abs(val - med) > 1.95 * std]
        if not sperr:
            return list()
        merged = unary_union(sperr)
        geoms = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        return [g for g in geoms if 0.6 <= g.area <= 12.0]
    except Exception:
        return list()

def platziere_sauberes_modulfeld(poly, pitch, fall_richtung, hindernisse):
    cos_p = max(math.cos(math.radians(min(pitch, 75.0))), 0.25)
    winkel_fall = math.degrees(math.atan2(fall_richtung[1], fall_richtung[0]))
    cx, cy = poly.centroid.x, poly.centroid.y
    arbeits_poly = poly
    for h in hindernisse:
        arbeits_poly = arbeits_poly.difference(h)
    if arbeits_poly.geom_type != "Polygon":
        return list()
    p_rot = rotate(arbeits_poly, -winkel_fall, origin=(cx, cy))
    poly_wahr = Polygon([((x - cx) / cos_p + cx, y) for x, y in list(p_rot.exterior.coords)]).buffer(0)
    for h in hindernisse:
        h_rot = rotate(h, -winkel_fall, origin=(cx, cy))
        poly_wahr = poly_wahr.difference(Polygon([((x - cx) / cos_p + cx, y) for x, y in list(h_rot.exterior.coords)]).buffer(0))
    nutz_wahr = poly_wahr.buffer(-0.45, join_style=2)
    if nutz_wahr.is_empty or nutz_wahr.area < 3.8:
        return list()
    beste_module = list()
    for mod_x, mod_y in [(1.15, 1.77), (1.77, 1.15)]:
        minx, miny, maxx, maxy = nutz_wahr.bounds
        raster, ix, x = dict(), 0, minx + 0.03
        while x + mod_x <= maxx:
            iy, y = 0, miny + 0.03
            while y + mod_y <= maxy:
                m_wahr = box(x, y, x + mod_x - 0.02, y + mod_y - 0.02)
                if nutz_wahr.contains(m_wahr):
                    raster[(ix, iy)] = m_wahr
                y += mod_y; iy += 1
            x += mod_x; ix += 1
        gefiltert = [m for (ix, iy), m in raster.items() if any((ix + dx, iy + dy) in raster for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)])]
        if len(gefiltert) > len(beste_module):
            beste_module = gefiltert
    if len(beste_module) < 4:
        return list()
    return [rotate(Polygon([((mx - cx) * cos_p + cx, my) for mx, my in list(m.exterior.coords)]), winkel_fall, origin=(cx, cy)) for m in beste_module]
def verarbeite_auftrag(daten):
    auftrag_id = str(uuid.uuid4())[:8]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)
    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(daten.lat))
    polygone, flaechen_wgs84, alle_lats, alle_lons = list(), list(), list(), list()

    for fl in daten.flaechen:
        for pt in fl:
            alle_lats.append(float(pt[0])); alle_lons.append(float(pt[1]))
        p = Polygon([((pt[1] - daten.lon) * m_lon, (pt[0] - daten.lat) * m_lat) for pt in fl]).buffer(0)
        if not p.is_empty and p.area > 0.5:
            polygone.append(p)
            flaechen_wgs84.append((float(np.mean([pt[0] for pt in fl])), float(np.mean([pt[1] for pt in fl]))))

    dach_lat = (min(alle_lats) + max(alle_lats)) / 2.0 if alle_lats else daten.lat
    dach_lon = (min(alle_lons) + max(alle_lons)) / 2.0 if alle_lons else daten.lon
    luftbild_radius = max((max(alle_lons)-min(alle_lons))*m_lon, (max(alle_lats)-min(alle_lats))*m_lat)*0.95 + 6.0 if alle_lats else 22.0
    luftbild_b64, luftbild_bytes, bbox_info = hole_swisstopo_luftbild_daten(dach_lat, dach_lon, luftbild_radius)

    alle_eckpunkte = [pt for p in polygone for pt in list(p.exterior.coords)[:-1]]
    for idx, p in enumerate(polygone):
        coords, neu = list(p.exterior.coords)[:-1], list()
        for i in range(len(coords)):
            p1, p2 = coords[i], coords[(i + 1) % len(coords)]
            neu.append(p1)
            seg_vec = np.array([p2[0] - p1[0], p2[1] - p1[1]])
            seg_len = np.linalg.norm(seg_vec)
            if seg_len > 0.1:
                for ep in alle_eckpunkte:
                    if math.hypot(ep[0]-p1[0], ep[1]-p1[1]) > 0.05 and math.hypot(ep[0]-p2[0], ep[1]-p2[1]) > 0.05:
                        t = np.dot(np.array([ep[0]-p1[0], ep[1]-p1[1]]), seg_vec) / (seg_len**2)
                        if 0.0 < t < 1.0 and math.hypot(ep[0]-(p1[0]+t*seg_vec[0]), ep[1]-(p1[1]+t*seg_vec[1])) < 0.15:
                            neu.append(ep)
        if len(neu) > len(coords):
            polygone[idx] = Polygon(neu).buffer(0)

    kanten_zaehler = dict()
    for p in polygone:
        c = list(p.exterior.coords)[:-1]
        for i in range(len(c)):
            a, b = c[i], c[(i + 1) % len(c)]
            key = tuple(sorted([(round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))]))
            kanten_zaehler[key] = kanten_zaehler.get(key, 0) + 1

    ebenen = list()
    for poly, (c_lat, c_lon) in zip(polygone, flaechen_wgs84):
        pitch, az, strahlung, _ = hole_sonnendach_daten(c_lat, c_lon)
        coords, c_xy = list(poly.exterior.coords)[:-1], np.array([poly.centroid.x, poly.centroid.y])
        best_trauf_len, p_trauf_start, n_anstieg = -1.0, np.array(coords[0]), np.array([0.0, 1.0])
        for i in range(len(coords)):
            a, b = coords[i], coords[(i + 1) % len(coords)]
            key = tuple(sorted([(round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))]))
            if kanten_zaehler.get(key, 0) == 1:
                l = math.hypot(b[0] - a[0], b[1] - a[1])
                if l > best_trauf_len:
                    best_trauf_len, p_trauf_start = l, np.array(a)
                    n_cand = np.array([-(b[1] - a[1]) / l, (b[0] - a[0]) / l])
                    n_anstieg = -n_cand if np.dot(c_xy - p_trauf_start, n_cand) < 0 else n_cand
        tan_p = math.tan(math.radians(min(max(pitch, 5.0), 75.0)))
        ebenen.append({"poly": poly, "pitch": pitch, "az": az, "strahlung": strahlung, "coords": coords, "p0": p_trauf_start, "n_anstieg": n_anstieg, "tan_p": tan_p, "wahre_fl": poly.area / max(math.cos(math.radians(pitch)), 0.2)})

    beste_ebene = max(ebenen, key=lambda e: e["strahlung"] * e["wahre_fl"])
    erkannte_hindernisse = erkenne_dachhindernisse(beste_ebene["poly"], luftbild_bytes, bbox_info, dach_lat, dach_lon, daten.lat, daten.lon)
    alle_solarmodule = platziere_sauberes_modulfeld(beste_ebene["poly"], beste_ebene["pitch"], beste_ebene["n_anstieg"], erkannte_hindernisse)
    kwp_gesamt = len(alle_solarmodule) * 0.440
    gesamt_ertrag_kwh = kwp_gesamt * min(max(beste_ebene["strahlung"] * 0.82, 820.0), 1180.0)

    punkt_z_werte = dict()
    for eb in ebenen:
        for vx, vy in eb["coords"]:
            punkt_z_werte.setdefault((round(vx, 1), round(vy, 1)), list()).append(max(0.0, float(np.dot(np.array([vx, vy]) - eb["p0"], eb["n_anstieg"]))) * eb["tan_p"])
    verschweisst = {k: (0.0 if min(z_l) < 0.15 else float(np.mean(z_l))) for k, z_l in punkt_z_werte.items()}

    dachflaechen = list()
    for eb in ebenen:
        poly, pitch, coords = eb["poly"], eb["pitch"], eb["coords"]
        pts_3d_arr = np.array([[vx, vy, verschweisst[(round(vx, 1), round(vy, 1))]] for vx, vy in coords], dtype=float)
        tris = list()
        _, _, vh = np.linalg.svd(pts_3d_arr - pts_3d_arr.mean(axis=0))
        norm = vh[2] if vh[2][2] >= 0 else -vh[2]
        p0 = pts_3d_arr.mean(axis=0)
        for t in triangulate(poly):
            if poly.contains(t.representative_point()):
                t_pts = list()
                for tx, ty in list(t.exterior.coords)[:-1]:
                    dists = [math.hypot(tx - p[0], ty - p[1]) for p in pts_3d_arr]
                    min_i = int(np.argmin(dists))
                    tz = pts_3d_arr[min_i, 2] if dists[min_i] < 0.08 else p0[2] - (norm[0]*(tx - p0[0]) + norm[1]*(ty - p0[1])) / max(norm[2], 0.2)
                    t_pts.append([tx, ty, tz])
                tris.append(np.array(t_pts, dtype=float))
        dachflaechen.append({"poly": poly, "pts_3d": pts_3d_arr, "tris_3d": tris, "flaeche": eb["wahre_fl"], "neigung": pitch, "zentrum": (poly.representative_point().x, poly.representative_point().y)})

    dachflaechen.sort(key=lambda x: x["flaeche"], reverse=True)
    for i, df in enumerate(dachflaechen):
        df["buchstabe"] = chr(65 + i) if i < 26 else f"F{i+1}"

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    doc.layers.add("DACH_3D", color=5)
    for df in dachflaechen:
        for tri in df["tris_3d"]:
            msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in tri], dxfattribs={"layer": "DACH_3D"})
    doc.saveas(os.path.join(work_dir, "Dachmodell_3D.dxf"))
def verarbeite_auftrag(daten):
    auftrag_id = str(uuid.uuid4())[:8]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)
    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(daten.lat))
    polygone, flaechen_wgs84, alle_lats, alle_lons = list(), list(), list(), list()

    for fl in daten.flaechen:
        for pt in fl:
            alle_lats.append(float(pt[0])); alle_lons.append(float(pt[1]))
        p = Polygon([((pt[1] - daten.lon) * m_lon, (pt[0] - daten.lat) * m_lat) for pt in fl]).buffer(0)
        if not p.is_empty and p.area > 0.5:
            polygone.append(p)
            flaechen_wgs84.append((float(np.mean([pt[0] for pt in fl])), float(np.mean([pt[1] for pt in fl]))))

    dach_lat = (min(alle_lats) + max(alle_lats)) / 2.0 if alle_lats else daten.lat
    dach_lon = (min(alle_lons) + max(alle_lons)) / 2.0 if alle_lons else daten.lon
    luftbild_radius = max((max(alle_lons)-min(alle_lons))*m_lon, (max(alle_lats)-min(alle_lats))*m_lat)*0.95 + 6.0 if alle_lats else 22.0
    luftbild_b64, luftbild_bytes, bbox_info = hole_swisstopo_luftbild_daten(dach_lat, dach_lon, luftbild_radius)

    alle_eckpunkte = [pt for p in polygone for pt in list(p.exterior.coords)[:-1]]
    for idx, p in enumerate(polygone):
        coords, neu = list(p.exterior.coords)[:-1], list()
        for i in range(len(coords)):
            p1, p2 = coords[i], coords[(i + 1) % len(coords)]
            neu.append(p1)
            seg_vec = np.array([p2[0] - p1[0], p2[1] - p1[1]])
            seg_len = np.linalg.norm(seg_vec)
            if seg_len > 0.1:
                for ep in alle_eckpunkte:
                    if math.hypot(ep[0]-p1[0], ep[1]-p1[1]) > 0.05 and math.hypot(ep[0]-p2[0], ep[1]-p2[1]) > 0.05:
                        t = np.dot(np.array([ep[0]-p1[0], ep[1]-p1[1]]), seg_vec) / (seg_len**2)
                        if 0.0 < t < 1.0 and math.hypot(ep[0]-(p1[0]+t*seg_vec[0]), ep[1]-(p1[1]+t*seg_vec[1])) < 0.15:
                            neu.append(ep)
        if len(neu) > len(coords):
            polygone[idx] = Polygon(neu).buffer(0)

    kanten_zaehler = dict()
    for p in polygone:
        c = list(p.exterior.coords)[:-1]
        for i in range(len(c)):
            a, b = c[i], c[(i + 1) % len(c)]
            key = tuple(sorted([(round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))]))
            kanten_zaehler[key] = kanten_zaehler.get(key, 0) + 1

    ebenen = list()
    for poly, (c_lat, c_lon) in zip(polygone, flaechen_wgs84):
        pitch, az, strahlung, _ = hole_sonnendach_daten(c_lat, c_lon)
        coords, c_xy = list(poly.exterior.coords)[:-1], np.array([poly.centroid.x, poly.centroid.y])
        best_trauf_len, p_trauf_start, n_anstieg = -1.0, np.array(coords[0]), np.array([0.0, 1.0])
        for i in range(len(coords)):
            a, b = coords[i], coords[(i + 1) % len(coords)]
            key = tuple(sorted([(round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))]))
            if kanten_zaehler.get(key, 0) == 1:
                l = math.hypot(b[0] - a[0], b[1] - a[1])
                if l > best_trauf_len:
                    best_trauf_len, p_trauf_start = l, np.array(a)
                    n_cand = np.array([-(b[1] - a[1]) / l, (b[0] - a[0]) / l])
                    n_anstieg = -n_cand if np.dot(c_xy - p_trauf_start, n_cand) < 0 else n_cand
        tan_p = math.tan(math.radians(min(max(pitch, 5.0), 75.0)))
        ebenen.append({"poly": poly, "pitch": pitch, "az": az, "strahlung": strahlung, "coords": coords, "p0": p_trauf_start, "n_anstieg": n_anstieg, "tan_p": tan_p, "wahre_fl": poly.area / max(math.cos(math.radians(pitch)), 0.2)})

    beste_ebene = max(ebenen, key=lambda e: e["strahlung"] * e["wahre_fl"])
    erkannte_hindernisse = erkenne_dachhindernisse(beste_ebene["poly"], luftbild_bytes, bbox_info, dach_lat, dach_lon, daten.lat, daten.lon)
    alle_solarmodule = platziere_sauberes_modulfeld(beste_ebene["poly"], beste_ebene["pitch"], beste_ebene["n_anstieg"], erkannte_hindernisse)
    kwp_gesamt = len(alle_solarmodule) * 0.440
    gesamt_ertrag_kwh = kwp_gesamt * min(max(beste_ebene["strahlung"] * 0.82, 820.0), 1180.0)

    punkt_z_werte = dict()
    for eb in ebenen:
        for vx, vy in eb["coords"]:
            punkt_z_werte.setdefault((round(vx, 1), round(vy, 1)), list()).append(max(0.0, float(np.dot(np.array([vx, vy]) - eb["p0"], eb["n_anstieg"]))) * eb["tan_p"])
    verschweisst = {k: (0.0 if min(z_l) < 0.15 else float(np.mean(z_l))) for k, z_l in punkt_z_werte.items()}

    dachflaechen = list()
    for eb in ebenen:
        poly, pitch, coords = eb["poly"], eb["pitch"], eb["coords"]
        pts_3d_arr = np.array([[vx, vy, verschweisst[(round(vx, 1), round(vy, 1))]] for vx, vy in coords], dtype=float)
        tris = list()
        _, _, vh = np.linalg.svd(pts_3d_arr - pts_3d_arr.mean(axis=0))
        norm = vh[2] if vh[2][2] >= 0 else -vh[2]
        p0 = pts_3d_arr.mean(axis=0)
        for t in triangulate(poly):
            if poly.contains(t.representative_point()):
                t_pts = list()
                for tx, ty in list(t.exterior.coords)[:-1]:
                    dists = [math.hypot(tx - p[0], ty - p[1]) for p in pts_3d_arr]
                    min_i = int(np.argmin(dists))
                    tz = pts_3d_arr[min_i, 2] if dists[min_i] < 0.08 else p0[2] - (norm[0]*(tx - p0[0]) + norm[1]*(ty - p0[1])) / max(norm[2], 0.2)
                    t_pts.append([tx, ty, tz])
                tris.append(np.array(t_pts, dtype=float))
        dachflaechen.append({"poly": poly, "pts_3d": pts_3d_arr, "tris_3d": tris, "flaeche": eb["wahre_fl"], "neigung": pitch, "zentrum": (poly.representative_point().x, poly.representative_point().y)})

    dachflaechen.sort(key=lambda x: x["flaeche"], reverse=True)
    for i, df in enumerate(dachflaechen):
        df["buchstabe"] = chr(65 + i) if i < 26 else f"F{i+1}"

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    doc.layers.add("DACH_3D", color=5)
    for df in dachflaechen:
        for tri in df["tris_3d"]:
            msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in tri], dxfattribs={"layer": "DACH_3D"})
    doc.saveas(os.path.join(work_dir, "Dachmodell_3D.dxf"))
    def fmt(val, dec=2): return f"{val:.{dec}f}".replace(".", ",")
    netto = sum(d["flaeche"] for d in dachflaechen)
    hauptneigung = np.average([d["neigung"] for d in dachflaechen], weights=[d["flaeche"] for d in dachflaechen])
    logo_html = f'\x3cimg src="data:image/png;base64,{base64.b64encode(open(LOGO_DATEI, "rb").read()).decode("utf-8")}" style="height:42px;"\x3e' if os.path.exists(LOGO_DATEI) else f'\x3cdiv style="font-weight:900;font-size:15pt;color:#1E3A5F;"\x3e{FIRMENNAME}\x3c/div\x3e'
    luftbild_box = f'\x3cimg src="data:image/jpeg;base64,{luftbild_b64}" style="width:100%; max-height:195px; object-fit:cover; border-radius:4px;"\x3e' if luftbild_b64 else ''
    html = open("vorlage.html", "r", encoding="utf-8").read() if os.path.exists("vorlage.html") else "{{SOLAR_SEITE}}"
    neig_zeilen = "".join([f"\x3ctr\x3e\x3ctd\x3e\x3cb\x3e{fmt(d['neigung'], 1)}°\x3c/b\x3e\x3c/td\x3e\x3ctd\x3e\x3cb\x3e{fmt(d['flaeche'])}\x3c/b\x3e\x3c/td\x3e\x3ctd\x3e\x3cb\x3e{round((d['flaeche']/netto)*100)}%\x3c/b\x3e\x3c/td\x3e\x3c/tr\x3e" for d in dachflaechen])
    stufen = [0, 6, 9, 11, 13, 16, 21]
    anz_mod = len(alle_solarmodule)
    brutto_k = round((kwp_gesamt * 2150.0) / 100.0) * 100.0 if anz_mod > 0 else 0.0
    foerd = round((kwp_gesamt * 380.0) / 50.0) * 50.0 if anz_mod > 0 else 0.0
    netto_k = max(0.0, brutto_k - foerd)
    ersp = round(gesamt_ertrag_kwh * 0.24)
    amort = (netto_k / ersp) if ersp > 0 else 0.0

    solar_seite = (
        '\x3cdiv class="page"\x3e\x3cdiv class="accent-bar"\x3e\x3c/div\x3e\x3cdiv\x3e'
        '\x3cdiv class="header"\x3e\x3cdiv\x3e\x3cdiv class="doc-kicker"\x3eSolartechnik\x3c/div\x3e'
        '\x3cdiv class="page-title"\x3ePhotovoltaik-Analyse\x3c/div\x3e'
        f'\x3cdiv style="font-size:9pt;color:#475569;"\x3e\x3cstrong\x3eObjekt:\x3c/strong\x3e {daten.adresse}\x3c/div\x3e\x3c/div\x3e'
        f'\x3cdiv class="plan-meta"\x3e440 Wp\x3cbr\x3e{datetime.now().strftime("%d.%m.%Y")}\x3c/div\x3e\x3c/div\x3e'
        '\x3cdiv class="cad-frame" style="padding:12px;"\x3e\x3cimg src="img_solar.png" style="max-height:285px;max-width:95%;"\x3e\x3c/div\x3e'
        '\x3cdiv class="grid-2" style="margin-top:12px;"\x3e'
        '\x3cdiv class="card"\x3e\x3cdiv class="card-title"\x3e\x3cspan\x3eKennzahlen\x3c/span\x3e\x3cspan\x3esonnendach.ch\x3c/span\x3e\x3c/div\x3e'
        f'\x3ctable class="data-table"\x3e\x3ctr\x3e\x3ctd\x3eModule:\x3c/td\x3e\x3ctd class="val"\x3e{anz_mod} Stk.\x3c/td\x3e\x3c/tr\x3e'
        f'\x3ctr\x3e\x3ctd\x3eLeistung:\x3c/td\x3e\x3ctd class="val"\x3e{fmt(kwp_gesamt)} kWp\x3c/td\x3e\x3c/tr\x3e'
        f'\x3ctr\x3e\x3ctd\x3eJahresertrag:\x3c/td\x3e\x3ctd class="val"\x3e{int(round(gesamt_ertrag_kwh)):,} kWh\x3c/td\x3e\x3c/tr\x3e\x3c/table\x3e\x3c/div\x3e'
        '\x3cdiv class="card"\x3e\x3cdiv class="card-title"\x3e\x3cspan\x3eWirtschaftlichkeit\x3c/span\x3e\x3cspan\x3eCHF\x3c/span\x3e\x3c/div\x3e'
        f'\x3ctable class="data-table"\x3e\x3ctr\x3e\x3ctd\x3eBrutto inkl. Montage:\x3c/td\x3e\x3ctd class="val"\x3eCHF {int(brutto_k):,}.00\x3c/td\x3e\x3c/tr\x3e'
        f'\x3ctr\x3e\x3ctd\x3eAbzgl. Pronovo EIV:\x3c/td\x3e\x3ctd class="val"\x3e- CHF {int(foerd):,}.00\x3c/td\x3e\x3c/tr\x3e'
        f'\x3ctr\x3e\x3ctd\x3e\x3cb\x3eNetto-Investition:\x3c/b\x3e\x3c/td\x3e\x3ctd class="val"\x3e\x3cb\x3eCHF {int(netto_k):,}.00\x3c/b\x3e\x3c/td\x3e\x3c/tr\x3e'
        f'\x3ctr\x3e\x3ctd\x3eAmortisation:\x3c/td\x3e\x3ctd class="val"\x3eØ {fmt(amort, 1)} J.\x3c/td\x3e\x3c/tr\x3e\x3c/table\x3e\x3c/div\x3e\x3c/div\x3e\x3c/div\x3e'
        f'\x3cdiv class="footer"\x3e\x3cspan\x3eKOLLER HOLZBAU GMBH | {daten.adresse}\x3c/span\x3e\x3cspan\x3e06 / 06\x3c/span\x3e\x3c/div\x3e\x3c/div\x3e'
    ).replace(",", "'")

    ersetzungen = {
        "{{LOGO}}": logo_html, "{{ADRESSE}}": daten.adresse, "{{DATUM}}": datetime.now().strftime("%d.%m.%Y"),
        "{{ANZAHL}}": str(len(dachflaechen)), "{{NEIGUNG}}": fmt(hauptneigung, 1), "{{NETTO}}": fmt(netto),
        "{{BRUTTO11}}": fmt(netto*1.11), "{{GRAT}}": fmt(kanten_summen["Grat"]), "{{TRAUFE}}": fmt(kanten_summen["Traufe"]),
        "{{ORTGANG}}": fmt(kanten_summen["Ortgang"]), "{{FIRST}}": fmt(kanten_summen["First"]), "{{KEHLE}}": fmt(kanten_summen["Kehle"]),
        "{{FIRSTBLECH}}": "0,00", "{{FENSTER_ANZ}}": "0", "{{FENSTER_M}}": "0,00", "{{KAMIN_ANZ}}": str(len(erkannte_hindernisse)),
        "{{KAMIN_RUECK}}": "0,00", "{{KAMIN_STUFE}}": "0,00", "{{KAMIN_FRONT}}": "0,00", "{{GEGENBLECH}}": "0,00",
        "{{NEIG_ZEILEN}}": neig_zeilen, "{{V_TH}}": "".join([f"\x3cth\x3e{v}%\x3c/th\x3e" for v in stufen]),
        "{{V_TD}}": "".join([f"\x3ctd\x3e{fmt(netto*(1+v/100))}\x3c/td\x3e" for v in stufen]),
        "{{LUFTBILD_BOX}}": luftbild_box, "{{SOLAR_SEITE}}": solar_seite
    }
    for k, v in ersetzungen.items():
        html = html.replace(k, v)
    html = re.sub(r'\x3cdiv class="page-title"\x3e([^\x3c]+)\x3c/div\x3e', rf'\x3cdiv class="page-title"\x3e\1\x3c/div\x3e\x3cdiv style="font-size:9pt;color:#475569;"\x3e\x3cstrong\x3eObjekt:\x3c/strong\x3e {daten.adresse}\x3c/div\x3e', html)
    for img_name in ["img_clean.png", "img_neigung.png", "img_flaeche.png", "img_kanten.png", "img_buchstaben.png", "img_3d_sw.png", "img_3d_so.png", "img_3d_nw.png", "img_3d_no.png", "img_solar.png"]:
        p_img = os.path.join(work_dir, img_name)
        if os.path.exists(p_img):
            b64_str = base64.b64encode(open(p_img, "rb").read()).decode("utf-8")
            html = html.replace(f'src="{img_name}"', f'src="data:image/png;base64,{b64_str}"')
    WeasyHTML(string=html).write_pdf(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))
    gc.collect()
    return auftrag_id
