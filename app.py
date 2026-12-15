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
