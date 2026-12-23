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


def test_dibujar_encima_de_la_pagina(en_kpis):
    dibujar = lambda a: _manejar("dibujar", a)
    texto, adjuntos = dibujar({"dibujos": [{"forma": "Círculo", "en": "CUENTAS POR PAGAR (RD$)", "color": "Rojo", "raro": 1},
                                           {"forma": "flecha", "en": "Por tienda", "parte": "La Vega", "texto": "Mira"}]})
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "dibujar", "dibujos": [
        {"forma": "circulo", "color": "rojo", "en": "CUENTAS POR PAGAR (RD$)"},
        {"forma": "flecha", "en": "Por tienda", "parte": "La Vega", "texto": "Mira"}]}}]
    assert "Ultima orden" in texto
    uno = dibujar({"forma": "encerrar", "en": "x", "color": "blanco"})[1][0]["orden"]["dibujos"]
    assert uno == [{"forma": "circulo", "color": "tinta", "en": "x"}], "uno suelto, con alias"


def test_dibujar_en_la_pizarra(en_kpis):
    d = _manejar("dibujar", {"dibujos": [{"forma": "caja", "texto": "Venta", "x": "10%", "y": 20, "w": 0},
                                         {"forma": "flecha", "desde": [10, 20], "hasta": "Cobro"},
                                         {"forma": "trazo", "puntos": [[1, 2], [3, 4]]}]})[1][0]["orden"]["dibujos"]
    assert d[0] == {"forma": "rectangulo", "texto": "Venta", "x": 10.0, "y": 20.0, "w": 0.0}
    assert d[1] == {"forma": "flecha", "desde": "10,20", "hasta": "Cobro"}
    assert d[2]["puntos"] == "1,2 3,4"
    assert _manejar("pizarra", {"estado": "Abrir"})[1][0]["orden"] == {"accion": "pizarra", "estado": "abrir"}
    assert _manejar("herramienta", {"herramienta": "Lápiz", "color": "rojo"})[1][0]["orden"] == {
        "accion": "herramienta", "herramienta": "lapiz", "color": "rojo"}
    assert _manejar("borrar_dibujo", {"cual": "todo"})[1][0]["orden"] == {"accion": "borrar_dibujo", "cual": "todo"}


def test_dibujos_mal_armados(en_kpis):
    for argumentos, dice in (({}, "Falta dibujos"), ({"dibujos": []}, "Falta dibujos"), ({"dibujos": ["x"]}, "Falta dibujos"),
                             ({"forma": "estrella"}, "forma no existe"), ({"forma": "circulo", "color": "rosado"}, "color no existe"),
                             ({"forma": "texto", "x": "izquierda"}, "como numero"), ({"forma": "texto", "x": "nan"}, "como numero"),
                             ({"dibujos": [{"forma": "circulo"}] * 41}, "demasiados")):
        texto, adjuntos = _manejar("dibujar", argumentos)
        assert dice in texto and adjuntos == [], argumentos
    assert "Falta cual" in _manejar("borrar_dibujo", {})[0]
    assert "La pizarra se puede" in _manejar("pizarra", {"estado": "romper"})[0]
    assert "herramienta no existe" in _manejar("herramienta", {"herramienta": "sierra"})[0]
    assert "DIBUJAS" in paneles_jh.instruccion("kpis", USUARIO)


def test_los_argumentos_tambien_valen_como_objeto(en_kpis):
    # 2026-12-23: la voz manda el objeto ya armado y la orden se perdia («the JSON object must be str...»).
    _, adjuntos = herramientas.ejecutar_completo(
        "manejar_kpis", json.dumps({"accion": "abrir", "argumentos": {"pagina": "ranking"}}), USUARIO)
    assert adjuntos[0]["orden"] == {"accion": "abrir", "pagina": "ranking"}


def test_fechas_sin_final_van_hasta_hoy(en_kpis):
    for hasta in ({}, {"hasta": ""}, {"hasta": None}):
        orden = _manejar("fechas", {"desde": "2026-01-01", **hasta})[1][0]["orden"]
        assert orden["desde"] == "2026-01-01" and len(orden["hasta"]) == 10 and orden["hasta"] >= "2026-12-23"
    assert "Falta desde" in _manejar("fechas", {"hasta": "2026-11-30"})[0]


def test_en_kpis_sus_reglas_van_primero_y_una_sola_vez(en_kpis):
    from backend import acceso, cerebro

    usuario = acceso.Usuario(USUARIO, "Ed", "admin")
    bloque = paneles_jh.instruccion("kpis", USUARIO)
    texto = cerebro.instrucciones(usuario, "Algo mas.\n\n" + bloque + "\n\nPANTALLA: ranking")
    assert texto.count("HAZ LO QUE TE PIDEN, DE UNA") == 1
    assert texto.index("HAZ LO QUE TE PIDEN, DE UNA") < texto.index("AL GRANO")
    assert "Algo mas." in texto and "PANTALLA: ranking" in texto
    paneles_jh._activos.clear()
    assert "HAZ LO QUE TE PIDEN, DE UNA" not in cerebro.instrucciones(usuario)


