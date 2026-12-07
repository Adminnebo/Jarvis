"""Puente de Camila: los bots de JH en n8n leen productos de Nueva Data JH por aqui,
con la Base JH de respaldo si el gemelo falla."""

import pytest
from decimal import Decimal
from fastapi.testclient import TestClient

from backend import fuentes, puente_camila

CLAVE = "clave-del-n8n-de-camila"
GEMELO, BASE = puente_camila.FUENTE_POR_DEFECTO, puente_camila.RESPALDO_POR_DEFECTO

# Las que corre Camila hoy (copiadas de n8n el 2026-12-07).
DE_LA_IA = """SELECT TOP 100 Codigo, Referencia, Descripcion, Marca,
ROUND(CASE 'P1' WHEN 'P1' THEN P1 WHEN 'P2' THEN P2 WHEN 'P3' THEN P3 WHEN 'P4' THEN P4 WHEN 'P5' THEN P5 WHEN 'P6' THEN P6 WHEN 'P7' THEN P7 ELSE P1 END * 1, 2) AS PrecioCliente,
ISNULL(TipoItbis, 18) AS TipoItbis, Inventario, JHLV, JHSD, JHPO, JHBAPC, PrioridadOfrecer, RTRIM(Und) AS Und
FROM dbo.List_ProductosIA
WHERE Codigo = '310501'
ORDER BY CASE WHEN PrioridadOfrecer IS NULL THEN 999 ELSE PrioridadOfrecer END,
CASE WHEN Descripcion LIKE '%camara%' THEN 1 WHEN DescripcionAlterna LIKE '%camara%' THEN 2 ELSE 3 END"""
GET_PRODUCTO = "SELECT * FROM dbo.List_ProductosIA WHERE Codigo = '310047';"
ITBIS = "SELECT LTRIM(RTRIM(Codigo)) AS Codigo, TipoItbis FROM dbo.List_ProductosIA WHERE Codigo IN ('310047', '309075');"
ITBIS_VACIA = "SELECT CAST(NULL AS VARCHAR(50)) AS Codigo, CAST(NULL AS INT) AS TipoItbis WHERE 1 = 0;"
CLIENTE = ("SELECT TOP 1 codigo, nombre, RTRIM(rnc) AS rnc, ISNULL(NivelPrecio, 'P1') AS NivelPrecio, "
           "ISNULL(NULLIF(factor, 0), 1.0) AS factor FROM dbo.List_ClientesIA WHERE RTRIM(rnc) = '131832334' "
           "AND activo = 1 AND Suspendido = 0;")
