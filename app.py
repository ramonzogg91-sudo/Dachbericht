import os
import re
import uuid
import math
import base64
import shutil
import subprocess
import requests
from datetime import datetime
import numpy as np
import ezdxf
import stripe
from shapely.geometry import Polygon, Point, box
from shapely.affinity import rotate
from shapely.ops import triangulate
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPolygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

GOOGLE_API_KEY = "AIzaSyAOOv3xoaveaaFWkXjA8x5kD5Qes9LaHhc"
STRIPE_SECRET_KEY = "sk_test_DEIN_STRIPE_KEY"
DOMAIN_URL = ""
FIRMENNAME = "KOLLERHOLZBAU"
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

def platziere_solarmodule_wahre_ebene(poly, pitch, az, gefunden, fall_richtung):
    if gefunden and pitch > 22.0 and (az > 295.0 or az < 65.0):
        return list()

    cos_p = max(math.cos(math.radians(min(pitch, 75.0))), 0.25)
    winkel_fall = math.degrees(math.atan2(fall_richtung[1], fall_richtung[0]))
    cx, cy = poly.centroid.x, poly.centroid.y

    p_rot = rotate(poly, -winkel_fall, origin=(cx, cy))
    coords_wahr = [((x - cx) / cos_p + cx, y) for x, y in list(p_rot.exterior.coords)]
    poly_wahr = Polygon(coords_wahr).buffer(0)

    nutz_wahr = poly_wahr.buffer(-0.40, join_style=2)
    if nutz_wahr.is_empty or nutz_wahr.area < 2.1:
        return list()

    mod_b = 1.77
    mod_h = 1.15
    minx, miny, maxx, maxy = nutz_wahr.bounds

    module_grundriss = list()
    x = minx + 0.02
    while x + mod_h <= maxx:
        y = miny + 0.02
        while y + mod_b <= maxy:
            m_wahr = box(x, y, x + mod_h - 0.02, y + mod_b - 0.02)
            if nutz_wahr.contains(m_wahr):
                m_proj_coords = [((mx - cx) * cos_p + cx, my) for mx, my in list(m_wahr.exterior.coords)]
                m_grundriss = rotate(Polygon(m_proj_coords), winkel_fall, origin=(cx, cy))
                module_grundriss.append(m_grundriss)
            y += mod_b
        x += mod_h
    return module_grundriss
