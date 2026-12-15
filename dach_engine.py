import os, gc, uuid, math
from datetime import datetime
import numpy as np
import ezdxf
from weasyprint import HTML as WeasyHTML
from shapely.geometry import Polygon
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPoly

def t_dach(tag, inhalt="", attr=""):
    a = (" " + attr) if attr else ""
    return chr(60) + tag + a + chr(62) + str(inhalt) + chr(60) + "/" + tag + chr(62)

def berechne_dach_flaechen(flaechen_raw, lat, lon, neigung_deg=28.0):
    m_lat = 111132.0
    m_lon = 111320.0 * math.cos(math.radians(lat))
    rad = math.radians(neigung_deg)
    ergebnisse = list()
    for idx, pts in enumerate(flaechen_raw):
        if len(pts) < 3:
            continue
        poly_m = Polygon([((p[1] - lon) * m_lon, (p[0] - lat) * m_lat) for p in pts]).buffer(0)
        if poly_m.is_empty or poly_m.area < 2.0:
            continue
        grund_fl = poly_m.area
        geneigt_fl = grund_fl / math.cos(rad)
        nutzbar_pv = geneigt_fl * 0.78
        kwp = nutzbar_pv * 0.215
        kwh = kwp * 1020.0
        coords = list(poly_m.exterior.coords)[:-1]
        kanten = [round(math.hypot(coords[(i+1)%len(coords)][0]-coords[i][0], coords[(i+1)%len(coords)][1]-coords[i][1]), 2) for i in range(len(coords))]
        ergebnisse.append({
            "nr": idx + 1, "poly": poly_m, "grund_fl": round(grund_fl, 1),
            "geneigt_fl": round(geneigt_fl, 1), "kwp": round(kwp, 1),
            "kwh": round(kwh, 0), "kanten": kanten, "neigung": neigung_deg
        })
    return ergebnisse