TODO = "SELECT * FROM dbo.List_ProductosIA;"
ESTRUCTURA = "-- Estructura actual del catalogo: departamentos Y marcas, en un solo resultado.\n-- Nombres normalizados con TRIM. Umbral minimo de productos para ignorar ruido (mal categorizados).\n-- Ajusta el 3 en los dos HAVING si quieres otro umbral. VERIFICA nombres de columna/tabla.\nSELECT\n    'departamento'              AS tipo,\n    LTRIM(RTRIM(Area))          AS area,\n    LTRIM(RTRIM(Dpto))          AS nombre,\n    COUNT(*)                    AS productos,\n    AVG(CAST(P1 AS FLOAT))      AS precioProm,\n    MIN(CAST(P1 AS FLOAT))      AS precioMin,\n    MAX(CAST(P1 AS FLOAT))      AS precioMax\nFROM dbo.List_ProductosIA\nGROUP BY LTRIM(RTRIM(Area)), LTRIM(RTRIM(Dpto))\nHAVING COUNT(*) >= 3\nUNION ALL\nSELECT\n    'marca'                     AS tipo,\n    ''                          AS area,\n    LTRIM(RTRIM(Marca))         AS nombre,\n    COUNT(*)                    AS productos,\n    AVG(CAST(P1 AS FLOAT))      AS precioProm,\n    MIN(CAST(P1 AS FLOAT))      AS precioMin,\n    MAX(CAST(P1 AS FLOAT))      AS precioMax\nFROM dbo.List_ProductosIA\nWHERE Marca IS NOT NULL AND LTRIM(RTRIM(Marca)) <> ''\nGROUP BY LTRIM(RTRIM(Marca))\nHAVING COUNT(*) >= 3\nORDER BY 1, 3;"
PUNTAJE = "WITH kw(item, k, peso) AS (\n  SELECT * FROM (VALUES\n    ( 1,'alambre',20),( 1,'#12',6),( 1,'rojo',4),( 1,'thhn',2),\n    ( 2,'alambre',20),( 2,'#12',6),( 2,'negro',4),( 2,'thhn',2),\n    ( 3,'toma corriente',20),( 3,'tomacorriente',20),( 3,'doble',3),( 3,'tapa',-15),\n    ( 4,'interruptor',20),( 4,'sencillo',6),( 4,'simple',6),( 4,'tapa',-15),\n    ( 5,'interruptor',20),( 5,'doble',6),( 5,'tapa',-15),\n    ( 6,'breaker',20),( 6,'8a',6),( 6,'8 amp',6),( 6,'guarda motor',-15),\n    ( 7,'tape',20),( 7,'3m',4),( 7,'negro',2),\n    ( 8,'rejilla',20),( 8,'desagu',8),( 8,'piscina',-15),\n    ( 9,'cera',20),( 9,'inodoro',8),\n    (10,'zocalo',20),(10,'bombillo',4),(10,'e27',2)\n  ) v(item, k, peso)\n),\nscored AS (\n  SELECT\n    kw.item,\n    p.Codigo, p.Referencia, p.Descripcion, p.Marca,\n    ROUND(CASE 'P1'\n      WHEN 'P1' THEN p.P1 WHEN 'P2' THEN p.P2 WHEN 'P3' THEN p.P3\n      WHEN 'P4' THEN p.P4 WHEN 'P5' THEN p.P5 WHEN 'P6' THEN p.P6\n      WHEN 'P7' THEN p.P7 ELSE p.P1\n    END * 1, 2) AS PrecioCliente,\n    ISNULL(NULLIF(p.TipoItbis, 0), 18) AS TipoItbis,\n    p.Inventario, p.JHLV, p.JHSD, p.JHPO, p.JHBAPC, p.PrioridadOfrecer,\n    RTRIM(p.Und) AS Und,\n    SUM(CASE WHEN kw.peso > 0 THEN 1 ELSE 0 END) AS Coincidencias,\n    SUM(kw.peso) AS Score\n  FROM kw\n  JOIN dbo.List_ProductosIA p\n    ON  p.Descripcion        LIKE '%' + kw.k + '%'\n    OR  p.DescripcionAlterna LIKE '%' + kw.k + '%'\n    OR  p.Referencia         LIKE '%' + kw.k + '%'\n    OR  p.Marca              LIKE '%' + kw.k + '%'\n  GROUP BY\n    kw.item, p.Codigo, p.Referencia, p.Descripcion, p.Marca,\n    p.P1, p.P2, p.P3, p.P4, p.P5, p.P6, p.P7,\n    p.TipoItbis, p.Inventario, p.JHLV, p.JHSD, p.JHPO, p.JHBAPC,\n    p.PrioridadOfrecer, p.Und\n)\nSELECT item, Codigo, Referencia, Descripcion, Marca, PrecioCliente, TipoItbis,\n       Inventario, JHLV, JHSD, JHPO, JHBAPC, PrioridadOfrecer, Und,\n       Coincidencias, Score\nFROM (\n  SELECT *, ROW_NUMBER() OVER (\n    PARTITION BY item\n    ORDER BY Score DESC, Coincidencias DESC,\n             CASE WHEN PrioridadOfrecer IS NULL THEN 999 ELSE PrioridadOfrecer END,\n             PrecioCliente\n  ) AS rn\n  FROM scored\n) t\nWHERE rn <= 5 AND Score >= 20\nORDER BY item, rn;"


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    # La copia del catalogo tiene sus propias pruebas (test_copia_camila.py).
    from backend import copia_camila
    monkeypatch.setattr(copia_camila, "renovar_si_toca", lambda *a: None)
    monkeypatch.setattr(copia_camila, "en_ventana", lambda ahora=None: False)
    puente_camila.reiniciar()
    yield
    puente_camila.reiniciar()


class Falla(Exception):
    pass