def verarbeite_auftrag(auftrag_id, daten: DachAuftrag):
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    m_lat = 111132.0
    m_lon = 111320.0 * math.cos(math.radians(daten.lat))
    polygone = list()
    flaechen_wgs84 = list()

    for fl in daten.flaechen:
        pts_m = [((pt[1] - daten.lon) * m_lon, (pt[0] - daten.lat) * m_lat) for pt in fl]
        p = Polygon(pts_m).buffer(0)
        if not p.is_empty and p.area > 0.5:
            polygone.append(p)
            flaechen_wgs84.append((float(np.mean([pt[0] for pt in fl])), float(np.mean([pt[1] for pt in fl]))))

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
    alle_solarmodule = list()
    gesamt_ertrag_kwh = 0.0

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
        ebenen.append({
            "poly": poly, "pitch": pitch, "coords": coords,
            "p0": p_trauf_start, "n_anstieg": n_anstieg, "tan_p": tan_p
        })

        mods = platziere_solarmodule_wahre_ebene(poly, pitch, az, gefunden, n_anstieg)
        alle_solarmodule.extend(mods)
        kwp_flaeche = len(mods) * 0.440
        spez_ertrag = min(max(strahlung * 0.82, 820.0), 1180.0)
        gesamt_ertrag_kwh += kwp_flaeche * spez_ertrag

    punkt_z_werte = dict()
    for eb in ebenen:
        for vx, vy in eb["coords"]:
            dist_traufe = max(0.0, float(np.dot(np.array([vx, vy]) - eb["p0"], eb["n_anstieg"])))
            z_ebene = dist_traufe * eb["tan_p"]
            punkt_z_werte.setdefault((round(vx, 1), round(vy, 1)), list()).append(z_ebene)

    verschweisst = dict()
    for k, z_list in punkt_z_werte.items():
        if min(z_list) < 0.15:
            verschweisst[k] = 0.0
        else:
            verschweisst[k] = float(np.mean(z_list))

    dachflaechen = list()
    for eb in ebenen:
        poly, pitch, coords = eb["poly"], eb["pitch"], eb["coords"]
        pts_3d_arr = np.array([[vx, vy, verschweisst[(round(vx, 1), round(vy, 1))]] for vx, vy in coords], dtype=float)
        wahre_fl = poly.area / max(math.cos(math.radians(pitch)), 0.2)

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
            "flaeche": wahre_fl, "neigung": pitch,
            "zentrum": (poly.representative_point().x, poly.representative_point().y),
            "zentrum_3d": pts_3d_arr.mean(axis=0)
        })

    dachflaechen.sort(key=lambda x: x["flaeche"], reverse=True)
    for i, df in enumerate(dachflaechen):
        df["buchstabe"] = chr(65 + i) if i < 26 else f"F{i+1}"
    dxf_pfad = os.path.join(work_dir, "Dachmodell_3D.dxf")
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    doc.layers.add("DACH_3D", color=1)
    for df in dachflaechen:
        for tri in df["tris_3d"]:
            msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in tri], dxfattribs={"layer": "DACH_3D"})
    doc.saveas(dxf_pfad)

    # Echte geometrische Erkennung von Traufe, Ortgang, First, Grat und Kehle (Walmdach = nur Grate!)
    kanten_summen = {"Traufe": 0.0, "First": 0.0, "Ortgang": 0.0, "Grat": 0.0, "Kehle": 0.0, "Firstwandanschlussblech": 0.0}
    kanten_linien = list()
    k_dict = dict()

    for df in dachflaechen:
        pts = df["pts_3d"]
        c3d = df["zentrum_3d"]
        for i in range(len(pts)):
            p1, p2 = pts[i], pts[(i + 1) % len(pts)]
            l = float(np.linalg.norm(p2 - p1))
            if l >= 0.15:
                key = tuple(sorted([(round(p1[0], 1), round(p1[1], 1)), (round(p2[0], 1), round(p2[1], 1))]))
                k_dict.setdefault(key, list()).append((p1, p2, l, c3d))

    for k, eint in k_dict.items():
        p1, p2, l, c3d_1 = eint[0]
        ist_horiz = abs(p2[2] - p1[2]) < 0.25
        if len(eint) == 1:
            typ = "Traufe" if ist_horiz else "Ortgang"
        else:
            if ist_horiz:
                typ = "First"
            else:
                # Kantenmitte mit der Verbindungslinie der beiden angrenzenden Flächenzentren vergleichen:
                # Liegt die Kante HÖHER als die Verbindungslinie der Zentren -> ausspringender Grat!
                # Liegt die Kante TIEFER als die Verbindungslinie der Zentren -> einspringende Kehle!
                c3d_2 = eint[1][3]
                z_kante_mitte = (p1[2] + p2[2]) / 2.0
                z_zentren_mitte = (c3d_1[2] + c3d_2[2]) / 2.0
                typ = "Grat" if z_kante_mitte >= (z_zentren_mitte - 0.05) else "Kehle"

        kanten_summen[typ] += l
        kanten_linien.append((p1[:2], p2[:2], typ, l))

    for name, b, f in [("img_clean.png", None, False), ("img_neigung.png", "neigung", False), ("img_flaeche.png", "flaeche", False), ("img_kanten.png", None, True), ("img_buchstaben.png", "buchstabe", False)]:
        fig, ax = plt.subplots(figsize=(6, 6), dpi=220)
        f_map = {"First": "#E30613", "Grat": "#F39200", "Kehle": "#662483", "Ortgang": "#008D36", "Traufe": "#FFDD00"}
        for df in dachflaechen:
            x, y = df["poly"].exterior.xy
            ax.fill(x, y, color="white")
            cx, cy = df["zentrum"]
            if b == "neigung": ax.text(cx, cy, f"{df['neigung']:.0f}°", fontsize=9, fontweight="bold", ha="center")
            elif b == "flaeche": ax.text(cx, cy, f"{df['flaeche']:.2f} m²".replace(".", ","), fontsize=8, fontweight="bold", ha="center")
            elif b == "buchstabe": ax.text(cx, cy, df["buchstabe"], fontsize=10, fontweight="bold", ha="center")
        for p1, p2, typ, l in kanten_linien:
            ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=f_map.get(typ, "#222") if f else "#222", linewidth=2.2 if f else 1.2)
        ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
        fig.savefig(os.path.join(work_dir, name), transparent=True); plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.2, 5.2), dpi=220)
    for df in dachflaechen:
        x, y = df["poly"].exterior.xy
        ax.fill(x, y, color="#F3F4F6", edgecolor="#333333", linewidth=1.3)
    for mp in alle_solarmodule:
        ax.add_patch(MplPolygon(list(mp.exterior.coords), closed=True, facecolor="#1E3A8A", edgecolor="#93C5FD", linewidth=0.7))
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
    fig.savefig(os.path.join(work_dir, "img_solar.png"), transparent=True); plt.close(fig)

    dach_faces = [df["pts_3d"] for df in dachflaechen]
    ap = np.vstack(dach_faces)
    x_min, x_max = float(ap[:, 0].min()), float(ap[:, 0].max())
    y_min, y_max = float(ap[:, 1].min()), float(ap[:, 1].max())
    z_min, z_max = float(ap[:, 2].min()), float(ap[:, 2].max())
    span = [max(x_max - x_min, 1.0), max(y_max - y_min, 1.0), max(z_max - z_min, 1.2)]

    for datei, azim in [("img_3d_sw.png", 225), ("img_3d_so.png", 315), ("img_3d_nw.png", 135), ("img_3d_no.png", 45)]:
        fig = plt.figure(figsize=(4, 3.5), dpi=220)
        ax = fig.add_subplot(111, projection="3d")
        ax.set_xlim(x_min, x_max); ax.set_ylim(y_min, y_max); ax.set_zlim(z_min, z_max)
        ax.add_collection3d(Poly3DCollection(dach_faces, facecolor="#D1D5DB", edgecolor="#222", linewidth=0.9), autolim=False)
        ax.set_box_aspect(span)
        ax.view_init(elev=25, azim=azim); ax.axis("off"); plt.tight_layout(pad=0)
        fig.savefig(os.path.join(work_dir, datei), transparent=True); plt.close(fig)
    def fmt(val, dec=2):
        return f"{val:.{dec}f}".replace(".", ",")

    netto = sum(d["flaeche"] for d in dachflaechen)
    hauptneigung = np.average([d["neigung"] for d in dachflaechen], weights=[d["flaeche"] for d in dachflaechen])
    logo_html = f'<img src="data:image/png;base64,{base64.b64encode(open(LOGO_DATEI, "rb").read()).decode("utf-8")}" style="height:38px;">' if os.path.exists(LOGO_DATEI) else f'<div class="logo-text">{FIRMENNAME}</div>'

    if os.path.exists("vorlage.html"):
        with open("vorlage.html", "r", encoding="utf-8") as f:
            html = f.read()
    else:
        html = "<html><body><h1>{{LOGO}} - {{ADRESSE}}</h1></body></html>"

    neig_zeilen = "".join([f"<tr><td><b>{fmt(d['neigung'], 1)}°</b></td><td><b>{fmt(d['flaeche'])}</b></td><td><b>{round((d['flaeche']/netto)*100)}%</b></td></tr>" for d in dachflaechen])
    stufen = [0, 6, 9, 11, 13, 16, 21]
    ersetzungen = {
        "{{LOGO}}": logo_html, "{{ADRESSE}}": daten.adresse,
        "{{DATUM}}": datetime.now().strftime("%d.%m.%Y"), "{{ANZAHL}}": str(len(dachflaechen)),
        "{{NEIGUNG}}": fmt(hauptneigung, 1), "{{NETTO}}": fmt(netto), "{{BRUTTO11}}": fmt(netto * 1.11),
        "{{GRAT}}": fmt(kanten_summen["Grat"]), "{{TRAUFE}}": fmt(kanten_summen["Traufe"]),
        "{{ORTGANG}}": fmt(kanten_summen["Ortgang"]), "{{FIRST}}": fmt(kanten_summen["First"]),
        "{{KEHLE}}": fmt(kanten_summen["Kehle"]), "{{FIRSTBLECH}}": "0,00",
        "{{FENSTER_ANZ}}": "0", "{{FENSTER_M}}": "0,00", "{{KAMIN_ANZ}}": "0",
        "{{KAMIN_RUECK}}": "0,00", "{{KAMIN_STUFE}}": "0,00", "{{KAMIN_FRONT}}": "0,00",
        "{{GEGENBLECH}}": "0,00", "{{NEIG_ZEILEN}}": neig_zeilen,
        "{{V_TH}}": "".join([f"<th>{v}%</th>" for v in stufen]),
        "{{V_TD}}": "".join([f"<td>{fmt(netto*(1+v/100))}</td>" for v in stufen]),
        "{{LUFTBILD_SEITE}}": ""
    }
    for k, v in ersetzungen.items():
        html = html.replace(k, v)

    anz_mod = len(alle_solarmodule)
    kwp_gesamt = anz_mod * 0.440
    modul_flaeche = anz_mod * 1.98
    brutto_kosten = round((kwp_gesamt * 2150.0) / 100.0) * 100.0 if anz_mod > 0 else 0.0
    foerderung_eiv = round((kwp_gesamt * 380.0) / 50.0) * 50.0 if anz_mod > 0 else 0.0
    netto_kosten = max(0.0, brutto_kosten - foerderung_eiv)
    ersparnis_jahr = round(gesamt_ertrag_kwh * 0.24)
    amortisation = (netto_kosten / ersparnis_jahr) if ersparnis_jahr > 0 else 0.0

    solar_seite = f"""
    <div class="page">
      <div class="red-stripe"></div>
      <div class="header">{logo_html}<div class="page-title">Photovoltaik-Analyse &amp; Wirtschaftlichkeit</div></div>
      <div class="card" style="text-align:center; padding:12px;">
        <div style="font-size:10pt; font-weight:700; color:#1E3A8A; margin-bottom:6px;">Empfohlene Modulbelegung ({anz_mod} Hochleistungsmodule à 440 Wp)</div>
        <img src="img_solar.png" style="max-height:310px; max-width:95%;">
      </div>
      <div class="grid-2" style="margin-top:12px;">
        <div class="card">
          <div class="card-title">TECHNISCHE KENNZAHLEN (SONNENDACH.CH)</div>
          <table class="data-table">
            <tr><td>Anzahl Solarmodule (440 Wp):</td><td class="val">{anz_mod} Stk.</td></tr>
            <tr><td>Belegte Modulfläche:</td><td class="val">{fmt(modul_flaeche)} m²</td></tr>
            <tr><td>Installierte Anlagenleistung:</td><td class="val" style="color:#1E3A8A;">{fmt(kwp_gesamt)} kWp</td></tr>
            <tr><td>Geschätzter Jahresertrag:</td><td class="val" style="color:#008D36;">{int(round(gesamt_ertrag_kwh)):,} kWh / Jahr</td></tr>
          </table>
        </div>
        <div class="card">
          <div class="card-title">RICHTPREIS &amp; FÖRDERUNG (SCHWEIZ)</div>
          <table class="data-table">
            <tr><td>Richtpreis Anlage inkl. Montage:</td><td class="val">CHF {int(brutto_kosten):,}.–</td></tr>
            <tr><td>Abzgl. Pronovo-Einmalvergütung (EIV):</td><td class="val" style="color:#008D36;">- CHF {int(foerderung_eiv):,}.–</td></tr>
            <tr><td><b>Netto-Investition (Richtwert):</b></td><td class="val"><b>CHF {int(netto_kosten):,}.–</b></td></tr>
            <tr><td>Stromersparnis &amp; Vergütung / Jahr:</td><td class="val">ca. CHF {int(ersparnis_jahr):,}.– (Ø {fmt(amortisation, 1)} J.)</td></tr>
          </table>
        </div>
      </div>
      <div style="font-size:8pt; color:#666; margin-top:8px;">Hinweis: Unverbindliche Richtwerte auf Basis der amtlichen Sonnendach.ch-Daten (BFE). Gerne erstellen wir Ihnen eine exakte Offerte für Aufdach- oder Indach-Solaranlagen.</div>
      <div class="footer"><span>{daten.adresse} | {datetime.now().strftime("%d.%m.%Y")}</span><span>Seite 9</span></div>
    </div>
    """.replace(",", "'")

    html = html.replace("</body>", solar_seite + "\n</body>")

    for img_name in ["img_clean.png", "img_neigung.png", "img_flaeche.png", "img_kanten.png", "img_buchstaben.png", "img_3d_sw.png", "img_3d_so.png", "img_3d_nw.png", "img_3d_no.png", "img_solar.png"]:
        p_img = os.path.join(work_dir, img_name)
        if os.path.exists(p_img):
            b64 = base64.b64encode(open(p_img, "rb").read()).decode("utf-8")
            html = html.replace(f'src="{img_name}"', f'src="data:image/png;base64,{b64}"')

    html_pfad = os.path.join(work_dir, "bericht.html")
    pdf_pfad = os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf")
    with open(html_pfad, "w", encoding="utf-8") as f:
        f.write(html)

    kandidaten = [
        shutil.which("chromium"), shutil.which("chromium-browser"),
        "/usr/bin/chromium", "/usr/bin/chromium-browser",
        shutil.which("msedge"), shutil.which("chrome")
    ]
    browser = next((p for p in kandidaten if p and os.path.exists(p)), None)
    if browser:
        subprocess.run([
            browser, "--headless", "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-gpu", "--single-process", "--no-zygote",
            f"--print-to-pdf={os.path.abspath(pdf_pfad)}", "--no-pdf-header-footer",
            os.path.abspath(html_pfad)
        ], timeout=25, check=False)

