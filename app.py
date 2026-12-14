import os, gc, io, re, uuid, math, base64, requests
from datetime import datetime
import numpy as np
import ezdxf, stripe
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
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

GOOGLE_API_KEY = "AIzaSyAOOv3xoaveaaFWkXjA8x5kD5Qes9LaHhc"
STRIPE_SECRET_KEY = "sk_test_DEIN_STRIPE_KEY"
DOMAIN_URL = ""
FIRMENNAME = "KOLLER HOLZBAU GMBH"
LOGO_DATEI = "logo.png"

stripe.api_key = STRIPE_SECRET_KEY
app = FastAPI()
os.makedirs("auftraege", exist_ok=True)

cdn_pfad = "https://" + "cdnjs.cloudflare." + "com/ajax/libs/leaflet/1.9.4/"
if not os.path.exists("leaflet.css") or os.path.getsize("leaflet.css") < 5000:
    open("leaflet.css", "wb").write(requests.get(cdn_pfad + "leaflet.min.css", timeout=15).content)
if not os.path.exists("leaflet.js") or os.path.getsize("leaflet.js") < 5000:
    open("leaflet.js", "wb").write(requests.get(cdn_pfad + "leaflet.min.js", timeout=15).content)

class DachAuftrag(BaseModel):
    adresse: str
    lat: float
    lon: float
    flaechen: list

@app.get("/", response_class=HTMLResponse)
def startseite():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()

@app.get("/leaflet.css")
def get_leaflet_css():
    return FileResponse("leaflet.css", media_type="text/css")

@app.get("/leaflet.js")
def get_leaflet_js():
    return FileResponse("leaflet.js", media_type="application/javascript")

@app.get("/api/suche")
def adresse_suchen_proxy(q: str):
    if not q or len(q.strip()) < 3:
        return {"results": list()}
    url_ch = "https://" + "api3.geo." + "admin.ch/rest/services/api/SearchServer"
    resp = requests.get(url_ch, params={"searchText": q, "type": "locations", "origins": "address", "limit": 6}, timeout=8)
    return resp.json()
def wgs84_zu_lv95(lat, lon):
    url = "https://" + "geodesy.geo." + "admin.ch/reframe/wgs84tolv95"
    res = requests.get(url, params={"easting": lon, "northing": lat, "format": "json"}, timeout=6).json()
    return float(res["easting"]), float(res["northing"])

def lv95_zu_wgs84(e, n):
    url = "https://" + "geodesy.geo." + "admin.ch/reframe/lv95towgs84"
    res = requests.get(url, params={"easting": e, "northing": n, "format": "json"}, timeout=6).json()
    return float(res["northing"]), float(res["easting"])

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
            return float(attrs.get("neigung", 25.0)), (float(attrs.get("ausrichtung", 0.0)) + 180.0) % 360.0, float(attrs.get("gstrahlung", 1150.0)), True
    except Exception:
        pass
    return 25.0, 180.0, 1150.0, False

def hole_swisstopo_luftbild_daten(lat, lon, radius_m=22.0):
    try:
        e, n = wgs84_zu_lv95(lat, lon)
        rx = max(radius_m, 16.0)
        ry = rx * 0.80
        wms = "https://" + "wms.geo." + "admin.ch/?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap"
        img_url = f"{wms}&LAYERS=ch.swisstopo.swissimage&STYLES=default&CRS=EPSG:2056&BBOX={e-rx},{n-ry},{e+rx},{n+ry}&WIDTH=560&HEIGHT=448&FORMAT=image/jpeg"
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

def verarbeite_auftrag(auftrag_id, daten: DachAuftrag):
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
        tris = [np.array([[tx, ty, 0.0] for tx, ty in list(t.exterior.coords)[:-1]]) for t in triangulate(poly) if poly.contains(t.representative_point())]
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

    html = open("vorlage.html", "r", encoding="utf-8").read() if os.path.exists("vorlage.html") else "Dachbericht"
    html = html.replace("{{ADRESSE}}", daten.adresse).replace("{{DATUM}}", datetime.now().strftime("%d.%m.%Y"))
    WeasyHTML(string=html).write_pdf(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))

