import os
import gc
import io
import re
import uuid
import math
import base64
import requests
from datetime import datetime
import numpy as np
import ezdxf
import stripe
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
    resp = requests.get(
        url_ch,
        params={"searchText": q, "type": "locations", "origins": "address", "limit": 6},
        timeout=8
    )
    return resp.json()
def hole_sonnendach_daten(lat, lon):
    url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
    params = {
        "geometryType": "esriGeometryPoint",
        "geometry": f"{lon},{lat}",
        "sr": "4326",
        "layers": "all:ch.bfe.solarenergie-eignung-daecher",
        "tolerance": "8",
        "mapExtent": f"{lon-0.001},{lat-0.001},{lon+0.001},{lat+0.001}",
        "imageDisplay": "500,500,96",
        "returnGeometry": "false"
    }
    try:
        resp = requests.get(url_id, params=params, timeout=8).json()
        results = resp.get("results", list())
        if results:
            attrs = results[0].get("attributes", dict())
            neigung = float(attrs.get("neigung", 25.0))
            ausrichtung = float(attrs.get("ausrichtung", 0.0))
            azimut_kompass = (ausrichtung + 180.0) % 360.0
            strahlung = float(attrs.get("gstrahlung", 1150.0))
            return neigung, azimut_kompass, strahlung, True
    except Exception:
        pass
    return 25.0, 180.0, 1150.0, False

def hole_swisstopo_luftbild_daten(lat, lon, radius_m=22.0):
    try:
        conv_url = "https://" + "geodesy.geo." + "admin.ch/reframe/wgs84tolv95"
        c_res = requests.get(conv_url, params={"easting": lon, "northing": lat, "format": "json"}, timeout=6).json()
        e, n = float(c_res["easting"]), float(c_res["northing"])
        rx = max(radius_m, 16.0)
        ry = rx * 0.80
        wms = "https://" + "wms.geo." + "admin.ch/?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap"
        img_url = f"{wms}&LAYERS=ch.swisstopo.swissimage&STYLES=default&CRS=EPSG:2056&BBOX={e-rx},{n-ry},{e+rx},{n+ry}&WIDTH=560&HEIGHT=448&FORMAT=image/jpeg"
        resp = requests.get(img_url, timeout=8)
        if resp.status_code == 200 and len(resp.content) > 2000:
            b64 = base64.b64encode(resp.content).decode("utf-8")
            return b64, resp.content, (e, n, rx, ry)
    except Exception:
        pass
    return "", None, None
def erkenne_dachhindernisse(poly, img_bytes, bbox_info, center_lat, center_lon, daten_lat, daten_lon):
    if not img_bytes or not bbox_info:
        return list()
    try:
        img = mpimg.imread(io.BytesIO(img_bytes), format="jpeg").astype(float)
        if img.ndim == 3:
            gray = 0.299 * img[:, :, 0] + 0.587 * img[:, :, 1] + 0.114 * img[:, :, 2]
        else:
            gray = img

        h_px, w_px = gray.shape
        _, _, rx, ry = bbox_info
        m_lat = 111132.0
        m_lon = 111320.0 * math.cos(math.radians(daten_lat))
        dx_center = (center_lon - daten_lon) * m_lon
        dy_center = (center_lat - daten_lat) * m_lat

        poly_innen = poly.buffer(-0.60)
        if poly_innen.is_empty:
            return list()

        dach_werte = list()
        kandidaten = list()
        for py in range(0, h_px, 2):
            ym = dy_center + ry - (py / float(h_px)) * (2.0 * ry)
            for px in range(0, w_px, 2):
                xm = dx_center - rx + (px / float(w_px)) * (2.0 * rx)
                if poly_innen.contains(Point(xm, ym)):
                    val = gray[py, px]
                    dach_werte.append(val)
                    kandidaten.append((xm, ym, val))

        if len(dach_werte) < 25:
            return list()

        med = float(np.median(dach_werte))
        std = max(float(np.std(dach_werte)), 14.0)

        sperr_boxen = list()
        for xm, ym, val in kandidaten:
            if abs(val - med) > 1.95 * std:
                sperr_boxen.append(box(xm - 0.55, ym - 0.55, xm + 0.55, ym + 0.55))

        if not sperr_boxen:
            return list()

        merged = unary_union(sperr_boxen)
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
    coords_wahr = [((x - cx) / cos_p + cx, y) for x, y in list(p_rot.exterior.coords)]
    poly_wahr = Polygon(coords_wahr).buffer(0)

    for h in hindernisse:
        h_rot = rotate(h, -winkel_fall, origin=(cx, cy))
        h_wahr = Polygon([((x - cx) / cos_p + cx, y) for x, y in list(h_rot.exterior.coords)]).buffer(0)
        poly_wahr = poly_wahr.difference(h_wahr)

    nutz_wahr = poly_wahr.buffer(-0.45, join_style=2)
    if nutz_wahr.is_empty or nutz_wahr.area < 3.8:
        return list()

    beste_module = list()
    for mod_x, mod_y in [(1.15, 1.77), (1.77, 1.15)]:
        minx, miny, maxx, maxy = nutz_wahr.bounds
        raster = dict()
        ix = 0
        x = minx + 0.03
        while x + mod_x <= maxx:
            iy = 0
            y = miny + 0.03
            while y + mod_y <= maxy:
                m_wahr = box(x, y, x + mod_x - 0.02, y + mod_y - 0.02)
                if nutz_wahr.contains(m_wahr):
                    raster[(ix, iy)] = m_wahr
                y += mod_y
                iy += 1
            x += mod_x
            ix += 1

        gefiltert = [
            m for (ix, iy), m in raster.items()
            if any((ix + dx, iy + dy) in raster for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)])
        ]
        if len(gefiltert) > len(beste_module):
            beste_module = gefiltert

    if len(beste_module) < 4:
        return list()

    module_grundriss = list()
    for m_wahr in beste_module:
        m_proj_coords = [((mx - cx) * cos_p + cx, my) for mx, my in list(m_wahr.exterior.coords)]
        m_grundriss = rotate(Polygon(m_proj_coords), winkel_fall, origin=(cx, cy))
        module_grundriss.append(m_grundriss)
    return module_grundriss
