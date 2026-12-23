"""Jarvis maneja la web publica que una empresa arma en el Nebo ERP (sitio_pantalla.py)."""

import json

import pytest

from backend import acceso, cerebro, confirmacion, fuentes, herramientas, main, panel_pantalla, paneles_jh
from backend import cotizaciones, sitio_pantalla

USUARIO = "sb-ed"
ED = acceso.Usuario(USUARIO, "Ed", "admin")


@pytest.fixture(autouse=True)
def limpio():
    paneles_jh._activos.clear()
    panel_pantalla._pendientes.clear()
    yield
    paneles_jh._activos.clear()
    panel_pantalla._pendientes.clear()


@pytest.fixture
def en_tienda():
    paneles_jh.activar(USUARIO, "sitio", "token-panel")


@pytest.fixture
def en_jh(monkeypatch):
    buscados = []

    def buscar(fuente, tabla, texto, limite=20):
        buscados.append((tabla, texto))
        return [{"Codigo": "990011", "Descripcion": "CASCO DE PRUEBA AZUL", "Marca": "ACME", "P1": 100},
                {"Codigo": "990012", "Descripcion": "CASCO DE PRUEBA ROJO", "Marca": "ACME", "P1": 110}]

    monkeypatch.setattr(cotizaciones, "fuente_precios", lambda: "precios")
    monkeypatch.setattr(cotizaciones, "fuente_catalogo", lambda: "catalogo")
    monkeypatch.setattr(fuentes, "buscar_en_tabla", buscar)
    paneles_jh.activar(USUARIO, "sitio_jh", "token-panel")
    return buscados


def _manejar(accion, argumentos):
    return herramientas.ejecutar_completo(
        "manejar_panel", json.dumps({"accion": accion, "argumentos": argumentos}), USUARIO)


def _orden(accion, argumentos):
    _, adjuntos = _manejar(accion, argumentos)
    assert len(adjuntos) == 1 and adjuntos[0]["tipo"] == "pantalla"
    return adjuntos[0]["orden"]


def test_en_la_web_tiene_las_herramientas_del_panel(en_tienda):
    nombres = {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=ED)}
    assert {"manejar_panel", "confirmar_en_panel"} <= nombres


def test_busca_abre_fotos_y_agrega_sin_preguntar(en_tienda):
    assert _orden("buscar", {"texto": "taladro inalambrico"}) == {"accion": "buscar", "texto": "taladro inalambrico"}
    assert _orden("ver", {"producto": "2"}) == {"accion": "ver", "producto": "2"}
    assert _orden("foto", {}) == {"accion": "foto"}
    assert _orden("foto", {"producto": "taladro", "numero": 2}) == {"accion": "foto", "producto": "taladro", "numero": "2"}
    assert _orden("agregar", {"producto": "taladro"}) == {"accion": "agregar", "producto": "taladro"}
    assert _orden("agregar", {"producto": "taladro", "cantidad": 3})["cantidad"] == "3"
    assert _orden("quitar", {"linea": "ultima"}) == {"accion": "quitar", "linea": "ultima"}
    assert _orden("filtrar", {"valor": "Pinturas"}) == {"accion": "filtrar", "valor": "Pinturas"}


def test_acepta_los_argumentos_como_texto_o_como_objeto(en_tienda):
    assert _orden("ver", json.dumps({"producto": "llave"})) == _orden("ver", {"producto": "llave"})
    paneles_jh.activar(USUARIO, "conversaciones", "t")          # y en los paneles de siempre
    assert _orden("buscar", {"texto": "Ana"}) == {"accion": "buscar", "texto": "Ana"}


def test_lo_que_falta_o_no_existe_no_llega_a_la_pagina(en_tienda):
    for accion, argumentos in (("agregar", {}), ("volar", {}), ("ajustar", {"campo": "tema"}), ("ver", "no es json"),
                               ("abrir", {"destino": "https://otro.sitio"})):
        assert _manejar(accion, argumentos)[1] == [], accion


