"""Copia del catalogo del gemelo para los minutos en que se recarga (copia_camila.py)."""

import threading
import time
from decimal import Decimal

import pytest

from backend import copia_camila, fuentes, puente_camila

GEMELO, BASE = puente_camila.FUENTE_POR_DEFECTO, puente_camila.RESPALDO_POR_DEFECTO

FILAS = [
    {"Codigo": "308489", "Descripcion": "SUNTREE BREAKER MODULAR 2P 50AMP DC 600V   ", "DescripcionAlterna": None,
     "Marca": "SUNTREE ", "P1": Decimal("1329.55"), "P2": Decimal("1300.10"), "TipoItbis": 18, "Inventario": Decimal("41"),
     "PrioridadOfrecer": None, "Und": "UND "},
    {"Codigo": "3790", "Descripcion": "SV LAMPARA EMERGENCIA PORTATIL 60 LED", "DescripcionAlterna": "luz de emergencia",
     "Marca": "SYLVANIA", "P1": Decimal("1614.55"), "P2": Decimal("1600"), "TipoItbis": 18, "Inventario": Decimal("12"),
     "PrioridadOfrecer": 1, "Und": "UND"},
    {"Codigo": "1", "Descripcion": "CAJA NIÑO AZUL", "DescripcionAlterna": None, "Marca": "GENERICA",
     "P1": Decimal("10"), "P2": Decimal("9"), "TipoItbis": 0, "Inventario": Decimal("0"), "PrioridadOfrecer": 3, "Und": "UND"},
]
DE_LA_IA = """SELECT TOP 100 Codigo, Descripcion, Marca,
ROUND(CASE 'P1' WHEN 'P1' THEN P1 WHEN 'P2' THEN P2 ELSE P1 END * 1, 2) AS PrecioCliente,
ISNULL(NULLIF(TipoItbis, 0), 18) AS TipoItbis, Inventario, RTRIM(Und) AS Und
FROM dbo.List_ProductosIA
WHERE (Descripcion LIKE '%breaker%' OR DescripcionAlterna LIKE '%breaker%') AND Descripcion LIKE '%50amp%'
ORDER BY CASE WHEN PrioridadOfrecer IS NULL THEN 999 ELSE PrioridadOfrecer END"""


@pytest.fixture
def con_copia():
    copia_camila.guardar(FILAS)
    return copia_camila.archivo()


# --------------------------------------------------------------------------
# Traduccion y comparaciones como en SQL Server
# --------------------------------------------------------------------------

def test_traduce_top_isnull_y_suma_de_textos():
    sql = copia_camila.traducir("SELECT TOP 5 ISNULL(Marca, '') + ' - ' + Codigo AS x FROM dbo.List_ProductosIA")
    assert "LIMIT 5" in sql and "COALESCE" in sql and "||" in sql and "+" not in sql


def test_lo_que_no_tiene_traduccion_es_error():
    with pytest.raises(ValueError):
        copia_camila.traducir("SELECT * FROM dbo.List_ProductosIA PIVOT (SUM(P1) FOR Marca IN ([A], [B])) pv")


def test_la_consulta_de_la_ia_da_lo_mismo_que_sql_server(con_copia):
    filas = copia_camila.consultar(DE_LA_IA, 100)
    assert filas == [{"Codigo": "308489", "Descripcion": "SUNTREE BREAKER MODULAR 2P 50AMP DC 600V",
                      "Marca": "SUNTREE", "PrecioCliente": 1329.55, "TipoItbis": 18, "Inventario": 41.0, "Und": "UND"}]


def test_compara_sin_mayusculas_ni_espacios_del_final(con_copia):
    assert [f["Codigo"] for f in copia_camila.consultar(
        "SELECT Codigo FROM List_ProductosIA WHERE Marca = 'suntree'", 10)] == ["308489"]
    assert [f["Codigo"] for f in copia_camila.consultar(
        "SELECT Codigo FROM dbo.[List_ProductosIA] WHERE Descripcion LIKE '%niño%'", 10)] == ["1"]
    assert [f["Codigo"] for f in copia_camila.consultar(
        "SELECT Codigo FROM dbo.List_ProductosIA WHERE Codigo LIKE '[0-9][0-9][0-9][0-9]'", 10)] == ["3790"]
    assert copia_camila.consultar(
        "SELECT Codigo FROM dbo.List_ProductosIA WHERE Descripcion LIKE '%' + 'LAMPARA' + '%'", 10)[0]["Codigo"] == "3790"