def verarbeite_auftrag(auftrag_id, daten: DachAuftrag):
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    m_lat = 111132.0
    m_lon = 111320.0 * math.cos(math.radians(daten.lat))
    polygone = list()
    flaechen_wgs84 = list()
    alle_lats = list()
    alle_lons = list()

    for fl in daten.flaechen:
        for pt in fl:
            alle_lats.append(float(pt[0]))
            alle_lons.append(float(pt[1]))
        pts_m = [((pt[1] - daten.lon) * m_lon, (pt[0] - daten.lat) * m_lat) for pt in fl]
        p = Polygon(pts_m).buffer(0)
        if not p.is_empty and p.area > 0.5:
            polygone.append(p)
            flaechen_wgs84.append((float(np.mean([pt[0] for pt in fl])), float(np.mean([pt[1] for pt in fl]))))

    if alle_lats and alle_lons:
        dach_lat = (min(alle_lats) + max(alle_lats)) / 2.0
        dach_lon = (min(alle_lons) + max(alle_lons)) / 2.0
        span_x = (max(alle_lons) - min(alle_lons)) * m_lon
        span_y = (max(alle_lats) - min(alle_lats)) * m_lat
        luftbild_radius = max(span_x, span_y) * 0.95 + 6.0
    else:
        dach_lat, dach_lon, luftbild_radius = daten.lat, daten.lon, 22.0

    luftbild_b64, luftbild_bytes, bbox_info = hole_swisstopo_luftbild_daten(dach_lat, dach_lon, luftbild_radius)

    alle_eckpunkte = [pt for p in polygone for pt in list(p.exterior.coords)[:-1]]
    for idx, p in enumerate(polygone):
        coords = list(p.exterior.coords)[:-1]
        neu = list()
        for i in range(len(coords)):
            p1, p2 = coords[i], coords[(i + 1) % len(coords)]
            neu.append(p1)
            seg_vec = np.array([p2[0] - p1[0], p2[1] - p1[1]])
            seg_len = np.linalg.norm(seg_vec)
            if seg_len > 0.1:
                for ep in alle_eckpunkte:
                    if math.hypot(ep[0]-p1[0], ep[1]-p1[1]) > 0.05 and math.hypot(ep[0]-p2[0], ep[1]-p2[1]) > 0.05:
                        t = np.dot(np.array([ep[0]-p1[0], ep[1]-p1[1]]), seg_vec) / (seg_len**2)
                        if 0.0 < t < 1.0:
                            proj = (p1[0] + t * seg_vec[0], p1[1] + t * seg_vec[1])
                            if math.hypot(ep[0]-proj[0], ep[1]-proj[1]) < 0.15:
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
        pitch, az, strahlung, gefunden = hole_sonnendach_daten(c_lat, c_lon)
        coords = list(poly.exterior.coords)[:-1]
        c_xy = np.array([poly.centroid.x, poly.centroid.y])

        best_trauf_len = -1.0
        p_trauf_start = np.array(coords[0])
        n_anstieg = np.array([0.0, 1.0])

        for i in range(len(coords)):
            a, b = coords[i], coords[(i + 1) % len(coords)]
            key = tuple(sorted([(round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))]))
            if kanten_zaehler.get(key, 0) == 1:
                l = math.hypot(b[0] - a[0], b[1] - a[1])
                if l > best_trauf_len:
                    best_trauf_len = l
                    p_trauf_start = np.array(a)
                    n_cand = np.array([-(b[1] - a[1]) / l, (b[0] - a[0]) / l])
                    if np.dot(c_xy - p_trauf_start, n_cand) < 0:
                        n_cand = -n_cand
                    n_anstieg = n_cand

        tan_p = math.tan(math.radians(min(max(pitch, 5.0), 75.0)))
        wahre_fl_vorab = poly.area / max(math.cos(math.radians(pitch)), 0.2)
        ebenen.append({
            "poly": poly, "pitch": pitch, "az": az, "strahlung": strahlung,
            "coords": coords, "p0": p_trauf_start, "n_anstieg": n_anstieg,
            "tan_p": tan_p, "wahre_fl": wahre_fl_vorab
        })

    beste_ebene = max(ebenen, key=lambda e: e["strahlung"] * e["wahre_fl"])
    erkannte_hindernisse = erkenne_dachhindernisse(beste_ebene["poly"], luftbild_bytes, bbox_info, dach_lat, dach_lon, daten.lat, daten.lon)
    alle_solarmodule = platziere_sauberes_modulfeld(beste_ebene["poly"], beste_ebene["pitch"], beste_ebene["n_anstieg"], erkannte_hindernisse)
    kwp_gesamt = len(alle_solarmodule) * 0.440
    spez_ertrag = min(max(beste_ebene["strahlung"] * 0.82, 820.0), 1180.0)
    gesamt_ertrag_kwh = kwp_gesamt * spez_ertrag

    punkt_z_werte = dict()
    for eb in ebenen:
        for vx, vy in eb["coords"]:
            dist_traufe = max(0.0, float(np.dot(np.array([vx, vy]) - eb["p0"], eb["n_anstieg"])))
            z_ebene = dist_traufe * eb["tan_p"]
            punkt_z_werte.setdefault((round(vx, 1), round(vy, 1)), list()).append(z_ebene)

    verschweisst = {k: (0.0 if min(z_list) < 0.15 else float(np.mean(z_list))) for k, z_list in punkt_z_werte.items()}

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

        dachflaechen.append({
            "poly": poly, "pts_3d": pts_3d_arr, "tris_3d": tris,
            "flaeche": eb["wahre_fl"], "neigung": pitch,
            "zentrum": (poly.representative_point().x, poly.representative_point().y)
        })

    dachflaechen.sort(key=lambda x: x["flaeche"], reverse=True)
    for i, df in enumerate(dachflaechen):
        df["buchstabe"] = chr(65 + i) if i < 26 else f"F{i+1}"
    dxf_pfad = os.path.join(work_dir, "Dachmodell_3D.dxf")
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    doc.layers.add("DACH_3D", color=5)
    for df in dachflaechen:
        for tri in df["tris_3d"]:
            msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in tri], dxfattribs={"layer": "DACH_3D"})
    doc.saveas(dxf_pfad)

    kanten_summen = {"Traufe": 0.0, "First": 0.0, "Ortgang": 0.0, "Grat": 0.0, "Kehle": 0.0, "Firstwandanschlussblech": 0.0}
    kanten_linien = list()
    k_dict = dict()
    for df in dachflaechen:
        pts = df["pts_3d"]
        zm = float(np.mean(pts[:, 2]))
        for i in range(len(pts)):
            p1, p2 = pts[i], pts[(i + 1) % len(pts)]
            l = float(np.linalg.norm(p2 - p1))
            if l >= 0.15:
                k_dict.setdefault(tuple(sorted([(round(p1[0], 1), round(p1[1], 1)), (round(p2[0], 1), round(p2[1], 1))])), list()).append((p1, p2, l, zm))
    for k, eint in k_dict.items():
        p1, p2, l, zm = eint[0]
        typ = ("Traufe" if abs(p2[2]-p1[2]) < 0.25 else "Ortgang") if len(eint) == 1 else ("First" if abs(p2[2]-p1[2]) < 0.25 else ("Grat" if (p1[2]+p2[2])/2.0 >= zm else "Kehle"))
        kanten_summen[typ] += l
        kanten_linien.append((p1[:2], p2[:2], typ, l))

    for name, b, f in [("img_clean.png", None, False), ("img_neigung.png", "neigung", False), ("img_flaeche.png", "flaeche", False), ("img_kanten.png", None, True), ("img_buchstaben.png", "buchstabe", False)]:
        fig, ax = plt.subplots(figsize=(5.5, 5.5), dpi=160)
        f_map = {"First": "#DC2626", "Grat": "#D97706", "Kehle": "#7C3AED", "Ortgang": "#059669", "Traufe": "#2563EB"}
        for df in dachflaechen:
            x, y = df["poly"].exterior.xy
            ax.fill(x, y, color="#F8FAFC", edgecolor="none")
            cx, cy = df["zentrum"]
            if b == "neigung":
                ax.text(cx, cy, f"{df['neigung']:.0f}°", fontsize=10, fontweight="bold", ha="center", va="center", color="#1E3A5F",
                        bbox=dict(boxstyle="round,pad=0.22", fc="white", ec="#94A3B8", lw=0.9))
            elif b == "flaeche":
                ax.text(cx, cy, f"{df['flaeche']:.2f} m²".replace(".", ","), fontsize=9, fontweight="bold", ha="center", va="center", color="#1E3A5F",
                        bbox=dict(boxstyle="round,pad=0.22", fc="white", ec="#94A3B8", lw=0.9))
            elif b == "buchstabe":
                ax.text(cx, cy, df["buchstabe"], fontsize=11, fontweight="bold", ha="center", va="center", color="white",
                        bbox=dict(boxstyle="circle,pad=0.25", fc="#1E3A5F", ec="white", lw=1.2))
        for p1, p2, typ, l in kanten_linien:
            ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=f_map.get(typ, "#1E293B") if f else "#1E293B", linewidth=2.4 if f else 1.3)
            if f and l > 1.2:
                ax.text((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2, f"{l:.2f} m".replace(".", ","),
                        fontsize=7, fontweight="bold", ha="center", va="center", color="#0F172A",
                        bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="#94A3B8", lw=0.6))
        ax.annotate("N\n▲", xy=(0.06, 0.93), xycoords="axes fraction", ha="center", va="center",
                    fontsize=8.5, fontweight="bold", color="#1E3A5F", bbox=dict(boxstyle="circle,pad=0.3", fc="white", ec="#1E3A5F", lw=1.1))
        ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.15)
        fig.savefig(os.path.join(work_dir, name), transparent=True)
        plt.close(fig); gc.collect()

    fig, ax = plt.subplots(figsize=(5.5, 4.6), dpi=160)
    for df in dachflaechen:
        x, y = df["poly"].exterior.xy
        ist_beste = df["poly"].equals(beste_ebene["poly"])
        ax.fill(x, y, color="#EFF6FF" if ist_beste else "#F1F5F9", edgecolor="#1E3A5F" if ist_beste else "#64748B", linewidth=1.6 if ist_beste else 1.2)
    for h in erkannte_hindernisse:
        hx, hy = h.exterior.xy
        ax.fill(hx, hy, facecolor="#FEE2E2", edgecolor="#DC2626", linestyle="--", linewidth=1.0)
    for mp in alle_solarmodule:
        ax.add_patch(MplPolygon(list(mp.exterior.coords), closed=True, facecolor="#1E3A5F", edgecolor="#93C5FD", linewidth=0.75))
    ax.annotate("N\n▲", xy=(0.06, 0.92), xycoords="axes fraction", ha="center", va="center",
                fontsize=8.5, fontweight="bold", color="#1E3A5F", bbox=dict(boxstyle="circle,pad=0.3", fc="white", ec="#1E3A5F", lw=1.1))
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
    fig.savefig(os.path.join(work_dir, "img_solar.png"), transparent=True)
    plt.close(fig); gc.collect()

    dach_faces = [df["pts_3d"] for df in dachflaechen]
    ap = np.vstack(dach_faces)
    x_min, x_max = float(ap[:, 0].min()), float(ap[:, 0].max())
    y_min, y_max = float(ap[:, 1].min()), float(ap[:, 1].max())
    z_min, z_max = float(ap[:, 2].min()), float(ap[:, 2].max())
    span = [max(x_max - x_min, 1.0), max(y_max - y_min, 1.0), max(z_max - z_min, 1.2)]
    ls = LightSource(azdeg=315, altdeg=45)
    boden = [np.array([[x_min-1.2, y_min-1.2, -0.05], [x_max+1.2, y_min-1.2, -0.05], [x_max+1.2, y_max+1.2, -0.05], [x_min-1.2, y_max+1.2, -0.05]])]

    for datei, azim in [("img_3d_sw.png", 225), ("img_3d_so.png", 315), ("img_3d_nw.png", 135), ("img_3d_no.png", 45)]:
        fig = plt.figure(figsize=(4.0, 3.2), dpi=160)
        ax = fig.add_subplot(111, projection="3d")
        ax.set_xlim(x_min-1.0, x_max+1.0); ax.set_ylim(y_min-1.0, y_max+1.0); ax.set_zlim(-0.1, z_max+0.4)
        ax.add_collection3d(Poly3DCollection(boden, facecolor="#F1F5F9", edgecolor="#CBD5E1", linewidth=0.5, alpha=0.7), autolim=False)
        poly_col = Poly3DCollection(dach_faces, facecolors=["#94A3B8"] * len(dach_faces), edgecolors="#1E3A5F", linewidths=1.0, shade=True, lightsource=ls)
        ax.add_collection3d(poly_col, autolim=False)
        ax.set_box_aspect(span)
        ax.view_init(elev=26, azim=azim); ax.axis("off"); plt.tight_layout(pad=0)
        fig.savefig(os.path.join(work_dir, datei), transparent=True)
        plt.close(fig); gc.collect()
    def fmt(val, dec=2):
        return f"{val:.{dec}f}".replace(".", ",")

    netto = sum(d["flaeche"] for d in dachflaechen)
    hauptneigung = np.average([d["neigung"] for d in dachflaechen], weights=[d["flaeche"] for d in dachflaechen])
    if os.path.exists(LOGO_DATEI):
        logo_html = f'<img src="data:image/png;base64,{base64.b64encode(open(LOGO_DATEI, "rb").read()).decode("utf-8")}" style="height:42px;">'
    else:
        logo_html = f'<div style="font-weight:900;font-size:15pt;color:#1E3A5F;">{FIRMENNAME}</div>'

    luftbild_box = f'<img src="data:image/jpeg;base64,{luftbild_b64}" style="width:100%; max-height:195px; object-fit:cover; border-radius:4px; border:1px solid #CBD5E1;">' if luftbild_b64 else '<div style="padding:40px; color:#64748B;">Orthofoto-Vorschau</div>'

    if os.path.exists("vorlage.html"):
        with open("vorlage.html", "r", encoding="utf-8") as f:
            html = f.read()
    else:
        html = "<" + "html><body>{{SOLAR_SEITE}}</body></" + "html>"

    neig_zeilen = "".join([f"<tr><td><b>{fmt(d['neigung'], 1)}°</b></td><td><b>{fmt(d['flaeche'])}</b></td><td><b>{round((d['flaeche']/netto)*100)}%</b></td></tr>" for d in dachflaechen])
    stufen = [0, 6, 9, 11, 13, 16, 21]

    anz_mod = len(alle_solarmodule)
    modul_flaeche = anz_mod * 1.98
    brutto_kosten = round((kwp_gesamt * 2150.0) / 100.0) * 100.0 if anz_mod > 0 else 0.0
    foerderung_eiv = round((kwp_gesamt * 380.0) / 50.0) * 50.0 if anz_mod > 0 else 0.0
    netto_kosten = max(0.0, brutto_kosten - foerderung_eiv)
    ersparnis_jahr = round(gesamt_ertrag_kwh * 0.24)
    amortisation = (netto_kosten / ersparnis_jahr) if ersparnis_jahr > 0 else 0.0
    co2_ersparnis = round(gesamt_ertrag_kwh * 0.12)
    hindernis_text = f" ({len(erkannte_hindernisse)} erkannte Dachaufbaute/Kamin ausgespart)" if erkannte_hindernisse else ""

    solar_seite = (
        f'<div class="page"><div class="accent-bar"></div><div>'
        f'<div class="header"><div><div class="doc-kicker">Solartechnik &amp; Energiekonzept</div>'
        f'<div class="page-title">Photovoltaik-Analyse &amp; Wirtschaftlichkeit</div>'
        f'<div style="font-size:9pt; color:#475569; margin-top:2px;"><strong>Objekt:</strong> {daten.adresse}</div></div>'
        f'<div class="plan-meta"><strong>Modultyp:</strong> 440 Wp Monokristallin<br><strong>Datum:</strong> {datetime.now().strftime("%d.%m.%Y")}</div></div>'
        f'<div class="cad-frame" style="padding:12px;">'
        f'<div style="font-size:9pt; font-weight:700; color:#1E3A5F; margin-bottom:6px;">Belegung der ertragreichsten Dachfläche ({anz_mod} Module &bull; {fmt(kwp_gesamt)} kWp){hindernis_text}</div>'
        f'<img src="img_solar.png" style="max-height:285px; max-width:95%;">'
        f'<div class="cad-stamp">PV-BELEGUNGSPLAN &bull; RANDABSTAND 0.45 M</div></div>'
        f'<div class="grid-2" style="margin-top:12px;">'
        f'<div class="card"><div class="card-title"><span>Technische Kennzahlen</span><span>sonnendach.ch</span></div>'
        f'<table class="data-table">'
        f'<tr><td>Anzahl Solarmodule (440 Wp):</td><td class="val">{anz_mod} Stk.</td></tr>'
        f'<tr><td>Belegte Modulfläche:</td><td class="val">{fmt(modul_flaeche)} m²</td></tr>'
        f'<tr><td>Installierte Anlagenleistung:</td><td class="val" style="color:#1E3A5F;">{fmt(kwp_gesamt)} kWp</td></tr>'
        f'<tr><td>Geschätzter Jahresertrag:</td><td class="val" style="color:#059669;">{int(round(gesamt_ertrag_kwh)):,} kWh / Jahr</td></tr>'
        f'<tr><td>Jährliche CO₂-Einsparung:</td><td class="val">ca. {co2_ersparnis:,} kg CO₂</td></tr></table></div>'
        f'<div class="card"><div class="card-title"><span>Richtpreis &amp; Förderung</span><span>Schweiz (CHF)</span></div>'
        f'<table class="data-table">'
        f'<tr><td>Richtpreis Anlage inkl. Montage:</td><td class="val">CHF {int(brutto_kosten):,}.–</td></tr>'
        f'<tr><td>Abzgl. Pronovo-Einmalvergütung:</td><td class="val" style="color:#059669;">- CHF {int(foerderung_eiv):,}.–</td></tr>'
        f'<tr><td><b>Netto-Investition (Richtwert):</b></td><td class="val"><b>CHF {int(netto_kosten):,}.–</b></td></tr>'
        f'<tr><td>Stromersparnis &amp; Vergütung:</td><td class="val">ca. CHF {int(ersparnis_jahr):,}.– / Jahr</td></tr>'
        f'<tr><td>Geschätzte Amortisation:</td><td class="val">Ø {fmt(amortisation, 1)} Jahre</td></tr></table></div></div></div>'
        f'<div class="footer"><span>KOLLER HOLZBAU GMBH &bull; {daten.adresse} &bull; Unverbindliche Richtwerte (BFE)</span><span>Plannr. 06 / 06</span></div></div>'
    ).replace(",", "'")

    ersetzungen = {
        "{{LOGO}}": logo_html, "{{ADRESSE}}": daten.adresse,
        "{{DATUM}}": datetime.now().strftime("%d.%m.%Y"), "{{ANZAHL}}": str(len(dachflaechen)),
        "{{NEIGUNG}}": fmt(hauptneigung, 1), "{{NETTO}}": fmt(netto), "{{BRUTTO11}}": fmt(netto * 1.11),
        "{{GRAT}}": fmt(kanten_summen["Grat"]), "{{TRAUFE}}": fmt(kanten_summen["Traufe"]),
        "{{ORTGANG}}": fmt(kanten_summen["Ortgang"]), "{{FIRST}}": fmt(kanten_summen["First"]),
        "{{KEHLE}}": fmt(kanten_summen["Kehle"]), "{{FIRSTBLECH}}": "0,00",
        "{{FENSTER_ANZ}}": "0", "{{FENSTER_M}}": "0,00", "{{KAMIN_ANZ}}": str(len(erkannte_hindernisse)),
        "{{KAMIN_RUECK}}": "0,00", "{{KAMIN_STUFE}}": "0,00", "{{KAMIN_FRONT}}": "0,00",
        "{{GEGENBLECH}}": "0,00", "{{NEIG_ZEILEN}}": neig_zeilen,
        "{{V_TH}}": "".join([f"<th>{v}%</th>" for v in stufen]),
        "{{V_TD}}": "".join([f"<td>{fmt(netto*(1+v/100))}</td>" for v in stufen]),
        "{{LUFTBILD_BOX}}": luftbild_box, "{{SOLAR_SEITE}}": solar_seite
    }
    for k, v in ersetzungen.items():
        html = html.replace(k, v)

    html = re.sub(
        r'<div class="page-title">([^<]+)</div>',
        rf'<div class="page-title">\1</div><div style="font-size:9pt; color:#475569; margin-top:2px;"><strong>Objekt:</strong> {daten.adresse}</div>',
        html
    )

    for img_name in ["img_clean.png", "img_neigung.png", "img_flaeche.png", "img_kanten.png", "img_buchstaben.png", "img_3d_sw.png", "img_3d_so.png", "img_3d_nw.png", "img_3d_no.png", "img_solar.png"]:
        p_img = os.path.join(work_dir, img_name)
        if os.path.exists(p_img):
            b64 = base64.b64encode(open(p_img, "rb").read()).decode("utf-8")
            html = html.replace(f'src="{img_name}"', f'src="data:image/png;base64,{b64}"')

    pdf_pfad = os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf")
    gc.collect()
    WeasyHTML(string=html).write_pdf(pdf_pfad)
    gc.collect()

