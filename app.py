import os
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
from dach_engine import adresse_suchen_proxy, verarbeite_auftrag, render_download
from vorprojekt_engine import lade_kataster_parzelle, erstelle_vorprojekt_logic

app = FastAPI()
os.makedirs("auftraege", exist_ok=True)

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
def api_suche(q: str):
    return adresse_suchen_proxy(q)

@app.post("/api/create-checkout")
def create_checkout(daten: DachAuftrag):
    auftrag_id = verarbeite_auftrag(daten)
    return {"checkout_url": f"/download/{auftrag_id}"}

@app.get("/download/{auftrag_id}", response_class=HTMLResponse)
def download_seite(auftrag_id: str):
    return render_download(
        "Dachbericht und 3D-Modell bereit",
        f"/file/{auftrag_id}/KollerHolzbau_Dachbericht.pdf", "Architektur-Dachbericht (PDF)",
        f"/file/{auftrag_id}/Dachmodell_3D.dxf", "3D-CAD-Modell (DXF)"
    )

@app.get("/api/parzelle")
def api_parzelle(lat: float, lon: float, adresse: str = ""):
    return lade_kataster_parzelle(lat, lon, adresse)

@app.post("/api/vorprojekt")
async def api_vorprojekt(request: Request):
    body = await request.json()
    auftrag_id = erstelle_vorprojekt_logic(body)
    return {"checkout_url": f"/download-vp/{auftrag_id}"}

@app.get("/download-vp/{auftrag_id}", response_class=HTMLResponse)
def download_vp_seite(auftrag_id: str):
    return render_download(
        "Vorprojekt-Studie bereit",
        f"/file/{auftrag_id}/KollerHolzbau_Vorprojekt.pdf", "Architektur-Machbarkeitsstudie (PDF)",
        f"/file/{auftrag_id}/Vorprojekt_3D.dxf", "3D-CAD-Modell inkl. Parzelle (DXF)"
    )

@app.get("/file/{auftrag_id}/{dateiname}")
def hole_datei(auftrag_id: str, dateiname: str):
    pfad = os.path.join("auftraege", auftrag_id, dateiname)
    if not os.path.exists(pfad):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return FileResponse(pfad, filename=dateiname)
