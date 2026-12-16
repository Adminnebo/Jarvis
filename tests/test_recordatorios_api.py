"""La pestaña Recordatorios (/apps/recordatorios y /api/recordatorios*), en local (sin contraseña)."""

import pytest
from fastapi.testclient import TestClient

from backend import mapas, recordatorios
from backend.main import app


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.delenv("JARVIS_MAPS_KEY", raising=False)
    mapas.olvidar_cache()
    return TestClient(app)


def test_pagina_y_crud(cliente):
    assert cliente.get("/apps/recordatorios").status_code == 200
    r = cliente.post("/api/recordatorios", json={"texto": "Llamar a Ana", "cuando": "en 2 horas"})
    assert r.status_code == 200 and r.json()["resumen"].startswith("Listo: te recuerdo «Llamar a Ana»")
    (rec,) = cliente.get("/api/recordatorios").json()["recordatorios"]
    assert rec["texto"] == "Llamar a Ana" and rec["origen"] == "manual"

    assert cliente.patch(f"/api/recordatorios/{rec['id']}", json={"texto": "Llamar a Ana Perez"}).status_code == 200
    assert cliente.post(f"/api/recordatorios/{rec['id']}/posponer", json={"minutos": 30}).json()["resumen"].startswith("Pospuesto")
    assert cliente.post(f"/api/recordatorios/{rec['id']}/listo").status_code == 200
    assert cliente.get("/api/recordatorios").json()["recordatorios"] == []
    (pasado,) = cliente.get("/api/recordatorios?cuales=pasados").json()["recordatorios"]
    assert (pasado["texto"], pasado["estado"]) == ("Llamar a Ana Perez", "listo")
    assert cliente.delete(f"/api/recordatorios/{rec['id']}").status_code == 200
    assert cliente.post("/api/recordatorios/nada/cancelar").status_code == 404


def test_errores_claros(cliente):
    r = cliente.post("/api/recordatorios", json={"texto": "x", "cuando": "algún día"})
    assert r.status_code == 400 and "No entendi" in r.json()["error"]


def test_interpretar(cliente):
    d = cliente.get("/api/recordatorios-interpretar", params={"cuando": "mañana a las 9"}).json()
    assert d["entendido"] and d["legible"] == "mañana a las 9:00" and not d["pasado"]
    assert cliente.get("/api/recordatorios-interpretar", params={"cuando": "zzz"}).json() == {"entendido": False}


def test_ajustes_lugares_y_ubicacion(cliente):
    d = cliente.get("/api/recordatorios-ajustes").json()
    assert d["ajustes"]["compartir_ubicacion"] is False and d["ubicacion"] is None
    assert d["mapas"]["proveedor"] == "estimado"
    # Apagado: la ubicacion no se guarda.
    r = cliente.post("/api/recordatorios-ubicacion", json={"lat": 18.48, "lon": -69.93, "fuente": "navegador"})
    assert r.status_code == 409 and r.json()["apagado"]
    assert cliente.put("/api/recordatorios-ajustes", json={"compartir_ubicacion": True, "margen_min": 20}).status_code == 200
    assert cliente.post("/api/recordatorios-ubicacion", json={"lat": 18.48, "lon": -69.93, "fuente": "navegador"}).status_code == 200
    d = cliente.get("/api/recordatorios-ajustes").json()
    assert d["ajustes"]["margen_min"] == 20 and d["ubicacion"]["fuente"] == "navegador"
    assert "lat" not in d["ubicacion"]   # la pantalla no necesita las coordenadas
    assert cliente.delete("/api/recordatorios-ubicacion").status_code == 200
    assert cliente.get("/api/recordatorios-ajustes").json()["ubicacion"] is None
    assert cliente.put("/api/recordatorios-ajustes", json={"margen_min": 500}).status_code == 400

    r = cliente.post("/api/recordatorios-lugares", json={"nombre": "casa", "direccion": "18.4861, -69.9312"})
    assert r.status_code == 200
    lugar = r.json()["lugar"]
    assert (lugar["lat"], lugar["lon"]) == (18.4861, -69.9312)
    assert cliente.post("/api/recordatorios-lugares", json={"nombre": "x", "direccion": "un sitio"}).status_code == 400
    assert cliente.delete(f"/api/recordatorios-lugares/{lugar['id']}").status_code == 200
    assert recordatorios.lugares("cualquiera") == []