@app.post("/api/create-checkout")
def create_checkout(daten: DachAuftrag):
    auftrag_id = str(uuid.uuid4())[:8]
    verarbeite_auftrag(auftrag_id, daten)
    return {"checkout_url": f"{DOMAIN_URL}/download/{auftrag_id}"}

@app.get("/download/{auftrag_id}", response_class=HTMLResponse)
def download_seite(auftrag_id: str):
    return (
        '<' + 'html><body style="font-family:Arial;text-align:center;padding:50px;background:#0F172A;color:#fff;">'
        '<div style="background:#fff;color:#1E293B;max-width:520px;margin:auto;padding:34px;border-radius:8px;border-top:5px solid #1E3A5F;">'
        '<h2>Ihr Architektur-Dachbericht ist bereit</h2>'
        f'<p><a href="/file/{auftrag_id}/KollerHolzbau_Dachbericht.pdf" style="display:inline-block;background:#1E3A5F;color:#fff;padding:13px 26px;text-decoration:none;border-radius:6px;font-weight:bold;">1. Architektur-Dachbericht (PDF) herunterladen</a></p>'
        f'<p><a href="/file/{auftrag_id}/Dachmodell_3D.dxf" style="display:inline-block;background:#475569;color:#fff;padding:13px 26px;text-decoration:none;border-radius:6px;font-weight:bold;">2. 3D-CAD-Modell (DXF) herunterladen</a></p>'
        '<p><a href="/" style="color:#475569;font-size:13px;">Zurück</a></p></div></body></' + 'html>'
    )

