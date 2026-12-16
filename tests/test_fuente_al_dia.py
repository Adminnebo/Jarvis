"""Jarvis (sobre todo por voz) consultaba productos en la Base JH, que se quedo atras:
el 8227 salia a 13.86 cuando la Nueva Data JH dice 15.16."""

import pytest

from backend import fuentes, herramientas, puente_camila


@pytest.fixture
def bases(monkeypatch):
    monkeypatch.setenv("JARVIS_FUENTE_CATALOGO", "base")
    monkeypatch.setenv("JARVIS_FUENTE_PRECIOS", "nueva")
    llamadas = []

    def leer(sql, limite, principal, respaldo):
        llamadas.append(("puente", principal, sql))
        return [{"costo": 15.16}], "gemelo"

    def consultar(fuente, sql, limite=100, **_):
        llamadas.append(("directo", fuente, sql))
        return [{"costo": 13.86}]

    monkeypatch.setattr(puente_camila, "leer", leer)
    monkeypatch.setattr(fuentes, "consultar", consultar)
    return llamadas


@pytest.mark.parametrize("sql", [
    "SELECT TOP 1 Descripcion, costo FROM List_ProductosIA WHERE Codigo = '8227'",
    "select costo from dbo.list_productosia where codigo='8227'",
    "SELECT TOP 3 Costo FROM dbo.[List_ComprasIA] WHERE Codigo='8227' ORDER BY Fecha DESC",
    "SELECT * FROM List_OrdenComprasIA",
])
def test_productos_y_compras_de_la_base_jh_van_a_la_nueva_data(bases, sql):
    assert "15.16" in herramientas.consultar_fuente("base", sql)
    assert bases == [("puente", "nueva", sql)]


@pytest.mark.parametrize("fuente, sql", [
    ("base", "SELECT costo FROM List_ProductosIA_Supletodo WHERE Codigo='8227'"),
    ("base", "SELECT costo FROM dCotizacionesWebIA WHERE codigo='8227'"),
    ("nueva", "SELECT costo FROM List_ProductosIA WHERE Codigo='8227'"),
    ("kpis", "SELECT costo FROM List_ProductosIA WHERE Codigo='8227'"),
])
def test_lo_demas_va_a_la_fuente_que_se_pidio(bases, fuente, sql):
    assert "13.86" in herramientas.consultar_fuente(fuente, sql)
    assert bases == [("directo", fuente, sql)]


def test_sin_fuente_de_precios_no_se_redirige(bases, monkeypatch):
    monkeypatch.delenv("JARVIS_FUENTE_PRECIOS")
    sql = "SELECT costo FROM List_ProductosIA WHERE Codigo='8227'"
    herramientas.consultar_fuente("base", sql)
    assert bases == [("directo", "base", sql)]


def test_buscar_productos_va_a_la_nueva_data_y_si_no_trae_a_la_base(monkeypatch):
    monkeypatch.setenv("JARVIS_FUENTE_CATALOGO", "base")
    monkeypatch.setenv("JARVIS_FUENTE_PRECIOS", "nueva")
    vistas = []
    datos = {"nueva": [{"Codigo": "8227", "costo": 15.16}], "base": [{"Codigo": "9999", "costo": 1}]}

    def buscar(fuente, tabla, texto, limite=8):
        vistas.append(fuente)
        if fuente == "nueva" and texto == "falla":
            raise RuntimeError("caido")
        return datos[fuente] if texto != "nada" or fuente == "base" else []

    monkeypatch.setattr(fuentes, "buscar_en_tabla", buscar)
    assert "15.16" in herramientas.buscar_en_fuente("base", "List_ProductosIA", "miguelez")
    assert vistas == ["nueva"]
    vistas.clear()
    assert "9999" in herramientas.buscar_en_fuente("base", "List_ProductosIA", "nada")
    assert vistas == ["nueva", "base"]
    vistas.clear()
    assert "9999" in herramientas.buscar_en_fuente("base", "List_ProductosIA", "falla")
    assert vistas == ["nueva", "base"]
    vistas.clear()
    herramientas.buscar_en_fuente("base", "Clientes", "jorge")
    assert vistas == ["base"]