@app.post("/api/create-checkout")
def create_checkout(daten: DachAuftrag):
    auftrag_id = str(uuid.uuid4())[:8]
    verarbeite_auftrag(auftrag_id, daten)
    return {"checkout_url": f"{DOMAIN_URL}/download/{auftrag_id}"}

@app.get("/download/{auftrag_id}", response_class=HTMLResponse)
def download_seite(auftrag_id: str):
    p = f"/file/{auftrag_id}/KollerHolzbau_Dachbericht.pdf"
    d = f"/file/{auftrag_id}/Dachmodell_3D.dxf"
    return f"<h2>Dachbericht bereit</h2><p><a href='{p}'>1. PDF herunterladen</a></p><p><a href='{d}'>2. 3D-DXF herunterladen</a></p>"

@app.get("/file/{auftrag_id}/{dateiname}")
def hole_datei(auftrag_id: str, dateiname: str):
    pfad = os.path.join("auftraege", auftrag_id, dateiname)
    if not os.path.exists(pfad):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return FileResponse(pfad, filename=dateiname)
@app.get("/api/parzelle")
def lade_kataster_parzelle(lat: float, lon: float, adresse: str = ""):
    rhein_lon = 9.486 + (lat - 47.08) * 0.28
    ist_fl = (47.048 <= lat <= 47.275) and (lon > rhein_lon) and (lon <= 9.64)
    land, kanton = ("FL", "FL") if ist_fl else ("CH", "SG")
    gemeinde = adresse.split(",")[-1].strip() if "," in adresse else ("Vaduz" if ist_fl else "Wartau")
    ring, flaeche, nr, egrid = list(), 720.0, "3812", "CH-74928104921"

    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)
        url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
        params = {
            "geometryType": "esriGeometryPoint", "geometry": f"{e0},{n0}", "sr": "2056",
            "layers": "all:ch.kantone.cadastralwebmap-farbe,ch.swisstopo-vd.amtliche-vermessung",
            "tolerance": "10", "mapExtent": f"{e0-80},{n0-80},{e0+80},{n0+80}",
            "imageDisplay": "500,500,96", "returnGeometry": "true", "geometryFormat": "geojson"
        }
        resp = requests.get(url_id, params=params, timeout=8).json()
        for res in resp.get("results", list()):
            geom = res.get("geometry", dict())
            coords = geom.get("coordinates", list())
            if geom.get("type") == "Polygon" and coords:
                lv_pts = coords[0]
                flaeche = Polygon(lv_pts).area
                ring = [list(lv95_zu_wgs84(p[0], p[1])) for p in lv_pts]
                attrs = res.get("attributes", dict())
                if attrs.get("number"): nr = str(attrs.get("number"))
                if attrs.get("egris_egrid"): egrid = str(attrs.get("egris_egrid"))
                break
    except Exception:
        pass

    if len(ring) < 3:
        d_lat, d_lon = 12.5 / 111132.0, 14.5 / (111320.0 * math.cos(math.radians(lat)))
        ring = [[lat-d_lat, lon-d_lon], [lat-d_lat, lon+d_lon], [lat+d_lat, lon+d_lon], [lat+d_lat, lon-d_lon]]
        flaeche = 725.0

    return {
        "polygon": ring, "flaeche": round(flaeche, 1), "nummer": nr, "egrid": egrid,
        "land": land, "kanton": kanton, "gemeinde": gemeinde, "bauzone": "Wohnzone W2",
        "grenzabstand_klein": 4.0, "grenzabstand_gross": 8.0, "ausnuetzung": 0.50
    }

def zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel):
    fig, ax = plt.subplots(figsize=(5.4, 4.4), dpi=170)
    px, py = parz_poly.exterior.xy
    ax.fill(px, py, facecolor="#F8FAFC", edgecolor="#1E293B", linewidth=1.8)
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        bx, by = baufeld.exterior.xy
        ax.plot(bx, by, color="#DC2626", linestyle="--", linewidth=1.1)

    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    geb_lokal = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = geb_lokal.bounds
    w, h = x1 - x0, y1 - y0
    wand, terrasse = box(x0, y0, x1, y1), box(x0, y0 - 2.4, x1, y0)
    for poly_l, fc, ec, lw in [(terrasse, "#E2E8F0", "#64748B", 0.9), (wand, "#FFFFFF", "#1E3A5F", 2.2)]:
        pr = rotate(poly_l, winkel, origin=(cx, cy))
        rx, ry = pr.exterior.xy
        ax.fill(rx, ry, facecolor=fc, edgecolor=ec, linewidth=lw)

    ym, xm1, xm2, xm3 = y0 + h * 0.52, x0 + w * 0.62, x0 + w * 0.38, x0 + w * 0.72
    raeume = [
        (box(x0, y0, xm1, ym), f"Wohnen/Essen\n{(xm1-x0)*(ym-y0):.1f} m²"),
        (box(xm1, y0, x1, ym), f"Küche\n{(x1-xm1)*(ym-y0):.1f} m²"),
        (box(x0, ym, xm2, y1), f"Zimmer 1\n{(xm2-x0)*(y1-ym):.1f} m²"),
        (box(xm2, ym, xm3, y1), f"Zimmer 2\n{(xm3-xm2)*(y1-ym):.1f} m²"),
        (box(xm3, ym, x1, y1), f"Bad/WC\n{(x1-xm3)*(y1-ym):.1f} m²"),
        (terrasse, f"Terrasse\n{w*2.4:.1f} m²")
    ]
    for r_box, label in raeume:
        rr = rotate(r_box, winkel, origin=(cx, cy))
        rx, ry = rr.exterior.xy
        ax.plot(rx, ry, color="#334155", linewidth=0.9)
        ax.text(rr.centroid.x, rr.centroid.y, label, fontsize=6.2, fontweight="bold", ha="center", va="center")

    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8")

def zeichne_3d_architektur_haus(parz_poly, geb_poly, geschosse, dachform):
    fig = plt.figure(figsize=(5.2, 4.0), dpi=170)
    ax = fig.add_subplot(111, projection="3d")
    ls = LightSource(azdeg=315, altdeg=42)
    px, py = parz_poly.exterior.xy
    ax.add_collection3d(Poly3DCollection([np.array([[x, y, 0.0] for x, y in zip(px, py)])], facecolor="#E2E8F0", edgecolor="#64748B", alpha=0.65), autolim=False)

    th = geschosse * 2.85
    coords = list(geb_poly.exterior.coords)[:-1]
    wand_faces = [np.array([[coords[i][0], coords[i][1], 0], [coords[(i+1)%len(coords)][0], coords[(i+1)%len(coords)][1], 0], [coords[(i+1)%len(coords)][0], coords[(i+1)%len(coords)][1], th], [coords[i][0], coords[i][1], th]]) for i in range(len(coords))]
    dach_poly = geb_poly.buffer(0.65, join_style=2)
    dc = list(dach_poly.exterior.coords)[:-1]
    fh = th + 2.2
    dach_faces = [np.array([[p[0], p[1], th + 0.35] for p in dc])] if (dachform == "flachdach" or len(dc) < 4) else [
        np.array([[dc[0][0], dc[0][1], th], [dc[1][0], dc[1][1], th], [(dc[1][0]+dc[2][0])/2, (dc[1][1]+dc[2][1])/2, fh], [(dc[0][0]+dc[3][0])/2, (dc[0][1]+dc[3][1])/2, fh]]),
        np.array([[dc[2][0], dc[2][1], th], [dc[3][0], dc[3][1], th], [(dc[0][0]+dc[3][0])/2, (dc[0][1]+dc[3][1])/2, fh], [(dc[1][0]+dc[2][0])/2, (dc[1][1]+dc[2][1])/2, fh]])
    ]
    ax.add_collection3d(Poly3DCollection(wand_faces, facecolors=["#F1F5F9"]*len(wand_faces), edgecolors="#1E3A5F", shade=True, lightsource=ls), autolim=False)
    ax.add_collection3d(Poly3DCollection(dach_faces, facecolors=["#334155"]*len(dach_faces), edgecolors="#0F172A", shade=True, lightsource=ls), autolim=False)
    px0, py0, px1, py1 = parz_poly.bounds
    ax.set_xlim(px0, px1); ax.set_ylim(py0, py1); ax.set_zlim(0, fh + 1.5)
    ax.set_box_aspect([max(px1-px0, 1), max(py1-py0, 1), fh + 1.5])
    ax.view_init(elev=25, azim=228); ax.axis("off"); plt.tight_layout(pad=0)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8"), wand_faces + dach_faces