@app.get("/file/{auftrag_id}/{dateiname}")
def hole_datei(auftrag_id: str, dateiname: str):
    pfad = os.path.join("auftraege", auftrag_id, dateiname)
    if not os.path.exists(pfad):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return FileResponse(pfad, filename=dateiname)
@app.get("/api/parzelle")
def lade_kataster_parzelle(lat: float, lon: float, adresse: str = ""):
    ist_fl = (47.04 <= lat <= 47.28) and (9.47 <= lon <= 9.64)
    land = "FL" if ist_fl else "CH"
    kanton = "FL" if ist_fl else "SG"
    gemeinde = adresse.split(",")[-1].strip() if "," in adresse else ("Vaduz" if ist_fl else "Wartau")
    ring = list()
    flaeche = 680.0
    nr = "Nr. 1420"
    egrid = "CH-74928104921"

    try:
        url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
        params = {
            "geometryType": "esriGeometryPoint",
            "geometry": f"{lon},{lat}",
            "sr": "4326",
            "layers": "all:ch.kantone.cadastralwebmap-farbe",
            "tolerance": "15",
            "mapExtent": f"{lon-0.002},{lat-0.002},{lon+0.002},{lat+0.002}",
            "imageDisplay": "500,500,96",
            "returnGeometry": "true",
            "geometryFormat": "geojson"
        }
        resp = requests.get(url_id, params=params, timeout=8).json()
        for res in resp.get("results", list()):
            geom = res.get("geometry", dict())
            coords = geom.get("coordinates", list())
            if geom.get("type") == "Polygon" and coords:
                ring = [[pt[1], pt[0]] for pt in coords[0]]
                m_lat = 111132.0
                m_lon = 111320.0 * math.cos(math.radians(lat))
                flaeche = Polygon([((p[1]-lon)*m_lon, (p[0]-lat)*m_lat) for p in ring]).area
                attrs = res.get("attributes", dict())
                nr = str(attrs.get("number", nr))
                egrid = str(attrs.get("egris_egrid", egrid))
                break
    except Exception:
        pass

    if len(ring) < 3:
        d_lat = 12.0 / 111132.0
        d_lon = 14.0 / (111320.0 * math.cos(math.radians(lat)))
        ring = [
            [lat - d_lat, lon - d_lon], [lat - d_lat, lon + d_lon],
            [lat + d_lat, lon + d_lon], [lat + d_lat, lon - d_lon]
        ]
        flaeche = 672.0

    return {
        "polygon": ring,
        "flaeche": round(flaeche, 1),
        "nummer": nr,
        "egrid": egrid,
        "land": land,
        "kanton": kanton,
        "gemeinde": gemeinde,
        "bauzone": "Wohnzone W2",
        "grenzabstand_klein": 4.0,
        "grenzabstand_gross": 8.0,
        "ausnuetzung": 0.50
    }