def test_ordena_y_compara_como_en_espanol(con_copia):
    filas = [dict(FILAS[0], Codigo=str(i), Dpto=d) for i, d in enumerate(["BARRA", "BAÑOS", "BANCO", "bañera"])]
    copia_camila.guardar(filas)
    orden = copia_camila.consultar("SELECT LTRIM(RTRIM(Dpto)) AS d FROM dbo.List_ProductosIA ORDER BY d", 10)
    assert [f["d"] for f in orden] == ["BANCO", "bañera", "BAÑOS", "BARRA"]       # la ñ despues de la n
    assert [f["Codigo"] for f in copia_camila.consultar(
        "SELECT Codigo FROM dbo.List_ProductosIA WHERE Dpto = 'baños'", 10)] == ["1"]


def test_palabras_con_peso_en_values_como_las_arma_la_ia(con_copia):
    sql = """WITH kw(item, k, peso) AS (SELECT * FROM (VALUES (1,'breaker',20),(1,'50amp',6),(2,'lampara',20)) v(item, k, peso))
    SELECT kw.item, p.Codigo, SUM(kw.peso) AS Score FROM kw
    JOIN dbo.List_ProductosIA p ON p.Descripcion LIKE '%' + kw.k + '%' OR p.DescripcionAlterna LIKE '%' + kw.k + '%'
    GROUP BY kw.item, p.Codigo ORDER BY kw.item, Score DESC"""
    assert [(f["item"], f["Codigo"], f["Score"]) for f in copia_camila.consultar(sql, 10)] == [
        (1, "308489", 26), (2, "3790", 20)]


def test_respeta_el_limite(con_copia):
    assert len(copia_camila.consultar("SELECT * FROM dbo.List_ProductosIA", 2)) == 2


# --------------------------------------------------------------------------
# Tomar la copia
# --------------------------------------------------------------------------

def _gemelo_falso(monkeypatch, filas, conteo):
    def falsa(id_fuente, sql, limite=200, parametros=None, esperas=None):
        return [{"n": conteo}] if "COUNT(*)" in sql else list(filas)
    monkeypatch.setattr(fuentes, "consultar", falsa)


def test_renovar_guarda_si_esta_completo_y_no_cambio(monkeypatch):
    _gemelo_falso(monkeypatch, FILAS, len(FILAS))
    assert copia_camila.renovar(GEMELO, minimo=3) is True
    assert copia_camila.vigente() and copia_camila.estado()["copiaFilas"] == 3


def test_renovar_descarta_si_cambio_mientras_bajaba_o_esta_corta(monkeypatch):
    _gemelo_falso(monkeypatch, FILAS, 2500)          # empezo a recargarse a mitad
    assert copia_camila.renovar(GEMELO, minimo=3) is False
    _gemelo_falso(monkeypatch, FILAS[:2], 2)          # menos que el minimo
    assert copia_camila.renovar(GEMELO, minimo=3) is False
    assert not copia_camila.vigente()


def test_renovar_si_toca_en_un_hilo_y_no_dentro_de_la_franja(monkeypatch):
    _gemelo_falso(monkeypatch, FILAS, len(FILAS))
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: True)
    copia_camila.renovar_si_toca(GEMELO, 3)
    assert not any(h.name == "copia-camila" for h in threading.enumerate())
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: False)
    copia_camila.renovar_si_toca(GEMELO, 3)
    for h in threading.enumerate():
        if h.name == "copia-camila":
            h.join(5)
    assert copia_camila.vigente()


def test_una_copia_vieja_no_se_usa():
    copia_camila.guardar(FILAS, cuando=time.time() - copia_camila.MAXIMA_EDAD - 1)
    assert not copia_camila.vigente()


@pytest.mark.parametrize("texto, minuto, dentro", [
    ("10-20", 9, False), ("10-20", 10, True), ("10-20", 19, True), ("10-20", 20, False), ("no", 15, False)])