@pytest.fixture
def bases(monkeypatch):
    """Las dos bases simuladas. estado["gemelo"] / ["base"]: None (responde) o la excepcion."""
    estado = {"gemelo": None, "base": None, "pedidas": [], "conteos": [],
              "productos": {"gemelo": 13925, "base": 13925}, "filas": {"gemelo": 1, "base": 1},
              "falla_conteo": None}

    def falsa(id_fuente, sql, limite=200, parametros=None, esperas=None):
        fuentes.validar_solo_lectura(sql)
        cual = "gemelo" if id_fuente == GEMELO else "base"
        if sql == puente_camila.CONTEO:
            estado["conteos"].append(cual)
            if cual == "gemelo" and estado["falla_conteo"] is not None:
                raise estado["falla_conteo"]
            return [{"n": estado["productos"][cual]}]
        estado["pedidas"].append({"fuente": id_fuente, "limite": limite, "esperas": esperas})
        if estado[cual] is not None:
            raise estado[cual]
        return [{"Codigo": "310047", "P1": Decimal("125.50"), "de": cual}][:estado["filas"][cual]]

    monkeypatch.setattr(fuentes, "consultar", falsa)
    return estado


# --------------------------------------------------------------------------
# Que se acepta
# --------------------------------------------------------------------------

@pytest.mark.parametrize("sql", [DE_LA_IA, GET_PRODUCTO, ITBIS, ITBIS_VACIA, CLIENTE, TODO, ESTRUCTURA, PUNTAJE,
                                 "SELECT p.Codigo FROM [dbo].[List_ProductosIA] p WITH (NOLOCK)",
                                 "SELECT Codigo FROM List_ProductosIA WHERE Descripcion LIKE '%into%' -- from sys",
                                 "SELECT a.Codigo FROM dbo.List_ProductosIA a JOIN dbo.List_ClientesIA c ON 1 = 0",
                                 "SELECT value FROM STRING_SPLIT('a,b', ',')"])
def test_acepta_las_consultas_de_camila(sql):
    assert puente_camila.validar(sql) == sql.strip()


@pytest.mark.parametrize("sql", [
    "SELECT * FROM dbo.List_OrdenVentasIA",
    "SELECT * FROM iCotizacionesWebIA",
    "SELECT * FROM dbo.List_ProductosIA, dbo.List_OrdenVentasIA",
    "SELECT * FROM dbo.List_ProductosIA WITH (NOLOCK), List_OrdenVentasIA",
    "SELECT * FROM dbo.List_ProductosIA p, (SELECT 1 x) y, List_PreFacturasContadoIA z",
    "SELECT * FROM dbo.List_ProductosIA WHERE Codigo IN (SELECT cliente FROM List_OrdenVentasIA)",
    "SELECT * FROM dbo.List_ProductosIA p CROSS APPLY (SELECT TOP 1 * FROM Hist_FacturasCxCAI) h",
    "SELECT * FROM simJH.dbo.List_ProductosIA",
    "SELECT * FROM otro.List_ProductosIA",
    "SELECT name FROM sys.tables",
    "SELECT * FROM INFORMATION_SCHEMA.COLUMNS",
    "SELECT * INTO dbo.copia FROM dbo.List_ProductosIA",
    "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')",
    "SELECT @@version",
    "SELECT dbo.fnSecreta(1) FROM dbo.List_ProductosIA",
    "SELECT * FROM dbo.fnTabla(1)",
    "SELECT * FROM List_ProductosIA; SELECT * FROM List_OrdenVentasIA",
    "UPDATE List_ProductosIA SET P1 = 0",
    "WITH x AS (SELECT * FROM List_OrdenVentasIA) SELECT * FROM x",
    "",
    None,
    123,
])
def test_rechaza_todo_lo_demas(sql):
    with pytest.raises(ValueError):
        puente_camila.validar(sql)


# --------------------------------------------------------------------------
# Gemelo primero, Base JH de respaldo
# --------------------------------------------------------------------------

def test_lee_del_gemelo_con_esperas_cortas(bases):
    filas, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "gemelo" and filas[0]["de"] == "gemelo"
    assert bases["pedidas"] == [{"fuente": GEMELO, "limite": puente_camila.LIMITE, "esperas": puente_camila.ESPERAS}]


def test_si_el_gemelo_se_cae_responde_la_base_y_no_lo_vuelve_a_probar_un_rato(bases, monkeypatch):
    bases["gemelo"] = Falla("DB-Lib error message 20009, severity 9: Unable to connect: Adaptive Server is unavailable")
    filas, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "respaldo" and filas[0]["de"] == "base"
    assert [p["fuente"] for p in bases["pedidas"]] == [GEMELO, BASE]

    bases["pedidas"].clear()
    _, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "respaldo"
    assert [p["fuente"] for p in bases["pedidas"]] == [BASE], "en pausa ni se intenta el gemelo"
    assert puente_camila.estado()["gemeloEnPausaSegundos"] > 0

    # Pasada la pausa se vuelve a probar el gemelo, y si ya esta, responde el.
    reloj = puente_camila.time.time() + puente_camila.PAUSA + 1
    monkeypatch.setattr(puente_camila.time, "time", lambda: reloj)
    bases["gemelo"] = None
    bases["pedidas"].clear()
    _, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "gemelo"
    cuentas = puente_camila.estado()["cuentas"]
    assert cuentas == {"gemelo": 1, "copia": 0, "respaldo": 2, "fallos": 0}