def zeichne_dach_plaene(work_dir, flaechen):
    fig, ax = plt.subplots(figsize=(5.6, 4.5), dpi=180)
    farben = ["#DBEAFE", "#FEF3C7", "#DCFCE7", "#FCE7F3"]
    for i, f in enumerate(flaechen):
        px, py = f["poly"].exterior.xy
        ax.fill(px, py, facecolor=farben[i % len(farben)], edgecolor="#09090B", linewidth=1.6)
        cx, cy = f["poly"].centroid.x, f["poly"].centroid.y
        ax.text(cx, cy, f"Dach {f['nr']}\n{f['geneigt_fl']} m²\n{f['kwp']} kWp", fontsize=7, fontweight="bold", ha="center", va="center", color="#09090B")
        coords = list(f["poly"].exterior.coords)[:-1]
        for k in range(len(coords)):
            p1, p2 = coords[k], coords[(k+1)%len(coords)]
            mx, my = (p1[0]+p2[0])/2.0, (p1[1]+p2[1])/2.0
            ax.text(mx, my, f"{f['kanten'][k]} m", fontsize=6.2, color="#1D4ED8", fontweight="bold", ha="center", va="center", bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85))
    ax.set_aspect("equal"); ax.axis("off"); plt.tight_layout(pad=0.2)
    fig.savefig(os.path.join(work_dir, "dach_plan.png"), format="png", facecolor="white"); plt.close(fig); gc.collect()

    fig3, ax3 = plt.subplots(figsize=(5.6, 4.5), dpi=180)
    for i, f in enumerate(flaechen):
        coords = list(f["poly"].exterior.coords)[:-1]
        ys = [p[1] for p in coords]
        y_min, y_max = min(ys), max(ys)
        span_y = max(y_max - y_min, 1.0)
        tan_a = math.tan(math.radians(f["neigung"]))
        pts_b = [(p[0], p[1]) for p in coords]
        pts_t = [(p[0] + ((p[1]-y_min)*tan_a)*0.35, p[1] + ((p[1]-y_min)*tan_a)*0.65 + 2.8) for p in coords]
        ax3.add_patch(MplPoly(pts_b, closed=True, facecolor="#94A3B8", edgecolor="#334155", alpha=0.5))
        ax3.add_patch(MplPoly(pts_t, closed=True, facecolor="#27272A" if i%2==0 else "#3F3F46", edgecolor="#09090B", linewidth=1.3))
        for k in range(len(coords)):
            w_f = [pts_b[k], pts_b[(k+1)%len(coords)], pts_t[(k+1)%len(coords)], pts_t[k]]
            ax3.add_patch(MplPoly(w_f, closed=True, facecolor="#D4A36A", edgecolor="#5C3A21", linewidth=0.7, alpha=0.85))
    ax3.autoscale(); ax3.set_aspect("equal"); ax3.axis("off"); plt.tight_layout(pad=0.2)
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
    doc.layers.add("01_DACH_TRAUFE", color=3); doc.layers.add("02_DACH_3D", color=1)
    for f in flaechen:
        coords = list(f["poly"].exterior.coords)
        msp.add_lwpolyline(coords, close=True, dxfattribs={"layer": "01_DACH_TRAUFE"})
        ys = [p[1] for p in coords[:-1]]
        y_min = min(ys) if ys else 0.0
        pts3d = [(float(p[0]), float(p[1]), float(3.0 + (p[1]-y_min)*math.tan(math.radians(neigung)))) for p in coords[:-1]]
        if len(pts3d) >= 3:
            msp.add_3dface(pts3d[:4], dxfattribs={"layer": "02_DACH_3D"})
    doc.saveas(os.path.join(work_dir, "Dach_3D.dxf"))

    if flaechen:
        zeichne_dach_plaene(work_dir, flaechen)
    tot_fl = sum(f["geneigt_fl"] for f in flaechen)
    tot_kwp = sum(f["kwp"] for f in flaechen)
    tot_kwh = sum(f["kwh"] for f in flaechen)
    datum = datetime.now().strftime("%d.%m.%Y")

    kpis = t_dach("tr", t_dach("td", t_dach("div", f"{tot_fl:.1f} m²", 'class="kpi-val"') + t_dach("div", "Dachfläche geneigt", 'class="kpi-lbl"'), 'class="kpi"') + t_dach("td", t_dach("div", f"{neigung:.0f}°", 'class="kpi-val"') + t_dach("div", "Dachneigung", 'class="kpi-lbl"'), 'class="kpi"') + t_dach("td", t_dach("div", f"{tot_kwp:.1f} kWp", 'class="kpi-val"') + t_dach("div", "PV-Leistung (78%)", 'class="kpi-lbl"'), 'class="kpi"') + t_dach("td", t_dach("div", f"{int(tot_kwh):,} kWh/a", 'class="kpi-val"') + t_dach("div", "Solarertrag / Jahr", 'class="kpi-lbl"'), 'class="kpi"'))
    img1 = chr(60) + 'img src="dach_plan.png" style="width:235px;height:200px;"' + chr(62)
    img2 = chr(60) + 'img src="dach_3d.png" style="width:235px;height:200px;"' + chr(62)
    plaene = t_dach("tr", t_dach("td", t_dach("div", "Bemaßter Dach-Aufmassplan", 'class="plan-caption"') + img1, 'class="plan-box"') + t_dach("td", t_dach("div", "3D-Dachmodell & Neigung", 'class="plan-caption"') + img2, 'class="plan-box"'))
    rows = t_dach("tr", t_dach("th", "Teilfläche") + t_dach("th", "Grundriss m²") + t_dach("th", "Geneigt m²") + t_dach("th", "Kantenlängen (m)") + t_dach("th", "Solar kWp / kWh"))
    for f in flaechen:
        rows += t_dach("tr", t_dach("td", f"Dachfläche {f['nr']}") + t_dach("td", f"{f['grund_fl']} m²") + t_dach("td", f"{f['geneigt_fl']} m²") + t_dach("td", " · ".join(str(k) for k in f["kanten"])) + t_dach("td", f"{f['kwp']} kWp · {int(f['kwh'])} kWh/a"))
    seite = t_dach("div", t_dach("div", t_dach("div", "KOLLER HOLZBAU STUDIO", 'class="brand"') + t_dach("div", f"Dach-Aufmass & Solar-CAD | {datum}", 'class="sub-brand"'), 'class="top-bar"') + t_dach("div", "Dachsanierung · Photovoltaik · CAD-Aufmass", 'class="kicker"') + t_dach("h1", f"Dach- & Solarbericht: {adresse}", 'class="title"') + t_dach("table", kpis, 'class="kpi-table"') + t_dach("table", plaene, 'class="plan-table"') + t_dach("div", "Einzelauswertung der erfassten Dachflächen", 'class="sec-h"') + t_dach("table", rows, 'class="reg-table"') + t_dach("div", t_dach("span", "KOLLER HOLZBAU GMBH · 3D-CAD Dach_3D.dxf inklusive") + t_dach("span", "Seite 1 von 1"), 'class="footer"'), 'class="page"').replace(",", "'")

    vorlage = open("vorprojekt_vorlage.html", "r", encoding="utf-8").read()
    WeasyHTML(string=vorlage.replace("{{SEITEN}}", seite), base_url=work_dir).write_pdf(os.path.join(work_dir, "KollerHolzbau_Dachbericht.pdf"))
    return auftrag_id