def test_la_franja(monkeypatch, texto, minuto, dentro):
    monkeypatch.setenv("JARVIS_CAMILA_VENTANA", texto)
    ahora = time.mktime((2026, 12, 7, 12, minuto, 30, 0, 0, -1))
    assert copia_camila.en_ventana(ahora) is dentro


# --------------------------------------------------------------------------
# El puente con la copia
# --------------------------------------------------------------------------

@pytest.fixture
def bases(monkeypatch):
    puente_camila.reiniciar()
    estado = {"productos": {"gemelo": 13925, "base": 13925}, "pedidas": []}

    def falsa(id_fuente, sql, limite=200, parametros=None, esperas=None):
        cual = "gemelo" if id_fuente == GEMELO else "base"
        if sql == puente_camila.CONTEO:
            return [{"n": estado["productos"][cual]}]
        estado["pedidas"].append(cual)
        return [{"Codigo": "308489", "de": cual}]

    monkeypatch.setattr(fuentes, "consultar", falsa)
    monkeypatch.setattr(copia_camila, "renovar_si_toca", lambda *a: None)
    yield estado
    puente_camila.reiniciar()


PRODUCTO = "SELECT Codigo, P1 FROM dbo.List_ProductosIA WHERE Codigo = '308489'"


def test_en_la_franja_contesta_la_copia_sin_tocar_el_gemelo(bases, con_copia, monkeypatch):
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: True)
    filas, origen = puente_camila.consultar(PRODUCTO)
    assert origen == "copia" and filas == [{"Codigo": "308489", "P1": 1329.55}]
    assert bases["pedidas"] == []
    assert puente_camila.estado()["cuentas"]["copia"] == 1


def test_en_la_franja_lo_que_no_es_de_productos_sigue_normal(bases, con_copia, monkeypatch):
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: True)
    _, origen = puente_camila.consultar("SELECT TOP 1 codigo FROM dbo.List_ClientesIA WHERE rnc = '1'")
    assert origen == "gemelo"


def test_gemelo_recargando_fuera_de_la_franja_contesta_la_copia(bases, con_copia, monkeypatch):
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: False)
    bases["productos"]["gemelo"] = 2648
    assert puente_camila.consultar(PRODUCTO)[1] == "copia"


def test_sin_copia_o_sin_traduccion_va_a_la_base(bases, monkeypatch):
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: False)
    bases["productos"]["gemelo"] = 2648
    assert puente_camila.consultar(PRODUCTO)[1] == "respaldo"          # no hay copia todavia
    copia_camila.guardar(FILAS)
    sql = "SELECT * FROM dbo.List_ProductosIA PIVOT (SUM(P1) FOR Marca IN ([A], [B])) pv"
    assert puente_camila.consultar(sql)[1] == "respaldo"
    assert "no se puede traducir" in puente_camila.estado()["copia"]["ultimoError"]["detalle"]
    assert puente_camila.estado()["ultimoProblema"]["tipo"] == "Incompleto"


def test_en_la_franja_si_la_copia_no_trae_nada_sigue_el_camino_normal(bases, con_copia, monkeypatch):
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: True)
    nuevo = "SELECT Codigo FROM dbo.List_ProductosIA WHERE Codigo = 'nuevo'"
    assert puente_camila.consultar(nuevo)[1] == "gemelo"              # el gemelo esta completo
    bases["productos"]["gemelo"] = 2648
    puente_camila.reiniciar()                                          # sin el conteo guardado
    assert puente_camila.consultar(nuevo)[1] == "respaldo"            # recargandose: Base JH
    assert bases["pedidas"] == ["gemelo", "base"]


def test_en_la_franja_sin_traduccion_prueba_el_gemelo(bases, con_copia, monkeypatch):
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: True)
    sql = "SELECT * FROM dbo.List_ProductosIA PIVOT (SUM(P1) FOR Marca IN ([A], [B])) pv"
    assert puente_camila.consultar(sql)[1] == "gemelo"


def test_con_el_gemelo_bien_se_pide_renovar_la_copia(monkeypatch, bases):
    pedidos = []
    monkeypatch.setattr(copia_camila, "renovar_si_toca", lambda principal, minimo: pedidos.append(minimo))
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: False)
    assert puente_camila.consultar(PRODUCTO)[1] == "gemelo"
    assert pedidos == [int(13925 * puente_camila.MINIMO)]
