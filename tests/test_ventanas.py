"""Ir de una ventana del panel a otra, que la voz siga alla, y «apágate» (backend/ventanas.py, web/voz.js)."""

import pytest
from fastapi.testclient import TestClient

from backend import acceso, cerebro, herramientas, main, paneles_jh, ventanas

USUARIO = "u-ventanas"


@pytest.fixture(autouse=True)
def _limpio():
    ventanas._siguen.clear()
    yield
    ventanas._siguen.clear()
    paneles_jh.salir(USUARIO)


def _nombres(usuario_id=USUARIO):
    usuario = acceso.Usuario(id=usuario_id, nombre="Prueba", rol="admin")
    return {h.get("name") for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=usuario)}


def test_solo_se_ofrece_en_una_ventana_del_panel():
    assert "ir_a_ventana" not in _nombres()
    for panel, si in (("kpis", True), ("cobranzas", True), ("sitio", True), ("erp", False), ("presentacion", False)):
        paneles_jh.activar(USUARIO, panel, "tok")
        assert ("ir_a_ventana" in _nombres()) is si, panel
        assert ("ir_a_ventana" in paneles_jh.instruccion(panel, USUARIO)) is si, panel


def test_la_orden_la_hace_la_pagina():
    paneles_jh.activar(USUARIO, "kpis", "tok")
    texto, adjuntos = herramientas.ejecutar_completo("ir_a_ventana", '{"destino": " Ecosistema "}', USUARIO)
    assert adjuntos == [{"tipo": "ventana", "destino": "Ecosistema"}] and "Ecosistema" in texto
    assert herramientas.ejecutar_completo("ir_a_ventana", '{"destino": ""}', USUARIO)[1] == []
    paneles_jh.activar(USUARIO, "erp", "tok")
    assert herramientas.ejecutar_completo("ir_a_ventana", '{"destino": "KPIs"}', USUARIO)[1] == []


def test_la_voz_se_retoma_una_vez_y_solo_enseguida(monkeypatch):
    assert not ventanas.tomar_voz(USUARIO)
    ventanas.dejar_voz(USUARIO)
    assert not ventanas.tomar_voz("otra-persona")
    assert ventanas.tomar_voz(USUARIO) and not ventanas.tomar_voz(USUARIO)
    ventanas.dejar_voz(USUARIO)
    ahora = ventanas.time.time()
    monkeypatch.setattr(ventanas.time, "time", lambda: ahora + ventanas.VIDA + 1)
    assert not ventanas.tomar_voz(USUARIO)


def test_la_ruta_de_la_voz_que_sigue():
    cliente = TestClient(main.app)
    assert cliente.post("/api/voz/sigue", json={"tomar": True}).json() == {"sigue": False}
    assert cliente.post("/api/voz/sigue", json={}).json() == {"sigue": True}
    assert cliente.post("/api/voz/sigue", json={"tomar": True}).json() == {"sigue": True}


def test_apagarse_solo_se_ofrece_a_la_pagina_que_sabe(monkeypatch):
    usuario = acceso.por_defecto()
    nombres = lambda **k: {h.get("name") for h in cerebro.configuracion_de_sesion(usuario, **k)["tools"]}  # noqa: E731
    assert "apagar_voz" not in nombres() and "apagar_voz" in nombres(apagable=True)
    vistos = []
    monkeypatch.setattr(cerebro, "negociar_webrtc", lambda o, u, extra="", apagable=False: vistos.append(apagable) or "v=0")
    cliente = TestClient(main.app)
    cliente.post("/api/voz/sdp", content="v=0")
    cliente.post("/api/voz/sdp?apagar=1", content="v=0")
    assert vistos == [False, True]
