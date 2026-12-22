"""Jarvis maneja la pantalla de los paneles de JH (conversaciones, cotizaciones, cobranzas,
marketing, reactivacion) con ordenes que ejecuta el widget en la pagina (panel_pantalla.py)."""

import json

import pytest

from backend import acceso, cerebro, confirmacion, herramientas, panel_pantalla, paneles_jh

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
def en_conversaciones():
    paneles_jh.activar(USUARIO, "conversaciones", "token-panel")


def _manejar(accion, argumentos):
    return herramientas.ejecutar_completo(
        "manejar_panel", json.dumps({"accion": accion, "argumentos": json.dumps(argumentos)}), USUARIO)


def _nombres():
    return {h["name"] for h in cerebro.catalogo_de_herramientas(con_conectores=False, usuario=ED)}


def test_solo_con_un_panel_de_jh_abierto():
    assert "manejar_panel" not in _nombres()
    texto, adjuntos = _manejar("pulsar", {"boton": "Nuevo chat"})
    assert adjuntos == [] and "panel de JH abierto" in texto
    for otro in ("erp", "kpis", "presentacion"):     # esos tienen lo suyo
        paneles_jh.activar(USUARIO, otro, "t")
        assert "manejar_panel" not in _nombres()
        assert _manejar("pulsar", {"boton": "x"})[1] == []
    for panel in panel_pantalla.PANELES:
        paneles_jh.activar(USUARIO, panel, "t")
        assert {"manejar_panel", "confirmar_en_panel"} <= _nombres()


def test_las_ordenes_van_a_la_pagina(en_conversaciones):
    texto, adjuntos = _manejar("abrir", {"destino": "No leídas"})
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "abrir", "destino": "No leídas"}}]
    assert "Ultima orden" in texto
    assert _manejar("buscar", {"texto": "ferreteria"})[1][0]["orden"] == {"accion": "buscar", "texto": "ferreteria"}
    assert _manejar("abrir_fila", {"fila": 3})[1][0]["orden"] == {"accion": "abrir_fila", "fila": "3"}
    assert _manejar("filtrar", {"campo": "Canal", "valor": "WhatsApp"})[1][0]["orden"]["valor"] == "WhatsApp"
    orden = _manejar("escribir", {"campo": "Mensaje", "texto": "Hola, ¿cómo va?"})[1][0]["orden"]
    assert orden == {"accion": "escribir", "campo": "Mensaje", "texto": "Hola, ¿cómo va?"}
    # Un boton que no manda nada va directo.
    assert _manejar("pulsar", {"boton": "Nuevo chat"})[1][0]["orden"] == {"accion": "pulsar", "boton": "Nuevo chat"}


def test_ordenes_mal_armadas(en_conversaciones):
    assert "Las que hay" in _manejar("borrar_todo", {})[0]
    assert "Falta valor" in _manejar("filtrar", {"campo": "Canal"})[0]
    assert "Falta texto" in _manejar("escribir", {"campo": "Mensaje"})[0]
    assert "«/»" in _manejar("abrir", {"destino": "https://otro.com"})[0]
    assert _manejar("abrir", {"destino": "javascript:alert(1)"})[1] == []
    orden = _manejar("buscar", {"texto": "x" * 900})[1][0]["orden"]
    assert len(orden["texto"]) == panel_pantalla.MAX_TEXTO


@pytest.mark.parametrize("boton", ["Enviar", "Eliminar conversación", "Apagar a Camila", "Guardar", "Llamar",
                                   "Bloquear", "Publicar ahora"])
def test_un_boton_definitivo_espera_el_si(en_conversaciones, boton):
    texto, adjuntos = _manejar("pulsar", {"boton": boton})
    assert adjuntos == [] and "confirmar_en_panel" in texto
    assert (f"pulsar «{boton}» en el panel de JH", "confirmar_en_panel") in confirmacion.pendientes(USUARIO)
    texto, adjuntos = herramientas.ejecutar_completo("confirmar_en_panel", "{}", USUARIO)
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "pulsar", "boton": boton, "confirmado": True}}]
    # Un «si» repetido no lo pulsa dos veces.
    assert herramientas.ejecutar_completo("confirmar_en_panel", "{}", USUARIO)[1] == []


def test_confirmar_en_otro_panel_no_pulsa(en_conversaciones):
    _manejar("pulsar", {"boton": "Enviar"})
    paneles_jh.activar(USUARIO, "cobranzas", "t")
    texto, adjuntos = herramientas.ejecutar_completo("confirmar_en_panel", "{}", USUARIO)
    assert adjuntos == [] and "Ya no estas en el panel" in texto


def test_las_palabras_que_no_son_definitivas():
    for boton in ("No leídas", "Nuevo chat", "Llamadas", "Cobros", "Pagos", "Cargar más chats"):
        assert not panel_pantalla.es_definitivo(boton), boton


def test_la_lista_de_definitivos_es_la_misma_en_el_widget():
    from pathlib import Path

    js = (Path(panel_pantalla.__file__).parent.parent / "web" / "jarvis-widget.js").read_text(encoding="utf-8")
    inicio = js.index("var DEFINITIVOS = [")
    lista = js[inicio:js.index("];", inicio)]
    for palabra in panel_pantalla.DEFINITIVOS:
        assert f'"{palabra}"' in lista, palabra


def test_la_instruccion_del_panel_explica_la_pantalla():
    for panel in panel_pantalla.PANELES:
        texto = paneles_jh.instruccion(panel, USUARIO)
        assert "manejar_panel" in texto and "confirmar_en_panel" in texto and "Ultima orden" in texto
        assert texto.startswith(paneles_jh.JARVIS_COMPLETO)
    for otro in ("kpis", "presentacion"):
        assert "manejar_panel" not in paneles_jh.instruccion(otro, USUARIO)