def test_mandar_la_solicitud_y_cambiar_la_web_piden_un_si(en_tienda):
    for accion, argumentos, dice in (("pulsar", {"boton": "Solicitar cotización"}, "Solicitar"),
                                     ("pulsar", {"boton": "Crear cotización"}, "Crear"),
                                     ("pulsar", {"boton": "Enviar"}, "Enviar"),
                                     ("ajustar", {"campo": "tema", "valor": "oscuro"}, "tema"),
                                     ("ajustar", {"campo": "publicar"}, "publicar")):
        texto, adjuntos = _manejar(accion, argumentos)
        assert adjuntos == [] and dice in texto and "confirmar_en_panel" in texto
        assert dice in confirmacion._boton_panel(USUARIO, panel_pantalla._pendientes[USUARIO].creado)[0]
        _, hecho = herramientas.ejecutar_completo("confirmar_en_panel", "{}", USUARIO)
        assert hecho[0]["orden"] == {"accion": accion, **argumentos, "confirmado": True}
        assert herramientas.ejecutar_completo("confirmar_en_panel", "{}", USUARIO)[1] == []     # una sola vez
    assert _orden("pulsar", {"boton": "Ver detalles"})["boton"] == "Ver detalles"


def test_en_la_web_de_jh_por_nombre_elige_en_su_base_y_sigue_por_codigo(en_jh):
    for accion in ("ver", "foto", "agregar"):
        texto, adjuntos = _manejar(accion, {"producto": "casco azul"})
        assert adjuntos == [] and "990011" in texto and "P1 100" in texto and f"llama YA a {accion}" in texto
    assert _orden("agregar", {"producto": "990 011", "cantidad": 2}) == {
        "accion": "agregar", "producto": "990011", "cantidad": "2"}
    en_jh.clear()
    assert _orden("ver", {"producto": "2"})["producto"] == "2"       # el segundo de la pagina
    assert _orden("buscar", {"texto": "cascos"})["texto"] == "cascos"
    assert _orden("foto", {}) == {"accion": "foto"}
    assert en_jh == []


def test_la_tienda_de_otra_empresa_no_toca_la_base_de_jh(en_tienda, monkeypatch):
    monkeypatch.setattr(fuentes, "buscar_en_tabla", lambda *a, **k: pytest.fail("busco en JH"))
    assert _orden("agregar", {"producto": "casco azul"})["producto"] == "casco azul"
    texto = paneles_jh.instruccion("sitio", USUARIO)
    assert "SOLO de esta pagina" in texto and "List_ProductosIA" not in texto
    assert "List_ProductosIA" in paneles_jh.instruccion("sitio_jh", USUARIO)


@pytest.mark.parametrize("panel", ["sitio", "sitio_jh"])
def test_sus_reglas_van_primero_y_una_sola_vez(panel):
    paneles_jh.activar(USUARIO, panel, "t")
    bloque = paneles_jh.instruccion(panel, USUARIO)
    texto = cerebro.instrucciones(ED, "Algo mas.\n\n" + bloque + "\n\nPANTALLA: catalogo")
    assert texto.count("HAZ LO QUE TE PIDEN, DE UNA") == 1
    assert texto.index("HAZ LO QUE TE PIDEN, DE UNA") < texto.index("Lo mas importante, por encima de todo")
    assert "PANTALLA: catalogo" in texto
    paneles_jh.salir(USUARIO)
    assert "HAZ LO QUE TE PIDEN, DE UNA" not in cerebro.instrucciones(ED)


def test_la_pantalla_es_para_actuar():
    texto = main.texto_de_pantalla("Productos: 1. Casco", "sitio")
    assert "Productos: 1. Casco" in texto and "punto por punto" not in texto
    assert "base de JH" in main.texto_de_pantalla("x", "sitio_jh") and "base de JH" not in texto


def test_cambiar_de_panel_deja_sin_efecto_lo_preparado(en_tienda):
    _manejar("ajustar", {"campo": "tema", "valor": "oscuro"})
    paneles_jh.activar(USUARIO, "conversaciones", "t")
    assert herramientas.ejecutar_completo("confirmar_en_panel", "{}", USUARIO)[1] == []
    assert sitio_pantalla.panel_actual(USUARIO) == ""
