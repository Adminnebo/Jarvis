"""crear_grafica con una consulta: las cifras salen de la consulta, nunca del modelo."""

from datetime import date
from decimal import Decimal

import pytest

from backend import herramientas, kpis_pantalla, kpis_tablas, powerbi


def _armar(filas, **k):
    return kpis_tablas.armar(filas, titulo="T", sub="S", **k)


def test_un_reparto_lleva_nombre_y_numeros():
    r = _armar([{"vendedor": "ANA", "monto": Decimal("10.5"), "n": 2}, {"vendedor": "LUIS", "monto": None, "n": 3}],
               columnas="Monto", formato="monto")
    t = r["tabla"]
    assert r["columnas"] == "monto" and [c["formato"] for c in t["columnas"]] == ["texto", "monto", "monto"]
    assert t["filas"] == [{"_k": "ANA", "monto": 10.5, "n": 2.0}, {"_k": "LUIS", "monto": None, "n": 3.0}]


def test_los_meses_son_fechas_y_van_en_orden():
    for filas in ([{"mes": "2026-11", "v": 2}, {"mes": "2026-10", "v": 1}],
                  [{"anio": 2026, "mes": 11, "v": 2}, {"anio": 2026, "mes": 10, "v": 1}],
                  [{"f": date(2026, 11, 1), "v": 2}, {"f": date(2026, 10, 1), "v": 1}]):
        t = _armar(filas)["tabla"]
        assert t["porMes"] and t["columnas"][0]["formato"] == "fecha"
        assert [(f["_k"], f["v"]) for f in t["filas"]] == [("2026-10-01", 1.0), ("2026-11-01", 2.0)]


def test_una_linea_por_cada_serie():
    filas = [{"mes": m, "marca": x, "v": v} for m, x, v in
             (("2026-10", "A", 1), ("2026-10", "B", 9), ("2026-11", "A", 3))]
    for serie in ("marca", ""):   # sin decirlo tambien: hay varias filas por fecha
        r = _armar(filas, serie=serie)
        assert r["columnas"] == "B | A" and r["titulo"] == "v por marca"
        assert r["tabla"]["filas"] == [{"_k": "2026-10-01", "B": 9.0, "A": 1.0}, {"_k": "2026-11-01", "B": None, "A": 3.0}]


def test_porcentajes_en_fraccion_y_sin_sumarse():
    assert _armar([{"x": "A", "m": 24.5}, {"x": "B", "m": 0}], formato="pct")["tabla"]["filas"][0]["m"] == 0.245
    assert _armar([{"x": "A", "m": 0.245}], formato="pct")["tabla"]["filas"][0]["m"] == 0.245
    repetida = [{"mes": "2026-10", "x": "A", "m": 0.2}] * 2
    assert "no se puede sumar" in _armar(repetida, formato="pct")


def test_lo_que_no_se_puede_graficar_se_explica():
    assert "no trajo filas" in _armar([])
    assert "numeros" in _armar([{"a": "x"}])
    assert "una sola cifra" in _armar([{"total": 5}])
    assert "«costo»" in _armar([{"a": "x", "v": 1}], columnas="costo")
    assert "varias filas por fecha" in _armar([{"f": "2026-10-01", "v": 1}, {"f": "2026-10-01", "v": 2}])


@pytest.fixture
def en_kpis(monkeypatch):
    monkeypatch.setattr(kpis_pantalla, "en_la_pantalla", lambda usuario: True)


def test_el_grafico_de_una_consulta_de_power_bi(en_kpis, monkeypatch):
    dax = []
    monkeypatch.setattr(powerbi, "dax", lambda cual, q: (dax.append((cual, q)), [
        {"Hist_VentasVendedorMarcas[MARCA]": "ACME", "[Facturado]": 100.0, "[Ganancia bruta]": 25.0, "[Margen bruto]": 0.25}])[1])
    r = kpis_pantalla.manejar("u", "crear_grafica", {
        "consulta": "ventas_por_marca", "columnas": "ganancia", "top": 10, "tipo": "columnas",
        "desde": "2026-11-01", "hasta": "2026-11-30", "medida": "x"})
    orden = r.adjuntos[0]["orden"]
    assert orden["accion"] == "crear_grafica" and orden["columnas"] == "Ganancia bruta" and orden["top"] == "10"
    assert "medida" not in orden and "consulta" not in orden
    assert orden["tabla"]["filas"] == [{"_k": "ACME", "Facturado": 100.0, "Ganancia bruta": 25.0, "Margen bruto": 0.25}]
    assert [c["formato"] for c in orden["tabla"]["columnas"]] == ["texto", "monto", "monto", "pct"]
    assert dax[0][0] == "marcas" and "TOPN(500," in dax[0][1] and "DATE(2026,11,1)" in dax[0][1]


def test_el_grafico_de_una_fuente_pasa_por_los_mismos_candados(en_kpis, monkeypatch):
    pedido = {"fuente": "f1", "sql": "select x, n from t"}
    monkeypatch.setattr(herramientas, "_cerrada_para_jarvis", lambda f: "Error: apagada")
    assert kpis_pantalla.manejar("u", "crear_grafica", pedido) == "Error: apagada"
    monkeypatch.setattr(herramientas, "_cerrada_para_jarvis", lambda f: None)
    from backend import fuentes
    monkeypatch.setattr(fuentes, "consultar", lambda f, sql, limite: [{"x": "A", "n": 3}])
    monkeypatch.setattr(fuentes, "obtener", lambda f: {"nombre": "Base"})
    orden = kpis_pantalla.manejar("u", "crear_grafica", pedido).adjuntos[0]["orden"]
    assert orden["tabla"]["sub"] == "Consulta de Jarvis · Base" and orden["tabla"]["filas"] == [{"_k": "A", "n": 3.0}]


def test_las_instrucciones_piden_la_consulta_y_no_las_cifras():
    texto = kpis_pantalla.instruccion()
    assert "nunca\n     las cifras" in texto and "marcas_rentabilidad" in texto


def test_una_tendencia_dice_que_es():
    r = _armar([{"mes": "2026-10", "Costo": 1}, {"mes": "2026-11", "Costo": 2}])
    assert r["titulo"] == "Costo por mes"


def test_un_filtro_aparte_no_se_pierde(en_kpis, monkeypatch):
    orden = kpis_pantalla.manejar("u", "crear_grafica", {"medida": "margen_marca", "filtros": {"marca": "Acme"}})
    assert orden.adjuntos[0]["orden"]["marca"] == "Acme"
    dax = []
    monkeypatch.setattr(powerbi, "_marcas", (9e12, ["ACME", "BETA"]))
    monkeypatch.setattr(powerbi, "dax", lambda cual, q: (dax.append(q), [{"[Mes]": "2026-10", "[Costo]": 1.0},
                                                                         {"[Mes]": "2026-11", "[Costo]": 2.0}])[1])
    r = kpis_pantalla.manejar("u", "crear_grafica", {"consulta": "ventas_por_marca", "parametros": {"agrupar": "mes"},
                                                     "filtros": {"marca": "acme"}, "orden": "ganancia"})
    assert '{"ACME"}' in dax[0] and r.adjuntos[0]["orden"]["titulo"] == "Costo por mes"
