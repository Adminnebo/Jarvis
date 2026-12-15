"""Agregar a inicio en iPhone/iPad: el manifiesto y los iconos salen sin sesion
(iOS los pide asi) y las paginas de entrada ya traen el icono y el nombre."""

import json

from fastapi.testclient import TestClient

from backend.main import app


def test_manifiesto_e_iconos_sin_sesion():
    cliente = TestClient(app)
    r = cliente.get("/manifest.webmanifest")
    assert r.status_code == 200
    datos = json.loads(r.content)
    assert datos["display"] == "standalone" and datos["start_url"] == "/"
    for icono in datos["icons"]:
        assert cliente.get(icono["src"]).status_code == 200
    assert cliente.get("/iconos/jarvis-180.png").headers["content-type"] == "image/png"


def test_la_entrada_trae_icono_y_nombre_para_ios():
    html = TestClient(app).get("/").text
    assert 'rel="apple-touch-icon" href="/iconos/jarvis-180.png"' in html
    assert 'name="apple-mobile-web-app-title" content="Jarvis"' in html
    assert 'rel="manifest"' in html
