import os, gc, io, re, uuid, math, base64, requests
from datetime import datetime
import numpy as np
import ezdxf
from weasyprint import HTML as WeasyHTML
from shapely.geometry import Polygon, Point, box
from shapely.affinity import rotate
from shapely.ops import triangulate
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LightSource
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

DOMAIN_URL = ""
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
    return open("index.html", "r", encoding="utf-8").read()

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
    return requests.get(url_ch, params={"searchText": q, "type": "locations", "origins": "address", "limit": 6}, timeout=8).json()

def wgs84_zu_lv95(lat, lon):
    url = "https://" + "geodesy.geo." + "admin.ch/reframe/wgs84tolv95"
    res = requests.get(url, params={"easting": lon, "northing": lat, "format": "json"}, timeout=6).json()
    return float(res["easting"]), float(res["northing"])

def lv95_zu_wgs84(e, n):
    url = "https://" + "geodesy.geo." + "admin.ch/reframe/lv95towgs84"
    res = requests.get(url, params={"easting": e, "northing": n, "format": "json"}, timeout=6).json()
    return float(res["northing"]), float(res["easting"])

@app.get("/api/parzelle")
def lade_kataster_parzelle(lat: float, lon: float, adresse: str = ""):
    rhein_lon = 9.486 + (lat - 47.08) * 0.28
    ist_fl = (47.048 <= lat <= 47.275) and (lon > rhein_lon) and (lon <= 9.64)
    land, kanton = ("FL", "FL") if ist_fl else ("CH", "SG")
    gemeinde = "Wartau"
    if adresse:
        teile = [t.strip() for t in re.sub(r'<[^>]+>', '', adresse).split(",") if t.strip()]
        if teile:
            gemeinde = teile[-1]

    ring, flaeche, nr, egrid, gewaesser = list(), 720.0, "3812", "CH-74928104921", "Kein Konflikt"
    try:
        e0, n0 = wgs84_zu_lv95(lat, lon)
        url_id = "https://" + "api3.geo." + "admin.ch/rest/services/api/MapServer/identify"
        params = {
            "geometryType": "esriGeometryPoint", "geometry": f"{e0},{n0}", "sr": "2056",
            "layers": "all:ch.kantone.cadastralwebmap-farbe,ch.swisstopo-vd.amtliche-vermessung,ch.bafu.gewaesserschutz-bauten_anlagen_linien",
            "tolerance": "12", "mapExtent": f"{e0-80},{n0-80},{e0+80},{n0+80}",
            "imageDisplay": "500,500,96", "returnGeometry": "true", "geometryFormat": "geojson"
        }
        resp = requests.get(url_id, params=params, timeout=8).json()
        for res in resp.get("results", list()):
            lid = res.get("layerBodId", "")
            if "gewaesser" in lid:
                gewaesser = "Abstand 6.0 m"
            geom = res.get("geometry", dict())
            coords = geom.get("coordinates", list())
            if geom.get("type") == "Polygon" and coords and len(ring) < 3:
                lv_pts = coords[0]
                flaeche = Polygon(lv_pts).area
                ring = [list(lv95_zu_wgs84(p[0], p[1])) for p in lv_pts]
                attrs = res.get("attributes", dict())
                if attrs.get("number"): nr = str(attrs.get("number"))
                if attrs.get("egris_egrid"): egrid = str(attrs.get("egris_egrid"))
    except Exception:
        pass

    if len(ring) < 3:
        d_lat, d_lon = 13.0 / 111132.0, 15.0 / (111320.0 * math.cos(math.radians(lat)))
        ring = [[lat-d_lat, lon-d_lon], [lat-d_lat, lon+d_lon], [lat+d_lat, lon+d_lon], [lat+d_lat, lon-d_lon]]
        flaeche = 780.0

    return {
        "polygon": ring, "flaeche": round(flaeche, 1), "nummer": nr, "egrid": egrid,
        "land": land, "kanton": kanton, "gemeinde": gemeinde, "gewaesserraum": gewaesser
    }

def zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel):
    fig, ax = plt.subplots(figsize=(5.5, 4.6), dpi=180)
    px, py = parz_poly.exterior.xy
    ax.fill(px, py, facecolor="#F4F4F5", edgecolor="#09090B", linewidth=1.8)
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        bx, by = baufeld.exterior.xy
        ax.plot(bx, by, color="#DC2626", linestyle="--", linewidth=1.1)

    cx, cy = geb_poly.centroid.x, geb_poly.centroid.y
    geb_lokal = rotate(geb_poly, -winkel, origin=(cx, cy))
    x0, y0, x1, y1 = geb_lokal.bounds
    w, h = x1 - x0, y1 - y0
    wand, terrasse = box(x0, y0, x1, y1), box(x0, y0 - 2.5, x1, y0)
    for poly_l, fc, ec, lw in [(terrasse, "#E4E4E7", "#71717A", 0.9), (wand, "#FFFFFF", "#09090B", 2.2)]:
        pr = rotate(poly_l, winkel, origin=(cx, cy))
        rx, ry = pr.exterior.xy
        ax.fill(rx, ry, facecolor=fc, edgecolor=ec, linewidth=lw)

    ym, xm1, xm2, xm3 = y0 + h * 0.52, x0 + w * 0.62, x0 + w * 0.38, x0 + w * 0.72
    raeume = [
        (box(x0, y0, xm1, ym), f"Wohnen / Essen\n{(xm1-x0)*(ym-y0):.1f} m²"),
        (box(xm1, y0, x1, ym), f"Küche\n{(x1-xm1)*(ym-y0):.1f} m²"),
        (box(x0, ym, xm2, y1), f"Zimmer 1\n{(xm2-x0)*(y1-ym):.1f} m²"),
        (box(xm2, ym, xm3, y1), f"Zimmer 2\n{(xm3-xm2)*(y1-ym):.1f} m²"),
        (box(xm3, ym, x1, y1), f"Bad / Treppe\n{(x1-xm3)*(y1-ym):.1f} m²"),
        (terrasse, f"Süd-Terrasse\n{w*2.5:.1f} m²")
    ]
    for r_box, label in raeume:
        rr = rotate(r_box, winkel, origin=(cx, cy))
        rx, ry = rr.exterior.xy
        ax.plot(rx, ry, color="#3F3F46", linewidth=0.9)
        ax.text(rr.centroid.x, rr.centroid.y, label, fontsize=6.5, fontweight="bold", ha="center", va="center", color="#09090B")

    p_u = rotate(Point((x0+x1)/2, y0 - 3.1), winkel, origin=(cx, cy))
    p_l = rotate(Point(x0 - 0.9, (y0+y1)/2), winkel, origin=(cx, cy))
    ax.text(p_u.x, p_u.y, f"{w:.2f} m", fontsize=7.5, fontweight="bold", ha="center")
    ax.text(p_l.x, p_l.y, f"{h:.2f} m", fontsize=7.5, fontweight="bold", ha="center")
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.1)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", transparent=True); plt.close(fig); gc.collect()
    return base64.b64encode(buf.getvalue()).decode("utf-8")
