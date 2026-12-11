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
from shapely.geometry import Polygon, Point
from shapely.ops import triangulate, unary_union
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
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
def verarbeite_auftrag(auftrag_id, daten: DachAuftrag):
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    segmente = list()
    url = "https://" + "solar.googleapis." + "com/v1/buildingInsights:findClosest"
    for qual in ["HIGH", "MEDIUM", "LOW"]:
        try:
            r = requests.get(url, params={"location.latitude": daten.lat, "location.longitude": daten.lon, "requiredQuality": qual, "key": GOOGLE_API_KEY}, timeout=10)
            if r.status_code == 200:
                segmente = r.json().get("solarPotential", dict()).get("roofSegmentStats", list())
                if segmente:
                    break
        except Exception:
            pass

    m_lat = 111132.0
    m_lon = 111320.0 * math.cos(math.radians(daten.lat))
    google_infos = list()
    for seg in segmente:
        c = seg.get("center", dict())
        cx = (c.get("longitude", daten.lon) - daten.lon) * m_lon
        cy = (c.get("latitude", daten.lat) - daten.lat) * m_lat
        google_infos.append({"xy": np.array([cx, cy]), "pitch": float(seg.get("pitchDegrees", 25.0))})

    polygone = list()
    for fl in daten.flaechen:
        pts_m = [((pt[1] - daten.lon) * m_lon, (pt[0] - daten.lat) * m_lat) for pt in fl]
        p = Polygon(pts_m).buffer(0)
        if not p.is_empty and p.area > 0.5:
            polygone.append(p)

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
                            if math.hypot(ep[0]-proj[0], ep[1]-proj[1]) < 0.08:
                                neu.append(ep)
        if len(neu) > len(coords):
            polygone[idx] = Polygon(neu).buffer(0)

    gesamt_dach = unary_union(polygone).buffer(0)
    aussenrand = gesamt_dach.boundary

    flaechen_neigungen = list()
    for poly in polygone:
        c_xy = np.array([poly.centroid.x, poly.centroid.y])
        if google_infos:
            bg = min(google_infos, key=lambda g: np.linalg.norm(g["xy"] - c_xy))
            pitch = max(bg["pitch"], 12.0)
        else:
            pitch = 26.0
        flaechen_neigungen.append(pitch)

    avg_pitch = float(np.mean(flaechen_neigungen)) if flaechen_neigungen else 26.0
    tan_avg = math.tan(math.radians(min(avg_pitch, 65.0)))

    dachflaechen = list()
    for poly, pitch in zip(polygone, flaechen_neigungen):
        coords = list(poly.exterior.coords)[:-1]
        pts_3d = list()
        for vx, vy in coords:
            abstand_rand = float(aussenrand.distance(Point(vx, vy)))
            z_val = 0.0 if abstand_rand < 0.25 else abstand_rand * tan_avg
            pts_3d.append([vx, vy, z_val])
        pts_3d_arr = np.array(pts_3d, dtype=float)
        wahre_fl = poly.area / max(math.cos(math.radians(pitch)), 0.2)

        tris = list()
        for t in triangulate(poly):
            if poly.contains(t.representative_point()):
                t_pts = list()
                for tx, ty in list(t.exterior.coords)[:-1]:
                    ab_t = float(aussenrand.distance(Point(tx, ty)))
                    tz = 0.0 if ab_t < 0.25 else ab_t * tan_avg
                    t_pts.append([tx, ty, tz])
                tris.append(np.array(t_pts, dtype=float))

        dachflaechen.append({
            "poly": poly, "pts_3d": pts_3d_arr, "tris_3d": tris,
            "flaeche": wahre_fl, "neigung": pitch,
            "zentrum": (poly.representative_point().x, poly.representative_point().y)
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

    if os.path.exists(LOGO_DATEI):
        b64_logo = base64.b64encode(open(LOGO_DATEI, "rb").read()).decode("utf-8")
        logo_html = f'<img src="data:image/png;base64,{b64_logo}" style="height:38px;">'
    else:
        logo_html = f'<div class="logo-text">{FIRMENNAME}</div>'

    with open("vorlage.html", "r", encoding="utf-8") as f:
        html = f.read()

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

    for img_name in ["img_clean.png", "img_neigung.png", "img_flaeche.png", "img_kanten.png", "img_buchstaben.png", "img_3d_sw.png", "img_3d_so.png", "img_3d_nw.png", "img_3d_no.png"]:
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
        subprocess.run([browser, "--headless=new", "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", f"--print-to-pdf={os.path.abspath(pdf_pfad)}", "--no-pdf-header-footer", os.path.abspath(html_pfad)], check=False)

@app.post("/api/create-checkout")
def create_checkout(daten: DachAuftrag):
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

@app.get("/download/{auftrag_id}", response_class=HTMLResponse)
def download_seite(auftrag_id: str):
    work_dir = os.path.join("auftraege", auftrag_id)
    hat_pdf = os.path.exists(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))
    hat_dxf = os.path.exists(os.path.join(work_dir, "Dachmodell_3D.dxf"))

    pdf_btn = f'<p><a href="/file/{auftrag_id}/KollerHolzbau_Dachbericht.pdf" style="display:inline-block; background:#D31118; color:#fff; padding:12px 24px; text-decoration:none; border-radius:6px; font-weight:bold;">1. 8-seitigen Dachbericht (PDF) herunterladen</a></p>' if hat_pdf else '<p style="color:#D31118;">PDF wird noch erzeugt – bitte kurz neu laden (F5) oder HTML-Bericht öffnen.</p><p><a href="/file/' + auftrag_id + '/bericht.html" target="_blank">Bericht im Browser öffnen &amp; drucken</a></p>'
    dxf_btn = f'<p><a href="/file/{auftrag_id}/Dachmodell_3D.dxf" style="display:inline-block; background:#008D36; color:#fff; padding:12px 24px; text-decoration:none; border-radius:6px; font-weight:bold;">2. 3D-CAD-Modell (DXF) herunterladen</a></p>' if hat_dxf else '<p style="color:#D31118;">DXF-Datei konnte nicht erstellt werden.</p>'

    return f"""
    <html><body style="font-family:Arial; text-align:center; padding:50px; background:#F4F5F7;">
      <div style="background:#fff; max-width:500px; margin:auto; padding:30px; border-radius:8px; border-top:4px solid #D31118; box-shadow:0 2px 10px rgba(0,0,0,0.08);">
        <h2>Ihr Dachbericht ist bereit!</h2>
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