@app.post("/api/vorprojekt")
async def erstelle_vorprojekt(request: Request):
    try:
        body = await request.json()
        adresse = body.get("adresse", "Projektstandort")
        lat = float(body.get("lat", 47.08))
        lon = float(body.get("lon", 9.48))
        parz_raw = body.get("parzelle") or body.get("polygon") or list()
        if len(parz_raw) < 3:
            p_info = lade_kataster_parzelle(lat, lon, adresse)
            parz_raw = p_info["polygon"]

        auftrag_id = "VP-" + str(uuid.uuid4())[:6]
        work_dir = os.path.join("auftraege", auftrag_id)
        os.makedirs(work_dir, exist_ok=True)

        m_lat = 111132.0
        m_lon = 111320.0 * math.cos(math.radians(lat))
        parz_poly = Polygon([((pt[1] - lon) * m_lon, (pt[0] - lat) * m_lat) for pt in parz_raw]).buffer(0)
        parz_fl = max(parz_poly.area, 150.0)
        baufeld = parz_poly.buffer(-4.0, join_style=2)
        if baufeld.is_empty or baufeld.area < 45.0:
            baufeld = parz_poly.buffer(-2.2, join_style=2)

        cx, cy = baufeld.centroid.x, baufeld.centroid.y
        bx0, by0, bx1, by1 = baufeld.bounds
        bw = max(bx1 - bx0, 8.0)
        bh = max(by1 - by0, 7.0)

        doc = ezdxf.new("R2010")
        doc.header["$INSUNITS"] = 6
        msp = doc.modelspace()
        doc.layers.add("PARZELLE", color=2)
        doc.layers.add("GRENZABSTAND_4M", color=3)
        msp.add_lwpolyline(list(parz_poly.exterior.coords), close=True, dxfattribs={"layer": "PARZELLE"})
        if not baufeld.is_empty and baufeld.geom_type == "Polygon":
            msp.add_lwpolyline(list(baufeld.exterior.coords), close=True, dxfattribs={"layer": "GRENZABSTAND_4M"})

        varianten_html = ""
        ls = LightSource(azdeg=315, altdeg=45)
        varianten_liste = [
            ("Variante 1: Einfamilienhaus / Kompakt-Holzbau", 0.62, 2, "Ökonomischer Elementbau mit Satteldach & Südterrasse"),
            ("Variante 2: Maximale Parzellen-Ausnützung (MFH)", 0.88, 3, "Mehrfamilien- / Generationenhaus unter voller Wahrung der Grenzabstände"),
            ("Variante 3: Architektur-Staffelung mit Attika", 0.76, 3, "Moderner Holz-Hybridbau mit zurückversetztem Attikageschoss")
        ]

        for idx, (titel, faktor, gesch, beschr) in enumerate(varianten_liste):
            w = min(bw * math.sqrt(faktor), bw)
            h = min(bh * math.sqrt(faktor), bh)
            gp = box(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
            bgf = gp.area * gesch
            kosten = round((bgf * 3650.0) / 5000.0) * 5000.0
            th = gesch * 2.85
            fh = th + h * 0.25
            x0, y0, x1, y1 = gp.bounds
            ym = (y0 + y1) / 2.0
            faces = [
                np.array([[x0, y0, 0], [x1, y0, 0], [x1, y0, th], [x0, y0, th]]),
                np.array([[x1, y0, 0], [x1, y1, 0], [x1, y1, th], [x1, y0, th]]),
                np.array([[x1, y1, 0], [x0, y1, 0], [x0, y1, th], [x1, y1, th]]),
                np.array([[x0, y1, 0], [x0, y0, 0], [x0, y0, th], [x0, y1, th]]),
                np.array([[x0, y0, th], [x1, y0, th], [x1, ym, fh], [x0, ym, fh]]),
                np.array([[x1, y1, th], [x0, y1, th], [x0, ym, fh], [x1, ym, fh]])
            ]
            doc.layers.add(f"VARIANTE_{idx+1}", color=idx + 4)
            for fc in faces:
                msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": f"VARIANTE_{idx+1}"})

            fig = plt.figure(figsize=(4.4, 3.2), dpi=150)
            ax = fig.add_subplot(111, projection="3d")
            px, py = parz_poly.exterior.xy
            ax.add_collection3d(Poly3DCollection([np.array([[x, y, 0.0] for x, y in zip(px, py)])], facecolor="#FEF3C7", edgecolor="#D97706", alpha=0.5), autolim=False)
            ax.add_collection3d(Poly3DCollection(faces, facecolors=["#CBD5E1"] * len(faces), edgecolors="#1E3A5F", linewidths=0.9, shade=True, lightsource=ls), autolim=False)
            px0, py0, px1, py1 = parz_poly.bounds
            ax.set_xlim(px0, px1)
            ax.set_ylim(py0, py1)
            ax.set_zlim(0, fh + 1.5)
            ax.set_box_aspect([max(px1 - px0, 1), max(py1 - py0, 1), fh + 1.5])
            ax.view_init(elev=28, azim=225)
            ax.axis("off")
            plt.tight_layout(pad=0)
            buf = io.BytesIO()
            fig.savefig(buf, format="png", transparent=True)
            plt.close(fig)
            gc.collect()
            vb64 = base64.b64encode(buf.getvalue()).decode("utf-8")

            varianten_html += (
                '<div style="border:1px solid #CBD5E1;border-radius:6px;padding:10px;margin-bottom:10px;display:flex;gap:14px;align-items:center;background:#F8FAFC;">'
                f'<img src="data:image/png;base64,{vb64}" style="width:185px;height:135px;object-fit:contain;background:#fff;border:1px solid #E2E8F0;border-radius:4px;">'
                f'<div><div style="font-weight:800;color:#1E3A5F;font-size:11pt;">{titel}</div>'
                f'<div style="font-size:8.5pt;color:#475569;margin:3px 0 6px 0;">{beschr}</div>'
                f'<div style="font-size:8.8pt;"><b>Grundfläche:</b> {gp.area:.1f} m² &bull; <b>Geschosse:</b> {gesch} &bull; <b>BGF:</b> {bgf:.0f} m² (AZ {bgf/parz_fl:.2f})<br>'
                f'<b>Richtpreis Holzbau:</b> <span style="color:#1E3A5F;font-weight:800;">ca. CHF {int(kosten):,}.–</span></div></div></div>'
            ).replace(",", "'")

        doc.saveas(os.path.join(work_dir, "Vorprojekt_3D.dxf"))
        luft_b64, _, _ = hole_swisstopo_luftbild_daten(lat, lon, 26.0)
        luft_tag = f'<img src="data:image/jpeg;base64,{luft_b64}" style="width:100%;max-height:175px;object-fit:cover;border-radius:4px;">' if luft_b64 else ""

        vp_html = (
            '<' + 'html><head><meta charset="UTF-8"><style>'
            '@page{size:A4;margin:0}body{font-family:Arial,sans-serif;margin:0;color:#1E293B;font-size:9.5pt}'
            '.page{width:210mm;height:297mm;padding:14mm 15mm 14mm 18mm;position:relative;box-sizing:border-box}'
            '.bar{position:absolute;top:0;left:0;width:6mm;height:100%;background:#1E3A5F}</style></head><body>'
            '<div class="page"><div class="bar"></div>'
            '<div style="border-bottom:2px solid #1E3A5F;padding-bottom:8px;margin-bottom:12px;">'
            '<b>KOLLER HOLZBAU GMBH &bull; VORPROJEKT &amp; PARZELLENSTUDIE</b>'
            '<div style="font-size:15pt;font-weight:800;color:#1E3A5F;">Machbarkeitsstudie &amp; 3D-Varianten</div>'
            f'<div>Objekt: {adresse} &bull; Parzellenfläche: ca. {round(parz_fl)} m² &bull; Datum: {datetime.now().strftime("%d.%m.%Y")}</div></div>'
            f'<div style="margin-bottom:12px;">{luft_tag}</div>{varianten_html}</div></body></' + 'html>'
        )
        WeasyHTML(string=vp_html).write_pdf(os.path.join(work_dir, "KollerHolzbau_Vorprojekt.pdf"))
        return {"checkout_url": f"{DOMAIN_URL}/download-vp/{auftrag_id}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/download-vp/{auftrag_id}", response_class=HTMLResponse)
def download_vp_seite(auftrag_id: str):
    return (
        '<' + 'html><body style="font-family:Arial;text-align:center;padding:50px;background:#0F172A;color:#fff;">'
        '<div style="background:#fff;color:#1E293B;max-width:520px;margin:auto;padding:34px;border-radius:8px;border-top:5px solid #1E3A5F;">'
        '<h2>Vorprojekt-Studie bereit</h2>'
f'1. Vorprojekt-Machbarkeitsstudie (PDF) herunterladen'
f'2. 3D-CAD-Modell inkl. Parzelle & Varianten (DXF) herunterladen'
'Zurück</' + 'html>'
)