def test_gemelo_recargando_con_menos_productos_responde_la_base(bases, monkeypatch):
    bases["productos"]["gemelo"] = 7411
    filas, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "respaldo" and filas[0]["de"] == "base"
    assert [p["fuente"] for p in bases["pedidas"]] == [BASE], "ni se le pregunta al gemelo"
    e = puente_camila.estado()
    assert e["productos"] == {"gemelo": 7411, "base": 13925, "gemeloCompleto": False}
    assert e["ultimoProblema"]["tipo"] == "Incompleto"

    # El conteo se guarda COMPROBAR segundos: no se cuenta en cada consulta.
    puente_camila.consultar(GET_PRODUCTO)
    assert bases["conteos"] == ["base", "gemelo"]

    # Termina la recarga: pasado COMPROBAR se cuenta otra vez y vuelve el gemelo.
    bases["productos"]["gemelo"] = 13926
    reloj = puente_camila.time.time() + puente_camila.COMPROBAR + 1
    monkeypatch.setattr(puente_camila.time, "time", lambda: reloj)
    _, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "gemelo" and puente_camila.estado()["productos"]["gemeloCompleto"] is True
    assert bases["conteos"] == ["base", "gemelo", "gemelo"], "la Base JH se cuenta cada VIDA_CONTEO_BASE"


def test_unos_pocos_productos_de_diferencia_no_cuentan_como_recarga(bases):
    bases["productos"]["gemelo"] = 13900
    assert puente_camila.consultar(GET_PRODUCTO)[1] == "gemelo"


def test_si_el_gemelo_no_trae_nada_pregunta_a_la_base(bases):
    bases["filas"]["gemelo"] = 0
    filas, origen = puente_camila.consultar(GET_PRODUCTO)
    assert origen == "respaldo" and filas[0]["de"] == "base"
    assert puente_camila.estado()["ultimoProblema"]["tipo"] == "SinFilas"


def test_si_no_esta_en_ninguna_es_vacio_del_gemelo(bases):
    bases["filas"] = {"gemelo": 0, "base": 0}
    assert puente_camila.consultar(GET_PRODUCTO) == ([], "gemelo")
    assert puente_camila.estado()["cuentas"] == {"gemelo": 1, "copia": 0, "respaldo": 0, "fallos": 0}


def test_si_el_conteo_del_gemelo_no_conecta_se_pausa(bases):
    bases["falla_conteo"] = TimeoutError("timed out")
    assert puente_camila.consultar(GET_PRODUCTO)[1] == "respaldo"
    assert [p["fuente"] for p in bases["pedidas"]] == [BASE]
    assert puente_camila.estado()["gemeloEnPausaSegundos"] > 0


def test_una_columna_que_no_esta_en_el_gemelo_la_responde_la_base_sin_pausa(bases):
    bases["gemelo"] = Falla("(207, b\"Invalid column name 'NumWhatsapp'.DB-Lib error message 20018, severity 16\")")
    _, origen = puente_camila.consultar("SELECT NumWhatsapp FROM dbo.List_ClientesIA")
    assert origen == "respaldo"
    assert puente_camila.estado()["gemeloEnPausaSegundos"] == 0
    problema = puente_camila.estado()["ultimoProblema"]
    assert problema["donde"] == "gemelo" and problema["conexion"] is False
    assert problema["detalle"] == "Invalid column name 'NumWhatsapp'."


def test_consulta_mal_escrita_en_las_dos_es_consulta_mala(bases):
    error = Falla("(102, b\"Incorrect syntax near 'FORM'.DB-Lib error message 20018, severity 15\")")
    bases["gemelo"] = bases["base"] = error
    with pytest.raises(puente_camila.ConsultaMala, match="Incorrect syntax near 'FORM'"):
        puente_camila.consultar(GET_PRODUCTO)


def test_las_dos_caidas_es_error_de_conexion(bases):
    bases["gemelo"] = bases["base"] = TimeoutError("timed out")
    with pytest.raises(TimeoutError):
        puente_camila.consultar(GET_PRODUCTO)
    assert puente_camila.estado()["cuentas"]["fallos"] == 1