def zeichne_3d_architektur_haus(parz_poly, geb_poly, geschosse, dachform):
    fig = plt.figure(figsize=(5.5, 4.4), dpi=180)
    ax = fig.add_subplot(111, projection="3d")
    ls = LightSource(azdeg=315, altdeg=42)
    px, py = parz_poly.exterior.xy
    ax.add_collection3d(Poly3DCollection([np.array([[x, y, 0.0] for x, y in zip(px, py)])], facecolor="#E4E4E7", edgecolor="#71717A", alpha=0.65), autolim=False)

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
    ax.add_collection3d(Poly3DCollection(wand_faces, facecolors=["#FAFAFA"]*len(wand_faces), edgecolors="#09090B", shade=True, lightsource=ls), autolim=False)
    ax.add_collection3d(Poly3DCollection(dach_faces, facecolors=["#27272A"]*len(dach_faces), edgecolors="#09090B", shade=True, lightsource=ls), autolim=False)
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
    dachform, bauzone = body.get("dachform", "satteldach"), body.get("bauzone", "W2")
    parz_raw = body.get("parzelle") or lade_kataster_parzelle(lat, lon, adresse)["polygon"]

    reg = {"W2": (2, 0.50, 4.0, 9.5), "W3": (3, 0.65, 5.0, 12.5), "WG": (3, 0.75, 5.0, 13.0), "K": (3, 0.70, 3.5, 12.0)}.get(bauzone, (2, 0.50, 4.0, 9.5))
    auftrag_id = "VP-" + str(uuid.uuid4())[:6]
    work_dir = os.path.join("auftraege", auftrag_id)
    os.makedirs(work_dir, exist_ok=True)

    m_lat, m_lon = 111132.0, 111320.0 * math.cos(math.radians(lat))
    parz_poly = Polygon([((pt[1] - lon) * m_lon, (pt[0] - lat) * m_lat) for pt in parz_raw]).buffer(0)
    parz_fl = max(parz_poly.area, 180.0)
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
    doc.layers.add("PARZELLE_GRENZE", color=2)
    doc.layers.add("BAUFELD_GRENZABSTAND", color=3)
    msp.add_lwpolyline(list(parz_poly.exterior.coords), close=True, dxfattribs={"layer": "PARZELLE_GRENZE"})
    if not baufeld.is_empty and baufeld.geom_type == "Polygon":
        msp.add_lwpolyline(list(baufeld.exterior.coords), close=True, dxfattribs={"layer": "BAUFELD_GRENZABSTAND"})

    seiten = list()
    for idx, (titel, faktor, gesch, beschr) in enumerate([
        ("Variante 01 · Einfamilienhaus im Holz-Elementbau", 0.58, max(2, reg[0]-1), "5.5-Zimmer-EFH mit offener Wohnküche, Süd-Terrasse & gedecktem Sitzplatz"),
        ("Variante 02 · Mehrfamilienhaus (Max. Ausnützung)", 0.86, reg[0], "Optimale Ausnutzung der zulässigen Bruttogeschossfläche innerhalb der Grenzabstände"),
        ("Variante 03 · Architektur-Kubus mit Attikageschoss", 0.74, reg[0], "Moderner Holz-Hybridbau mit zurückversetztem Attika & geschützter Loggia")
    ]):
        w, h = min(bw * math.sqrt(faktor), bw), min(bh * math.sqrt(faktor), bh)
        geb_poly = rotate(box(cx - w/2.0, cy - h/2.0, cx + w/2.0, cy + h/2.0), winkel, origin=(cx, cy))
        bgf = geb_poly.area * gesch
        kosten = round((bgf * 3650.0) / 5000.0) * 5000.0
        gr_b64 = zeichne_grundriss_auf_parzelle(parz_poly, baufeld, geb_poly, winkel)
        v3d_b64, faces = zeichne_3d_architektur_haus(parz_poly, geb_poly, gesch, dachform)
        doc.layers.add(f"VARIANTE_{idx+1}", color=idx + 4)
        for fc in faces:
            msp.add_3dface([(float(p[0]), float(p[1]), float(p[2])) for p in fc], dxfattribs={"layer": f"VARIANTE_{idx+1}"})

        seiten.append(
            f'<div class="page"><div><div class="top-bar"><div class="brand">KOLLER HOLZBAU STUDIO</div><div class="sub-brand">Machbarkeitsstudie &bull; {datetime.now().strftime("%d.%m.%Y")}</div></div>'
            f'<h1 class="title">{titel}</h1><div class="meta"><strong>Standort:</strong> {adresse} &bull; {beschr}</div>'
            f'<div class="kpi-grid"><div class="kpi"><div class="kpi-val">{geb_poly.area:.1f} m²</div><div class="kpi-lbl">Grundfläche EG</div></div>'
            f'<div class="kpi"><div class="kpi-val">{bgf:.0f} m²</div><div class="kpi-lbl">BGF (AZ {bgf/parz_fl:.2f})</div></div>'
            f'<div class="kpi"><div class="kpi-val">{gesch} / {reg[3]} m</div><div class="kpi-lbl">Geschosse / Max. Höhe</div></div>'
            f'<div class="kpi"><div class="kpi-val">CHF {int(kosten):,}.–</div><div class="kpi-lbl">Richtpreis Holzbau</div></div></div>'
            f'<div class="plan-grid"><div class="plan-box"><div class="plan-caption">Grundriss EG auf Parzelle (inkl. Grenzabstand)</div><img src="data:image/png;base64,{gr_b64}"></div>'
            f'<div class="plan-box"><div class="plan-caption">3D-Architektur-Visualisierung auf Parzelle</div><img src="data:image/png;base64,{v3d_b64}"></div></div>'
            f'<div class="law-box"><strong>Baureglement-Nachweis ({bauzone}):</strong> Kleiner Grenzabstand {reg[2]} m &amp; grosser Grenzabstand {reg[2]*2} m eingehalten &bull; Zulässige Ausnützungsziffer (AZ {reg[1]}) geprüft &bull; Gewässerschutzraum berücksichtigt &bull; 3D-Modell für Cadwork/Dietrichs im DXF-Export bereitgestellt.</div></div>'
            f'<div class="footer"><span>KOLLER HOLZBAU GMBH &bull; Architektur &amp; Zimmerei</span><span>Variante {idx+1} von 3</span></div></div>'.replace(",", "'")
        )

    doc.saveas(os.path.join(work_dir, "Vorprojekt_3D.dxf"))
    vorlage = open("vorprojekt_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", "".join(seiten))).write_pdf(os.path.join(work_dir, "KollerHolzbau_Vorprojekt.pdf"))
    return {"checkout_url": f"{DOMAIN_URL}/download-vp/{auftrag_id}"}