def test_pantalla_completa_en_grande_y_volver(en_kpis):
    orden = lambda a, x: _manejar(a, x)[1][0]["orden"]
    assert orden("ampliar", {"grafica": "Cobros"}) == {"accion": "ampliar", "grafica": "Cobros"}
    assert orden("volver", {}) == {"accion": "volver"}
    for dicho, estado in ((None, "poner"), ("Poner", "poner"), (True, "poner"), ("sí", "poner"), ("salir", "quitar"), (False, "quitar")):
        assert orden("pantalla_completa", {} if dicho is None else {"estado": dicho})["estado"] == estado, dicho
    assert "poner o quitar" in _manejar("pantalla_completa", {"estado": "romper"})[0]
    assert "Falta grafica" in _manejar("ampliar", {})[0]


def test_crear_un_grafico_nuevo(en_kpis):
    orden = lambda x: _manejar("crear_grafica", x)[1][0]["orden"]
    assert orden({"medida": ["facturado", "cobrado"], "por": "mes", "desde": "2026-10-01", "hasta": "2026-11-30", "raro": 1}) == {
        "accion": "crear_grafica", "medida": "facturado | cobrado", "por": "mes", "desde": "2026-10-01", "hasta": "2026-11-30"}
    assert orden({"de": "PEDIDOS MTD", "top": 5, "tipo": "dona", "orden": "Mayor"}) == {
        "accion": "crear_grafica", "de": "PEDIDOS MTD", "top": "5", "tipo": "circulo"}
    sin_final = orden({"medida": "facturado", "serie": "vendedor", "top": "3", "orden": "menos", "desde": "2026-10-01", "hasta": None})
    assert sin_final["hasta"] >= "2026-12-23" and sin_final["orden"] == "menor" and sin_final["top"] == "3"
    todos = " | ".join(f"VENDEDOR NUMERO {i} DE JH" for i in range(169))
    assert orden({"medida": "facturado", "vendedor": todos})["vendedor"] == todos


def test_graficos_nuevos_mal_armados(en_kpis):
    for argumentos, dice in (({}, "Falta medida"), ({"medida": "facturado", "desde": "octubre"}, "AAAA-MM-DD"),
                             ({"medida": "facturado", "top": "todos"}, "«top»"), ({"medida": "facturado", "top": 0.5}, "«top»"),
                             ({"medida": "facturado", "top": "inf"}, "«top»"), ({"medida": "facturado", "tipo": "radar"}, "tipo no existe"),
                             ({"medida": "facturado", "orden": "raro"}, "«orden»")):
        texto, adjuntos = _manejar("crear_grafica", argumentos)
        assert dice in texto and adjuntos == [], argumentos
    assert "crear_grafica" in paneles_jh.instruccion("kpis", USUARIO)


def test_recorrer_mes_a_mes(en_kpis):
    orden = lambda x: _manejar("recorrer", x)[1][0]["orden"]
    assert orden({}) == {"accion": "recorrer", "por": "mes"}
    assert orden({"por": "Año", "desde": "2024-01-01", "segundos": 3, "grafica": "Cobros"}) == {
        "accion": "recorrer", "por": "año", "grafica": "Cobros", "desde": "2024-01-01", "segundos": "3"}
    assert orden({"por": "ano"})["por"] == "año"
    for dicho, estado in (("pausa", "pausar"), ("Continuar", "seguir"), ("detener", "parar"), ("siguiente", "siguiente")):
        assert orden({"estado": dicho}) == {"accion": "recorrer", "estado": estado}
    for argumentos, dice in (({"por": "siglo"}, "por mes"), ({"desde": "enero"}, "AAAA-MM-DD"), ({"segundos": 90}, "de 1 a 30"),
                             ({"segundos": "nan"}, "de 1 a 30"), ({"estado": "bailar"}, "se puede empezar")):
        texto, adjuntos = _manejar("recorrer", argumentos)
        assert dice in texto and adjuntos == [], argumentos


def test_las_instrucciones_de_antes_siguen_todas(en_kpis):
    # 2026-12-23: lo nuevo se agrega, no reemplaza. Estas son las acciones y reglas que ya funcionaban.
    texto = paneles_jh.instruccion("kpis", USUARIO)
    for regla in ("HAZ LO QUE TE PIDEN, DE UNA", "Cada una se suma a lo que ya esta puesto", "Si falta un detalle, no lo preguntes",
                  "- abrir {pagina}", "- filtrar {filtro, valor}", "todos menos A | B", "- fechas {desde, hasta}", "- quitar_filtros {}",
                  "- tipo_grafica {grafica, tipo}", "- tema {claro|oscuro}. accesos {}", "- dibujar {dibujos: [...]}", "- pizarra {estado",
                  "- borrar_dibujo {cual}", "- herramienta {herramienta, color}", "creele a eso", "No inventes cifras."):
        assert regla in texto, regla
    for accion in kpis_pantalla.ACCIONES:
        assert accion in texto, accion