@app.post("/api/vorprojekt")
async def erstelle_vorprojekt(request: Request):
    body = await request.json()
    adresse = body.get("adresse", "Projektstandort")
    lat, lon = float(body.get("lat", 47.095)), float(body.get("lon", 9.475))
    dachform = body.get("dachform", "satteldach")
    parz_raw = body.get("parzelle") or lade_kataster_parzelle(lat, lon, adresse)["polygon"]

    auftrag_id = "VP-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)
    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    parz_poly = Polygon([((pt[1] - lon) * m_lon, (pt[0] - lat) * m_lat) for pt in parz_raw]).buffer(0)
    parz_fl = max(parz_poly.area, 150.0)
    baufeld = parz_poly.buffer(-4.0, join_style=2)
    if baufeld.is_empty or baufeld.area < 45.0:
        baufeld = parz_poly.buffer(-2.2, join_style=2)

    cx, cy = baufeld.centroid.x, baufeld.centroid.y
    bx0, by0, bx1, by1 = baufeld.bounds
    bw, bh = max(bx1 - bx0, 8.5), max(by1 - by0, 7.5)

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    doc.layers.add("PARZELLE", color=2)
    msp.add_lwpolyline(list(parz_poly.exterior.coords), close=True, dxfattribs={"layer": "PARZELLE"})

    seiten = list()
    for idx, (titel, faktor, gesch, beschr) in enumerate([
        ("Variante 1: Einfamilienhaus Holzbau", 0.58, 2, "5.5-Zimmer-EFH mit offener Wohnküche & Süd-Terrasse"),
        ("Variante 2: Mehrfamilienhaus (Max. Ausnützung)", 0.86, 3, "3 Vollgeschosse innerhalb der Grenzabstände"),
        ("Variante 3: Architektur-Winkelbau mit Attika", 0.74, 3, "Gestaffelter Holz-Hybridbau mit Dachterrasse")
    ]):
        w, h = min(bw * math.sqrt(faktor), bw), min(bh * math.sqrt(faktor), bh)
        geb_poly = box(cx - w/2.0, cy - h/2.0, cx + w/2.0, cy + h/2.0)
        bgf = geb_poly.area * gesch
        kosten = round((bgf * 3650.0) / 5000.0) * 5000.0
        gr_b64 = zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, 0.0)
        v3d_b64, faces = zeichne_3d_architektur_haus(parz_poly, geb_poly, gesch, dachform)
        doc.layers.add(f"VARIANTE_{idx+1}", color=idx + 4)
        for fc in faces:
            msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": f"VARIANTE_{idx+1}"})
        seiten.append(
            f"<div style='page-break-after:always;padding:30px;font-family:Arial;'>"
            f"<h2>{titel}</h2><p>{adresse} | Parzelle: {round(parz_fl)} m² | {beschr}</p>"
            f"<img src='data:image/png;base64,{gr_b64}' style='width:48%;'>"
            f"<img src='data:image/png;base64,{v3d_b64}' style='width:48%;'>"
            f"<p><b>Grundfläche:</b> {geb_poly.area:.1f} m² | <b>BGF:</b> {bgf:.0f} m² | <b>Richtpreis:</b> CHF {int(kosten):,}.–</p></div>".replace(",", "'")
        )

    doc.saveas(os.path.join(work_dir, "Vorprojekt_3D.dxf"))
    WeasyHTML(string="".join(seiten)).write_pdf(os.path.join(work_dir, "KollerHolzbau_Vorprojekt.pdf"))
    return {"checkout_url": f"{DOMAIN_URL}/download-vp/{auftrag_id}"}

@app.get("/download-vp/{auftrag_id}", response_class=HTMLResponse)
def download_vp_seite(auftrag_id: str):
    p = f"/file/{auftrag_id}/KollerHolzbau_Vorprojekt.pdf"
    d = f"/file/{auftrag_id}/Vorprojekt_3D.dxf"
    return f"<h2>Vorprojekt bereit</h2><p><a href='{p}'>1. Vorprojekt-PDF herunterladen</a></p><p><a href='{d}'>2. 3D-DXF herunterladen</a></p><p><a href='/'>Zurück</a></p>"