@app.post("/api/create-checkout")
def create_checkout(daten: DachAuftrag):
    try:
        auftrag_id = str(uuid.uuid4())[:8]
        verarbeite_auftrag(auftrag_id, daten)

        if "DEIN_STRIPE_KEY" in STRIPE_SECRET_KEY:
            return {"checkout_url": f"{DOMAIN_URL}/download/{auftrag_id}"}

        session = stripe.checkout.Session.create(
            payment_method_types=["card", "twint"],
            line_items=[{"price_data": {"currency": "chf", "product_data": {"name": f"Dachbericht & 3D-DXF ({daten.adresse})"}, "unit_amount": 500}, "quantity": 1}],
            mode="payment",
            success_url=f"{DOMAIN_URL}/download/{auftrag_id}",
            cancel_url=f"{DOMAIN_URL}/"
        )
        return {"checkout_url": session.url}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/download/{auftrag_id}", response_class=HTMLResponse)
def download_seite(auftrag_id: str):
    work_dir = os.path.join("auftraege", auftrag_id)
    hat_pdf = os.path.exists(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))
    hat_dxf = os.path.exists(os.path.join(work_dir, "Dachmodell_3D.dxf"))

    pdf_btn = f'<p><a href="/file/{auftrag_id}/KollerHolzbau_Dachbericht.pdf" style="display:inline-block; background:#D31118; color:#fff; padding:12px 24px; text-decoration:none; border-radius:6px; font-weight:bold;">1. Dach- &amp; Solarbericht (PDF) herunterladen</a></p>' if hat_pdf else f'<p><a href="/file/{auftrag_id}/bericht.html" target="_blank" style="display:inline-block; background:#D31118; color:#fff; padding:12px 24px; text-decoration:none; border-radius:6px; font-weight:bold;">1. Bericht öffnen &amp; als PDF speichern (Strg+P)</a></p>'
    dxf_btn = f'<p><a href="/file/{auftrag_id}/Dachmodell_3D.dxf" style="display:inline-block; background:#008D36; color:#fff; padding:12px 24px; text-decoration:none; border-radius:6px; font-weight:bold;">2. 3D-CAD-Modell (DXF) herunterladen</a></p>' if hat_dxf else '<p style="color:#D31118;">DXF-Datei konnte nicht erstellt werden.</p>'

    return f"""
    <html><body style="font-family:Arial; text-align:center; padding:50px; background:#F4F5F7;">
      <div style="background:#fff; max-width:500px; margin:auto; padding:30px; border-radius:8px; border-top:4px solid #D31118; box-shadow:0 2px 10px rgba(0,0,0,0.08);">
        <h2>Ihr Dach- &amp; Solarbericht ist bereit!</h2>
        {pdf_btn}
        {dxf_btn}
        <p style="margin-top:24px;"><a href="/" style="color:#555; font-size:13px;">&larr; Weiteres Dach berechnen</a></p>
      </div>
    </body></html>
    """

@app.get("/file/{auftrag_id}/{dateiname}")
def hole_datei(auftrag_id: str, dateiname: str):
    pfad = os.path.join("auftraege", auftrag_id, dateiname)
    if not os.path.exists(pfad):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return FileResponse(pfad, filename=dateiname)