def test_la_fuente_y_el_respaldo_se_cambian_por_variable(bases, monkeypatch):
    monkeypatch.setenv("JARVIS_CAMILA_FUENTE", "otra")
    monkeypatch.setenv("JARVIS_CAMILA_RESPALDO", BASE)
    bases["gemelo"] = Falla("no deberia preguntarse")
    _, origen = puente_camila.consultar(GET_PRODUCTO)
    assert bases["pedidas"][0]["fuente"] == "otra" and origen == "gemelo"


# --------------------------------------------------------------------------
# La ruta
# --------------------------------------------------------------------------

@pytest.fixture
def cliente(monkeypatch, bases):
    monkeypatch.setenv("JARVIS_CAMILA_CLAVE", CLAVE)
    from backend.main import app
    return TestClient(app)


def _pedir(cliente, cuerpo, clave=CLAVE):
    cabeceras = {"Authorization": f"Bearer {clave}"} if clave else {}
    return cliente.post("/api/puente/camila/consulta", json=cuerpo, headers=cabeceras)


def test_sin_variable_la_ruta_no_existe(monkeypatch, bases):
    monkeypatch.delenv("JARVIS_CAMILA_CLAVE", raising=False)
    from backend.main import app
    r = TestClient(app).post("/api/puente/camila/consulta", json={"sql": GET_PRODUCTO},
                             headers={"Authorization": f"Bearer {CLAVE}"})
    assert r.status_code == 404


def test_sin_la_clave_no_entra(cliente):
    assert _pedir(cliente, {"sql": GET_PRODUCTO}, clave=None).status_code == 401
    assert _pedir(cliente, {"sql": GET_PRODUCTO}, clave="otra").status_code == 401
    assert cliente.get("/api/puente/camila/estado").status_code == 401


def test_devuelve_las_filas_como_lista_y_de_donde_salieron(cliente):
    r = _pedir(cliente, {"sql": GET_PRODUCTO})
    assert r.status_code == 200
    assert r.json() == [{"Codigo": "310047", "P1": 125.5, "de": "gemelo"}]
    assert r.headers["X-Origen"] == "gemelo"


def test_consulta_no_permitida_o_mal_escrita_es_400_con_el_motivo(cliente, bases):
    r = _pedir(cliente, {"sql": "SELECT * FROM List_OrdenVentasIA"})
    assert r.status_code == 400 and "List_OrdenVentasIA".lower() in r.json()["error"].lower()
    assert _pedir(cliente, {"otra": 1}).status_code == 400
    bases["gemelo"] = bases["base"] = Falla("(208, b\"Invalid object name 'x'.DB-Lib error message 20018\")")
    r = _pedir(cliente, {"sql": GET_PRODUCTO})
    assert r.status_code == 400 and r.json()["error"] == "Invalid object name 'x'."


def test_sin_ninguna_base_es_502_sin_detalles(cliente, bases):
    bases["gemelo"] = bases["base"] = Falla("DB-Lib error message 20009: Unable to connect: sql5045.site4now.net")
    r = _pedir(cliente, {"sql": GET_PRODUCTO})
    assert r.status_code == 502 and "sql5045" not in r.text


def test_estado_con_la_clave(cliente):
    _pedir(cliente, {"sql": GET_PRODUCTO})
    r = cliente.get("/api/puente/camila/estado", headers={"Authorization": f"Bearer {CLAVE}"})
    assert r.status_code == 200 and r.json()["cuentas"]["gemelo"] == 1


def test_una_consulta_lenta_no_frena_las_demas(cliente, monkeypatch):
    """La consulta corre en un hilo: tres a la vez tardan lo que una, no el triple."""
    import asyncio
    import time

    import httpx
    from backend.main import app

    def lenta(sql):
        time.sleep(0.6)
        return [{"Codigo": "1"}], "gemelo"

    monkeypatch.setattr(puente_camila, "consultar", lenta)

    async def tres():
        transporte = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transporte, base_url="http://prueba") as c:
            return await asyncio.gather(*[
                c.post("/api/puente/camila/consulta", json={"sql": GET_PRODUCTO},
                       headers={"Authorization": f"Bearer {CLAVE}"}) for _ in range(3)])

    inicio = time.time()
    respuestas = asyncio.run(tres())
    assert all(r.status_code == 200 for r in respuestas), [r.status_code for r in respuestas]
    assert time.time() - inicio < 1.5, "se atendieron una detras de otra"
