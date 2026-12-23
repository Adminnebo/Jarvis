"""Ir de una ventana del panel a otra, que la voz siga alla, y «apágate» (backend/ventanas.py, web/voz.js)."""

import pytest
from fastapi.testclient import TestClient

from backend import acceso, cerebro, continuidad, erp, herramientas, main, paneles_jh, ventanas

USUARIO = "u-ventanas"


@pytest.fixture(autouse=True)
def _limpio():
    def borrar():
        for d in (ventanas._siguen, ventanas._rumbo, ventanas._viene):
            d.clear()
        for uid in (USUARIO, acceso.por_defecto().id):
            continuidad._turnos.pop(uid, None)
            paneles_jh.salir(uid)
    borrar()
    yield
    borrar()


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
    sigue = lambda u=USUARIO: ventanas.tomar_voz(u, "kpis")["sigue"]  # noqa: E731
    assert not sigue()
    ventanas.dejar_voz(USUARIO)
    assert not sigue("otra-persona")
    assert sigue() and not sigue()
    ventanas.dejar_voz(USUARIO)
    ventanas.poner_rumbo(USUARIO, "KPIs", "dime las ventas")
    ahora = ventanas.time.time()
    monkeypatch.setattr(ventanas.time, "time", lambda: ahora + ventanas.VIDA + 1)
    assert ventanas.tomar_voz(USUARIO, "kpis") == {"sigue": False}


TURNOS = [{"quien": "usuario", "texto": "¿Cuanto debe Ferreteria Ejemplo?"}, {"quien": "jarvis", "texto": "Debe 1,000 pesos."}]


def test_la_voz_nueva_sabe_de_donde_viene_y_lo_que_se_hablo():
    persona = acceso.Usuario(id=USUARIO, nombre="Prueba", rol="admin")
    ventanas.dejar_voz(USUARIO, "cobranzas", TURNOS)
    ventanas.dejar_voz(USUARIO, "cobranzas", TURNOS)          # avisa al empezar a irse y otra vez al salir
    assert ventanas.tomar_voz(USUARIO, "kpis") == {"sigue": True}
    paneles_jh.activar(USUARIO, "kpis", "tok")
    texto = cerebro._donde_quedaron(persona)
    assert texto.count("Ferreteria Ejemplo") == 1 and "Debe 1,000 pesos." in texto
    assert "de la ventana Cobranzas (alla: cartera" in texto and "KPIs" in texto
    paneles_jh.activar(USUARIO, "marketing", "tok")            # ya esta en otra: eso ya no es de donde viene
    assert "de la ventana" not in cerebro._donde_quedaron(persona)


def test_lo_que_falta_se_hace_al_llegar():
    paneles_jh.activar(USUARIO, "cobranzas", "tok")
    herramientas.ejecutar_completo("ir_a_ventana", '{"destino": "KPIs", "luego": "filtra marzo"}', USUARIO)
    dato = ventanas.tomar_voz(USUARIO, "kpis")
    assert dato["sigue"] is False and dato["luego"].endswith("filtra marzo")
    assert ventanas.tomar_voz(USUARIO, "kpis") == {"sigue": False}
    herramientas.ejecutar_completo("ir_a_ventana", '{"destino": "KPIs", "luego": "filtra marzo"}', USUARIO)
    assert "luego" not in ventanas.tomar_voz(USUARIO, "marketing")      # se fue a otra


def test_sin_enlace_directo_pasa_por_el_ecosistema():
    paneles_jh.activar(USUARIO, "kpis", "tok")
    ir = lambda d, luego="": (ventanas.dejar_voz(USUARIO, "kpis", TURNOS), ventanas.ir(USUARIO, d, luego))  # noqa: E731
    ir("Cobranzas", "busca a Ferreteria Ejemplo")
    # El ERP es solo de paso: toca el cuadro, y la voz y lo que falta esperan a la ventana final.
    assert ventanas.tomar_voz(USUARIO, "erp", lleva=True) == {"sigue": False, "destino": "Cobranzas"}
    dato = ventanas.tomar_voz(USUARIO, "cobranzas")
    assert dato["sigue"] and "Ferreteria Ejemplo" in dato["luego"]
    assert ventanas._viene[USUARIO]["de"] == "kpis"
    # El cuadro no esta: el ERP vuelve a preguntar y sigue aqui.
    ir("Bodega", "mira que falta")
    assert ventanas.tomar_voz(USUARIO, "erp", lleva=True)["destino"] == "Bodega"
    dato = ventanas.tomar_voz(USUARIO, "erp", lleva=True)
    assert dato["sigue"] and "destino" not in dato and "mira que falta" in dato["luego"]
    # Al Ecosistema o al ERP ya se llego. Y un ERP que aun no sabe tocar el cuadro enciende la voz como antes.
    for destino in ("Ecosistema", "el inicio", "Nebo ERP"):
        ir(destino)
        assert ventanas.tomar_voz(USUARIO, "erp", lleva=True) == {"sigue": True}, destino
    ir("Cobranzas")
    assert ventanas.tomar_voz(USUARIO, "erp") == {"sigue": True} and not ventanas._rumbo


def test_desde_el_erp_tambien(monkeypatch):
    monkeypatch.setattr(erp, "en_la_lista", lambda u: True)
    paneles_jh.activar(USUARIO, "erp", "tok")
    orden = erp.manejar(USUARIO, "herramienta", {"nombre": "KPIs", "luego": "dime las ventas"}).adjuntos[0]["orden"]
    assert orden["accion"] == "herramienta" and orden["nombre"] == "KPIs"
    assert ventanas._rumbo[USUARIO]["luego"] == "dime las ventas"
    erp.manejar(USUARIO, "abrir", {"ruta": "/facturas"})       # siguio en el ERP: lo que faltaba lo hace aqui
    assert USUARIO not in ventanas._rumbo


def test_sabe_que_se_hace_en_cada_ventana():
    texto = paneles_jh.instruccion("cobranzas", USUARIO)
    assert all(q in texto for q in (ventanas.QUE_HACE["kpis"], ventanas.QUE_HACE["marketing"], "`luego`", "ir_a_ventana"))
    assert ventanas.QUE_HACE["cobranzas"] not in ventanas.instruccion("sitio")      # la web de otra empresa
    assert "herramienta" in ventanas.instruccion("erp") and ventanas.instruccion("presentacion") == ""


def test_la_ruta_de_la_voz_que_sigue():
    cliente = TestClient(main.app)
    assert cliente.post("/api/voz/sigue", json={"tomar": True}).json() == {"sigue": False}
    assert cliente.post("/api/voz/sigue", json={}).json() == {"sigue": True}
    assert cliente.post("/api/voz/sigue", json={"tomar": True}).json() == {"sigue": True}
    cliente.post("/api/voz/sigue", json={"panel": "kpis", "turnos": TURNOS})
    assert cliente.post("/api/voz/sigue", json={"tomar": True, "panel": "erp", "lleva": True}).json() == {"sigue": True}
    assert "Ferreteria Ejemplo" in continuidad.para_prompt(acceso.por_defecto())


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
