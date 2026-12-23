"""Jarvis en la pestana KPIs del portal de JH: ve la pagina y la maneja con ordenes."""

import json

import pytest

from backend import herramientas, kpis_pantalla, paneles_jh

USUARIO = "sb-ed"


@pytest.fixture
def en_kpis():
    paneles_jh.activar(USUARIO, "kpis", "token-panel")
    yield
    paneles_jh._activos.clear()


def _manejar(accion, argumentos):
    return herramientas.ejecutar_completo("manejar_kpis", json.dumps({"accion": accion, "argumentos": json.dumps(argumentos)}),
                                          USUARIO)


def test_el_panel_existe_y_lleva_sus_instrucciones():
    assert paneles_jh.existe("kpis")
    texto = paneles_jh.instruccion("kpis", USUARIO)
    assert "manejar_kpis" in texto and "Ultima orden" in texto


def test_fuera_de_la_pestana_no_maneja_nada():
    paneles_jh._activos.clear()
    texto, adjuntos = _manejar("abrir", {"pagina": "antiguedad"})
    assert "pestana «KPIs»" in texto and adjuntos == []


def test_en_otro_panel_tampoco():
    paneles_jh.activar(USUARIO, "erp", "t")
    try:
        assert _manejar("abrir", {"pagina": "antiguedad"})[1] == []
    finally:
        paneles_jh._activos.clear()


def test_las_ordenes_van_a_la_pagina(en_kpis):
    texto, adjuntos = _manejar("filtrar", {"filtro": "tienda", "valor": "La Vega"})
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "filtrar", "filtro": "tienda", "valor": "La Vega"}}]
    assert "Ultima orden" in texto
    assert _manejar("abrir", {"pagina": "antiguedad"})[1][0]["orden"] == {"accion": "abrir", "pagina": "antiguedad"}
    assert _manejar("quitar_filtros", {})[1][0]["orden"] == {"accion": "quitar_filtros"}
    orden = _manejar("tipo_grafica", {"grafica": "Por tienda", "tipo": "Círculo"})[1][0]["orden"]
    assert orden == {"accion": "tipo_grafica", "grafica": "Por tienda", "tipo": "circulo"}
    assert _manejar("tema", {"tema": "Oscuro"})[1][0]["orden"] == {"accion": "tema", "tema": "oscuro"}
    assert _manejar("fechas", {"desde": "2026-11-01", "hasta": "2026-11-30"})[1][0]["orden"]["hasta"] == "2026-11-30"


def test_ordenes_mal_armadas(en_kpis):
    assert "Las que hay" in _manejar("borrar_todo", {})[0]
    assert "Falta valor" in _manejar("filtrar", {"filtro": "tienda"})[0]
    assert "Ese tipo no existe" in _manejar("tipo_grafica", {"grafica": "x", "tipo": "radar"})[0]
    assert "AAAA-MM-DD" in _manejar("fechas", {"desde": "1/11/2026", "hasta": "2026-11-30"})[0]
    assert "claro" in _manejar("tema", {"tema": "rosado"})[0]
    assert _manejar("filtrar", {"filtro": "tienda"})[1] == []


def test_los_argumentos_largos_se_recortan(en_kpis):
    orden = _manejar("filtrar", {"filtro": "vendedor" * 50, "valor": "x" * 9000})[1][0]["orden"]
    assert len(orden["filtro"]) == 120
    assert len(orden["valor"]) == 8000


def test_varias_opciones_en_un_filtro(en_kpis):
    valor = lambda v: _manejar("filtrar", {"filtro": "vendedor", "valor": v})[1][0]["orden"]["valor"]
    todos = " | ".join(f"VENDEDOR NUMERO {i} DE JH" for i in range(169))
    assert valor(todos) == todos, "las 169 opciones llegan enteras"
    assert valor(["Ana Perez", " Luis Gomez "]) == "Ana Perez | Luis Gomez"
    assert valor("todos menos Ana Perez") == "todos menos Ana Perez"
    assert _manejar("filtrar", {"filtro": "top", "valor": 3})[1][0]["orden"]["valor"] == "3"
    assert "Falta valor" in _manejar("filtrar", {"filtro": "vendedor", "valor": []})[0]
    assert "VARIAS" in paneles_jh.instruccion("kpis", USUARIO)



def test_tipos_nuevos_del_layout_de_power_bi(en_kpis):
    for dicho, tipo in (("columnas al 100 %", "cien"), ("Mapa de árbol", "mapa"), ("medidor", "medidor"),
                        ("columnas apiladas", "columnasapiladas"), ("combo", "combo"), ("dona", "circulo")):
        assert _manejar("tipo_grafica", {"grafica": "x", "tipo": dicho})[1][0]["orden"]["tipo"] == tipo, dicho
    assert "no existe" in _manejar("tipo_grafica", {"grafica": "x", "tipo": "radar"})[0]