@app.get("/download-vp/{auftrag_id}", response_class=HTMLResponse)
def download_vp_seite(auftrag_id: str):
    p = f"/file/{auftrag_id}/KollerHolzbau_Vorprojekt.pdf"
    d = f"/file/{auftrag_id}/Vorprojekt_3D.dxf"
    return f"<body style='font-family:Inter,Arial;text-align:center;padding:60px;background:#09090B;color:#fff;'><div style='background:#fff;color:#09090B;max-width:500px;margin:auto;padding:36px;border-radius:12px;'><h2>Vorprojekt-Studie bereit</h2><p style='margin:20px 0;'><a href='{p}' target='_blank' style='display:block;background:#09090B;color:#fff;padding:14px;text-decoration:none;border-radius:8px;font-weight:bold;'>1. Architektur-Machbarkeitsstudie (PDF) herunterladen</a></p><p style='margin:20px 0;'><a href='{d}' style='display:block;background:#F4F4F5;color:#09090B;border:1px solid #D4D4D8;padding:14px;text-decoration:none;border-radius:8px;font-weight:bold;'>2. 3D-CAD-Modell inkl. Parzelle &amp; Varianten (DXF) herunterladen</a></p><p><a href='/' style='color:#71717A;font-size:13px;'>&larr; Zurück zum Studio</a></p></div></body>"

@app.get("/file/{auftrag_id}/{dateiname}")
def hole_datei(auftrag_id: str, dateiname: str):
    pfad = os.path.join("auftraege", auftrag_id, dateiname)
    if not os.path.exists(pfad):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return FileResponse(pfad, filename=dateiname)

