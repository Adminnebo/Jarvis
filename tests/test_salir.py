"""Boton de cerrar sesion: POST /salir borra la cookie de Jarvis."""

from fastapi.testclient import TestClient

from backend import acceso
from backend.main import app


def _con_sesion(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return cliente


def test_con_sesion_se_ofrece_cerrarla(monkeypatch):
    cliente = _con_sesion(monkeypatch)
    assert cliente.get("/api/estado").json()["puede_salir"] is True


def test_cerrar_sesion_borra_la_cookie_y_vuelve_a_pedir_entrar(monkeypatch):
    cliente = _con_sesion(monkeypatch)
    r = cliente.post("/salir", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert f'{acceso.COOKIE}=""' in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]
    assert acceso.COOKIE not in cliente.cookies
    assert cliente.get("/api/estado").status_code == 401
    assert "Contrasena" in cliente.get("/").text


def test_cerrar_sesion_sin_sesion_no_falla(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    assert TestClient(app).post("/salir", follow_redirects=False).status_code == 303


def test_en_local_sin_clave_no_hay_sesion_que_cerrar():
    assert TestClient(app).get("/api/estado").json()["puede_salir"] is False
