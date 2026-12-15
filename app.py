import os, requests
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from vorprojekt_engine import lade_kataster_parzelle, erstelle_vorprojekt_logic
from dach_engine import erstelle_dachbericht_logic

app = FastAPI()

@app.get("/")
async def home():
    with open("index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())

@app.get("/leaflet.css")
async def leaflet_css():
    return FileResponse("leaflet.css", media_type="text/css")

@app.get("/leaflet.js")
async def leaflet_js():
    return FileResponse("leaflet.js", media_type="application/javascript")

@app.get("/api/suche")
async def api_suche(q: str = ""):
    if len(q.strip()) < 2:
        return {"results": list()}
    url = "https://admin.ch"
    r = requests.get(url, params={"searchText": q, "type": "locations", "limit": 8}, timeout=6)
    return r.json() if r.status_code == 200 else {"results": list()}

@app.get("/api/parzelle")
async def api_parzelle(lat: float, lon: float, adresse: str = ""):
    return lade_kataster_parzelle(lat, lon, adresse)
@app.post("/api/vorprojekt")
async def api_vorprojekt(req: Request):
    aid = erstelle_vorprojekt_logic(await req.json())
    return {"checkout_url": f"/ergebnis/{aid}"}

@app.post("/api/dachbericht")
async def api_dachbericht(req: Request):
    aid = erstelle_dachbericht_logic(await req.json())
    return {"checkout_url": f"/ergebnis/{aid}"}

@app.post("/api/create-checkout")
async def api_checkout_fallback(req: Request):
    aid = erstelle_dachbericht_logic(await req.json())
    return {"checkout_url": f"/ergebnis/{aid}"}

@app.get("/download/{aid}/{dateiname}")
async def download_file(aid: str, dateiname: str):
    pfad = os.path.join("auftraege", aid, dateiname)
    if not os.path.exists(pfad):
        return JSONResponse({"error": "Datei nicht gefunden"}, status_code=404)
    return FileResponse(pfad, filename=dateiname)
@app.get("/ergebnis/{aid}")
async def ergebnis_seite(aid: str):
    ist_dach = aid.startswith("DB-")
    titel = "Dach- & Solarbericht bereit" if ist_dach else "Machbarkeits- & Vorprojekt-Dossier bereit"
    pdf_name = "KollerHolzbau_Dachbericht.pdf" if ist_dach else "KollerHolzbau_Vorprojekt.pdf"
    dxf_name = "Dach_3D.dxf" if ist_dach else "Vorprojekt_3D.dxf"
    sub = "Inklusive bemaßtem Dachplan, PV-Modulbelegung, Ertragsberechnung und 3D-Dach-CAD." if ist_dach else "Inklusive ÖREB-, GWR- & Gewässerraum-Prüfung, 3 Architektur-Varianten und 3D-DXF."

    html = f"""<!DOCTYPE html>
<html lang="de-CH"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{titel} – Koller Holzbau Studio</title>
<style>
  body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#F4F4F5;color:#09090B;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:20px;}}
  .card{{background:#FFFFFF;border:1px solid #E4E4E7;border-radius:14px;max-width:520px;width:100%;padding:32px;box-shadow:0 12px 32px rgba(0,0,0,0.08);}}
  .brand{{font-size:11px;font-weight:800;letter-spacing:1.5px;color:#71717A;text-transform:uppercase;margin-bottom:8px;}}
  h1{{font-size:22px;font-weight:800;margin:0 0 8px 0;}}
  p{{font-size:14px;color:#52525B;line-height:1.5;margin:0 0 24px 0;}}
  .btn{{display:block;text-align:center;text-decoration:none;padding:14px 18px;border-radius:9px;font-weight:700;font-size:14px;margin-bottom:10px;}}
  .btn-primary{{background:#09090B;color:#FFFFFF;}}
  .btn-sec{{background:#F4F4F5;color:#09090B;border:1px solid #D4D4D8;}}
  .back{{display:inline-block;margin-top:12px;font-size:13px;color:#52525B;text-decoration:none;font-weight:600;}}
</style></head><body><div class="card">
  <div class="brand">KOLLER HOLZBAU STUDIO · AUFTRAG {aid}</div>
  <h1>{titel}</h1><p>{sub}</p>
  <a class="btn btn-primary" href="/download/{aid}/{pdf_name}" target="_blank">PDF-Dokumentation herunterladen</a>
  <a class="btn btn-sec" href="/download/{aid}/{dxf_name}">3D-CAD-Modell ({dxf_name}) herunterladen</a>
  <a class="back" href="/">← Zurück zur Karte</a>
</div></body></html>"""
    return HTMLResponse(html)
