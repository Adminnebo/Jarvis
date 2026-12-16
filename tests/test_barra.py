"""La barra de abajo del celular y el menu «Más» de cada persona (barra.py, /api/estructura/barra)."""

import pytest
from fastapi.testclient import TestClient

from backend import barra
from backend.main import app


def _entrar(clave: str) -> TestClient:
    c = TestClient(app)
    assert c.post("/acceso", data={"clave": clave}, follow_redirects=False).status_code in (302, 303)
    return c


@pytest.fixture
def con_cuentas(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_ANA", "la-de-ana")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")


def test_por_defecto_sin_guardar(con_cuentas):
    d = _entrar("la-de-ana").get("/api/estructura/barra").json()
    assert d["espacios"] == barra.ESPACIOS == 3
    assert d["barra"] == ["whatsapp", "correo", "calendario"] and d["guardada"] is False
    assert d["orden"][0] == "reuniones" and set(d["orden"]) | set(d["barra"]) == set(barra.ELEMENTOS)
    assert len(d["orden"]) == len(barra.ELEMENTOS) - 3


def test_guardar_y_leer_por_persona(con_cuentas):
    ana = _entrar("la-de-ana")
    r = ana.put("/api/estructura/barra", json={"barra": ["reuniones", None, "tareas"],
                                                "orden": ["ajustes", "avisos", "whatsapp"]})
    assert r.status_code == 200
    d = ana.get("/api/estructura/barra").json()
    assert d["barra"] == ["reuniones", None, "tareas"] and d["guardada"] is True   # el hueco se respeta
    assert d["orden"][:3] == ["ajustes", "avisos", "whatsapp"]
    assert "reuniones" not in d["orden"] and "tareas" not in d["orden"]
    assert len(d["orden"]) == len(barra.ELEMENTOS) - 2                               # nada se pierde
    # Otra persona no ve lo de Ana.
    assert _entrar("la-del-admin").get("/api/estructura/barra").json()["barra"] == ["whatsapp", "correo", "calendario"]
    # Restablecer vuelve a lo de por defecto.
    assert ana.delete("/api/estructura/barra").json()["barra"] == ["whatsapp", "correo", "calendario"]
    assert ana.get("/api/estructura/barra").json()["guardada"] is False


def test_lo_que_no_existe_se_rellena(con_cuentas):
    ana = _entrar("la-de-ana")
    d = ana.put("/api/estructura/barra", json={"barra": ["fantasma", "drive", "drive"],
                                                "orden": ["nada", "meet", "meet"]}).json()
    # «fantasma» y el «drive» repetido se caen; sus lugares van a los de por defecto libres.
    assert d["barra"] == ["whatsapp", "drive", "correo"]
    assert d["orden"][0] == "meet" and d["orden"].count("meet") == 1 and "nada" not in d["orden"]


def test_lo_guardado_que_ya_no_existe_se_ignora_al_leer(con_cuentas, monkeypatch):
    ana = _entrar("la-de-ana")
    ana.put("/api/estructura/barra", json={"barra": ["meet", "drive", "tareas"], "orden": []})
    monkeypatch.setattr(barra, "ELEMENTOS", tuple(e for e in barra.ELEMENTOS if e != "drive"))
    d = ana.get("/api/estructura/barra").json()
    assert d["barra"] == ["meet", "whatsapp", "tareas"] and "drive" not in d["orden"]


def test_sin_permiso_no_entra(con_cuentas, monkeypatch):
    monkeypatch.setattr(barra, "SOLO_ADMIN", frozenset({"meet"}))
    ana, admin = _entrar("la-de-ana"), _entrar("la-del-admin")
    d = ana.put("/api/estructura/barra", json={"barra": ["meet", None, None], "orden": ["meet"]}).json()
    assert d["barra"] == ["whatsapp", None, None] and "meet" not in d["orden"]
    d = admin.put("/api/estructura/barra", json={"barra": ["meet", None, None], "orden": []}).json()
    assert d["barra"] == ["meet", None, None]


def test_validacion(con_cuentas):
    ana = _entrar("la-de-ana")
    assert ana.put("/api/estructura/barra", json={"barra": ["a", "b", "c", "d"], "orden": []}).status_code == 400
    assert ana.put("/api/estructura/barra", json={"barra": "whatsapp", "orden": []}).status_code == 422
    assert ana.put("/api/estructura/barra", json={"barra": [], "orden": ["x" * 41]}).status_code == 400
    assert ana.put("/api/estructura/barra", json={"barra": [], "orden": ["x"] * 101}).status_code == 422


def test_sin_sesion_no_entra(con_cuentas):
    assert TestClient(app).get("/api/estructura/barra").status_code in (401, 302, 303, 307)


def test_normalizar_sin_base():
    assert barra.normalizar(None, None, "usuario")["barra"] == [None, None, None]   # vacia a proposito
    assert len(barra.normalizar(None, None, "usuario")["orden"]) == len(barra.ELEMENTOS)
    assert barra.normalizar(["whatsapp"], [], "usuario")["barra"] == ["whatsapp", None, None]
    # Si los de por defecto ya estan, el hueco de uno que se cayo se llena con otro permitido.
    assert barra.normalizar(["whatsapp", "correo", "calendario", "x"], [], "usuario")["barra"] == ["whatsapp", "correo", "calendario"]
    assert barra.normalizar(["x", "correo", "calendario"], [], "usuario")["barra"] == ["whatsapp", "correo", "calendario"]
    d = barra.normalizar(["whatsapp", "correo", 5], [], "usuario")
    assert d["barra"] == ["whatsapp", "correo", "calendario"]


def test_la_pagina_y_el_servidor_tienen_la_misma_lista():
    """web/estructura.js pinta la barra al instante con su propia copia: tiene que coincidir."""
    import re
    from pathlib import Path

    js = (Path(__file__).resolve().parent.parent / "web" / "estructura.js").read_text(encoding="utf-8")
    lista = lambda nombre: re.findall(r'"(\w+)"', re.search(rf"const {nombre} = \[([^\]]*)\]", js).group(1))
    assert tuple(lista("ORDEN_ELEMENTOS")) == barra.ELEMENTOS
    assert tuple(lista("BARRA_POR_DEFECTO")) == barra.POR_DEFECTO_BARRA
