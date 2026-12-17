"""Cotizaciones de Jarvis guardadas en la Base JH (cotizaciones_jh.py).

Nunca se conecta a nada: la conexion a SQL Server es falsa y guarda el lote y
los parametros que se le mandan.
"""

import json
import re

import pytest
from fastapi.testclient import TestClient

from backend import cotizaciones, cotizaciones_jh, fuentes, herramientas, historial, margen_clientes, mesa
from backend.main import app
from tests.test_cotizaciones import _preparar, catalogo, servicios  # noqa: F401 - fixtures


class _ErrorSQL(Exception):
    pass


class _Cursor:
    def __init__(self, base):
        self.base = base

    def execute(self, sql, parametros=None):
        self.base.lotes.append((sql, parametros))
        if self.base.error:
            raise self.base.error

    def fetchone(self):
        return self.base.devuelve

    def close(self):
        pass


class _BaseFalsa:
    """La Base JH de mentira: guarda cada lote con sus parametros."""

    def __init__(self):
        self.lotes = []
        self.error = None
        self.devuelve = {"nfactura": 1000001, "sec": 50001}
        self.abiertas = []
        self.cerradas = 0

    def cursor(self):
        return _Cursor(self)

    def close(self):
        self.cerradas += 1


@pytest.fixture
def base_jh(monkeypatch):
    base = _BaseFalsa()
    monkeypatch.setattr(fuentes, "obtener",
                        lambda id_fuente: {"id": id_fuente, "tipo": "mssql", "activa": True,
                                           "config": {"host": "h", "base": "b", "usuario": "u",
                                                      "password": "p"}})

    def abrir(config, aislamiento="READ UNCOMMITTED", **extra):
        base.abiertas.append({"aislamiento": aislamiento, **extra})
        return base

    monkeypatch.setattr(fuentes, "abrir_mssql", abrir)
    monkeypatch.setenv("JARVIS_FUENTE_CATALOGO", "656ef47a")
    return base


@pytest.fixture
def encendido(servicios, base_jh, monkeypatch):
    """Interruptor encendido, con jarvis_cotizaciones y el bucket del panel de mentira."""
    monkeypatch.setenv("JARVIS_COTIZ_JH", "encendido")
    servicios["panel"] = []
    servicios["filas"] = []
    monkeypatch.setattr(cotizaciones, "_subir_al_panel",
                        lambda ruta, b: servicios["panel"].append((ruta, b)))

    def filas(params):
        servicios["filas"].append(params)
        return []

    monkeypatch.setattr(cotizaciones, "_filas_emitidas", filas)
    servicios["base"] = base_jh
    return servicios


def _sql(lote, parametros):
    """El lote como lo arma pymssql, para ver que los valores van escapados."""
    from pymssql import _mssql

    return _mssql.substitute_params(lote, parametros).decode()


LINEA = {"codigo": "9681", "descripcion": "KEYARD ALAMBRE THHN #12 ROJO", "unidad": "PIES",
         "cantidad": 100.0, "precio_unitario": 13.0, "TipoItbis": 18.0}
CLIENTE = {"codigo": "6177", "nombre": "FERRETERIA ELIAM MAX EIRL", "rnc": "131832334",
           "direccion": "C/ 1", "email": "f@x.com", "telefono": "8095551234", "ciudad": "La Vega",
           "contacto": ""}


# --- El lote ---

def test_el_lote_lleva_todas_las_columnas_y_la_marca_de_jarvis():
    lote = cotizaciones_jh.lote(3)
    for columna in ("nfactura", "cliente", "clientenombre", "RNC", "Direccion", "Correo",
                    "Contacto", "Telefono", "Ciudad", "resta", "comentarios", "nivel", "vendedor",
                    "confirmada", "usuario", "empresa", "tdocumento", "Fuente", "MontoITBIS",
                    "porItbis", "Descripcion", "Und", "secfact"):
        assert columna in lote
    assert "N'Jarvis'" in lote
    # Los fijos de Camila: nivel 0, vendedor 93, usuario 439, empresa 16, 'f'.
    assert "%(comentarios)s, '', 0, 93," in lote and "1, 0, 1, 439, 16, 0, 'f', '', N'Jarvis'" in lote
    # Una fila de lineas por producto, cada una con su costo en 0.
    assert len(re.findall(r"\(@sec, @n, ", lote)) == 3
    assert "%(l2_codigo)s, %(l2_cantidad)s, 0, %(l2_precio)s" in lote
    # Todo o nada, con el candado del numero adentro de la transaccion.
    assert "SET XACT_ABORT ON" in lote and "BEGIN TRAN" in lote and "COMMIT" in lote
    assert "sp_getapplock" in lote and "@LockOwner = 'Transaction'" in lote
    assert "NOEXEC" not in lote


def test_en_prueba_el_lote_se_compila_sin_ejecutarse():
    lote = cotizaciones_jh.lote(1, prueba=True)
    assert lote.index("SET NOEXEC ON") < lote.index("BEGIN TRAN")
    assert lote.rstrip().endswith("SET NOEXEC OFF;")


def test_el_tope_de_camila_esta_en_el_lote():
    lote = cotizaciones_jh.lote(1)
    assert "ISNULL(Fuente, N'') <> N'Jarvis') >= %(tope_camila)s" in lote
    assert "THROW 50003" in lote
    assert cotizaciones_jh.parametros({}, [], 0)["tope_camila"] == 900_000


def test_los_valores_van_por_parametro_y_escapados():
    cliente = {**CLIENTE, "nombre": "FERRETERIA O'NEIL; DROP TABLE x --"}
    lineas = [
        {**LINEA, "codigo": "4445P", "descripcion": "CABLE 1/2\" D'ORO"},
        {**LINEA, "codigo": "P3390"},
    ]
    filas = cotizaciones_jh.lineas_jh(lineas)
    cab = cotizaciones_jh.cabecera(cliente, cotizaciones.totalizar(
        [cotizaciones.calcular_linea({"Codigo": l["codigo"], "P1": 13.0, "TipoItbis": 18}, 100, "P1", 1)
         for l in lineas]), "Jorge", "P4")
    lote = cotizaciones_jh.lote(len(filas))
    assert "O'NEIL" not in lote and "4445P" not in lote     # nada crudo en el SQL
    sql = _sql(lote, cotizaciones_jh.parametros(cab, filas, 1000001))
    assert "N'FERRETERIA O''NEIL; DROP TABLE x --'" in sql or "'FERRETERIA O''NEIL; DROP TABLE x --'" in sql
    assert "'4445P'" in sql and "'P3390'" in sql
    assert "D''ORO" in sql


def test_los_textos_largos_se_recortan_al_largo_de_la_columna():
    cliente = {**CLIENTE, "nombre": "X" * 300, "direccion": "D" * 300, "rnc": "1" * 30,
               "telefono": "8" * 80}
    cab = cotizaciones_jh.cabecera(cliente, {"total": 1, "itbis": 0}, "P" * 300, "V" * 300)
    assert len(cab["clientenombre"]) == 200 and len(cab["direccion"]) == 200
    assert len(cab["rnc"]) == 20 and len(cab["telefono"]) == 50 and len(cab["contacto"]) <= 100
    assert len(cab["comentarios"]) <= 200
    fila = cotizaciones_jh.lineas_jh([{**LINEA, "descripcion": "Z" * 700, "unidad": "UNIDADES-LARGAS"}])[0]
    assert len(fila["desc"]) == 500 and len(fila["und"]) == 10


def test_un_codigo_que_no_cabe_no_se_recorta_a_otro():
    with pytest.raises(cotizaciones_jh.ErrorJH):
        cotizaciones_jh.lineas_jh([{**LINEA, "codigo": "A" * 16}])


def test_la_linea_va_como_las_de_camila():
    fila = cotizaciones_jh.lineas_jh([{**LINEA, "precio_unitario": 325.0}])[0]
    # MontoITBIS es de una unidad (325 -> 49.58), el bit en 1 y la tasa en porItbis.
    assert fila == {"codigo": "9681", "cantidad": 100.0, "precio": 325.0, "monto": 49.58,
                    "itbis": 1, "tasa": 18.0, "desc": "KEYARD ALAMBRE THHN #12 ROJO", "und": "PIES"}


def test_exento_va_sin_itbis():
    fila = cotizaciones_jh.lineas_jh([{**LINEA, "TipoItbis": 0}])[0]
    assert fila["itbis"] == 0 and fila["tasa"] == 0 and fila["monto"] == 0


def test_cliente_registrado():
    cab = cotizaciones_jh.cabecera(CLIENTE, {"total": 1534.0, "itbis": 234.0}, "Jorge", "a costo")
    assert cab["cliente"] == 6177 and cab["clientenombre"] == "FERRETERIA ELIAM MAX EIRL"
    assert cab["contacto"] == "8095551234"           # sin contacto, el telefono (como Camila)
    assert cab["correo"] == "f@x.com" and cab["ciudad"] == "La Vega"
    assert cab["comentarios"] == "Jarvis · Jorge · a costo"


def test_de_contado_como_camila():
    cliente = {"codigo": "", "nombre": "Juan Perez", "rnc": "", "direccion": "", "email": "",
               "telefono": "", "ciudad": "", "contacto": ""}
    cab = cotizaciones_jh.cabecera(cliente, {"total": 1, "itbis": 0}, "Jorge", "borrador")
    assert cab["cliente"] == 0 and cab["clientenombre"] == "CONTADO"
    assert cab["contacto"] == "Juan Perez"
    # Una de contado traida de Camila ya dice CONTADO: no se pone eso de contacto.
    cab = cotizaciones_jh.cabecera({**cliente, "codigo": "0", "nombre": "CONTADO", "contacto": "Ana"},
                                   {"total": 1, "itbis": 0}, "Jorge", "P1")
    assert cab["clientenombre"] == "CONTADO" and cab["contacto"] == "Ana"


def test_las_lineas_suman_el_total_de_la_cabecera(catalogo):
    _preparar(cliente="6177", productos=json.dumps([
        {"codigo": "9681", "cantidad": 37}, {"codigo": "3790", "cantidad": 3},
        {"codigo": "307089", "cantidad": 11}]))
    borrador = cotizaciones.borrador_de("admin")
    filas = cotizaciones_jh.lineas_jh(borrador.lineas)
    cab = cotizaciones_jh.cabecera(borrador.cliente, borrador.totales, "Jorge", "borrador")
    assert round(sum(f["cantidad"] * f["precio"] for f in filas), 2) == cab["total"]


# --- Interruptor ---

def test_por_defecto_esta_apagado(monkeypatch):
    assert cotizaciones_jh.modo() == "apagado"
    monkeypatch.setenv("JARVIS_COTIZ_JH", "cualquiera")
    assert cotizaciones_jh.modo() == "apagado"


def test_la_lista_de_usuarios_limita_a_quien_se_le_aplica(monkeypatch):
    monkeypatch.setenv("JARVIS_COTIZ_JH", "encendido")
    assert cotizaciones_jh.modo_para("jorge", "Jorge") == "encendido"
    monkeypatch.setenv("JARVIS_COTIZ_JH_USUARIOS", "admin, Ed")
    assert cotizaciones_jh.modo_para("admin") == "encendido"
    assert cotizaciones_jh.modo_para("sb:123", "ed") == "encendido"
    assert cotizaciones_jh.modo_para("jorge", "Jorge") == "apagado"


def test_la_serie_es_configurable_pero_nunca_cerca_de_camila(monkeypatch, base_jh):
    monkeypatch.setenv("JARVIS_COTIZ_JH_BASE", "2000000")
    assert not cotizaciones_jh.es_de_jarvis(2000000) and cotizaciones_jh.es_de_jarvis(2000001)
    monkeypatch.setenv("JARVIS_COTIZ_JH_BASE", "5000")
    with pytest.raises(cotizaciones_jh.ErrorJH, match="al menos 900000"):
        cotizaciones_jh.guardar(CLIENTE, [LINEA], {"total": 1300, "itbis": 198.31}, "J", "b", 0)
    assert base_jh.lotes == []


def test_apagado_todo_sigue_como_antes(servicios, base_jh):
    _preparar(cliente="6177")
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"] == "JV-00007"
    assert base_jh.abiertas == [] and base_jh.lotes == []
    assert servicios["actualizar"] == [(7, {"pdf_ruta": "JV-00007.pdf", "estado": "emitida"})]


def test_en_prueba_compila_en_jh_y_sale_como_antes(servicios, base_jh, monkeypatch):
    monkeypatch.setenv("JARVIS_COTIZ_JH", "prueba")
    _preparar(cliente="6177")
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"] == "JV-00007"
    (lote, _), = base_jh.lotes
    assert "SET NOEXEC ON" in lote
    # Sin columnas nuevas en Supabase: la prueba vale antes del ALTER TABLE.
    assert servicios["actualizar"] == [(7, {"pdf_ruta": "JV-00007.pdf", "estado": "emitida"})]


def test_en_prueba_si_no_compila_igual_sale_como_antes(servicios, base_jh, monkeypatch):
    monkeypatch.setenv("JARVIS_COTIZ_JH", "prueba")
    base_jh.error = _ErrorSQL("(207, b'Invalid column name')")
    _preparar(cliente="6177")
    _, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"] == "JV-00007"


def test_encendido_para_otro_usuario_no_toca_jh(servicios, base_jh, monkeypatch):
    monkeypatch.setenv("JARVIS_COTIZ_JH", "encendido")
    monkeypatch.setenv("JARVIS_COTIZ_JH_USUARIOS", "jorge")
    _preparar(cliente="6177")
    _, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"] == "JV-00007" and base_jh.abiertas == []


# --- Emitir con el interruptor encendido ---

def test_emitir_guarda_en_jh_y_el_pdf_lleva_el_numero_limpio(encendido):
    _preparar(cliente="6177", productos=json.dumps([{"codigo": "3790", "cantidad": 2}]))
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")

    assert adjuntos == [{
        "tipo": "cotizacion", "numero": "1000001",
        "titulo": "Cotización 1000001 · FERRETERIA ELIAM MAX EIRL",
        "archivo": "jh-1000001.pdf", "url": "https://firmado/jh-1000001.pdf?t=86400",
        "enlace": "/api/cotizaciones/1000001.pdf", "total": 236.0,
    }]
    assert "1000001" in texto and "JV-" not in texto
    base = encendido["base"]
    assert base.abiertas == [{"aislamiento": "READ COMMITTED", "autocommit": True}]
    assert base.cerradas == 1
    (lote, datos), = base.lotes
    assert "NOEXEC" not in lote
    assert datos["cliente"] == 6177 and datos["total"] == 236.0 and datos["itbis"] == 36.0
    assert datos["comentarios"] == "Jarvis · Admin · borrador"
    assert datos["l0_codigo"] == "3790" and datos["l0_precio"] == 118.0 and datos["l0_monto"] == 18.0
    assert datos["minimo"] == 1000001 and datos["base"] == 1000000
    # PDF: numero limpio, bucket privado y copia en el del panel de JH.
    html, nombre = encendido["pdf"][0]
    assert "1000001" in html and "JV-" not in html
    assert nombre == "FERRETERIA ELIAM MAX EIRL - 1000001.pdf"
    assert encendido["subir"] == [("jh-1000001.pdf", b"%PDF-1.7 prueba")]
    assert encendido["panel"] == [("cotizacion_1000001.pdf", b"%PDF-1.7 prueba")]
    datos_jh = {"nfactura_jh": 1000001, "sec_jh": 50001, "estado_jh": "guardada"}
    assert encendido["actualizar"] == [
        (7, {**datos_jh, "estado": "guardada_jh"}),
        (7, {**datos_jh, "pdf_ruta": "jh-1000001.pdf", "estado": "emitida"}),
    ]
    # El costo de verdad queda en Jarvis.
    assert encendido["insertar"][0]["productos"][0]["costo"] == 100.0
    assert cotizaciones.borrador_de("admin") is None


def test_el_minimo_sale_del_mayor_que_jarvis_ya_entrego(encendido, monkeypatch):
    monkeypatch.setattr(cotizaciones, "_filas_emitidas",
                        lambda params: [{"nfactura_jh": 1000041}] if "nfactura_jh" in params else [])
    _preparar(cliente="6177")
    herramientas.ejecutar("emitir_cotizacion", "{}", "admin")
    (_, datos), = encendido["base"].lotes
    assert datos["minimo"] == 1000042


def test_si_la_base_de_jh_falla_no_se_emite_y_vuelve_a_la_mesa(encendido):
    encendido["base"].error = _ErrorSQL("(20009, b'Unable to connect: Adaptive Server is unavailable')")
    _preparar(cliente="6177")
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos == [] and "No se pudo guardar en la base de JH" in texto
    assert encendido["actualizar"] == [(7, {"estado": "fallida", "estado_jh": "fallida"})]
    assert encendido["pdf"] == [] and encendido["subir"] == []
    assert cotizaciones.borrador_de("admin") is not None
    assert encendido["base"].cerradas == 1


def test_si_camila_llega_al_tope_jarvis_se_niega_y_avisa(encendido):
    encendido["base"].error = _ErrorSQL(
        "(50003, b'Jarvis: la numeracion de Camila llego al tope de la serie de Jarvis')")
    _preparar(cliente="6177")
    texto = herramientas.ejecutar("emitir_cotizacion", "{}", "admin")
    assert "900,000" in texto and "soporte" in texto
    assert cotizaciones.borrador_de("admin") is not None


def test_si_el_pdf_falla_despues_de_jh_no_vuelve_a_la_mesa(encendido, monkeypatch):
    def falla(html, nombre):
        raise RuntimeError("pdfjh caido")

    monkeypatch.setattr(cotizaciones, "_pdf", falla)
    _preparar(cliente="6177")
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos == []
    assert "1000001" in texto and "NO la emitas otra vez" in texto
    assert encendido["actualizar"][-1] == (
        7, {"nfactura_jh": 1000001, "sec_jh": 50001, "estado_jh": "guardada", "estado": "sin_pdf"})
    # No vuelve: emitirla otra vez la dejaria repetida en JH.
    assert cotizaciones.borrador_de("admin") is None


def test_si_la_copia_del_panel_falla_la_cotizacion_sale_igual_y_se_dice(encendido, monkeypatch):
    def falla(ruta, b):
        raise RuntimeError("bucket Lucas")

    monkeypatch.setattr(cotizaciones, "_subir_al_panel", falla)
    _preparar(cliente="6177")
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"] == "1000001" and "aviso" not in adjuntos[0]
    assert "no se pudo copiar al panel de JH" in texto


def test_emitir_todas_da_un_numero_a_cada_una(encendido):
    _preparar(cliente="6177", productos=json.dumps([{"codigo": "9681", "cantidad": 10}]))
    herramientas.ejecutar("crear_variantes", json.dumps(
        {"variantes": json.dumps([{"base": "costo", "margen": 10}])}), "admin")
    numeros = iter([1000001, 1000002])

    def ejecutar(sql, parametros=None):
        encendido["base"].lotes.append((sql, parametros))
        encendido["base"].devuelve = {"nfactura": next(numeros), "sec": 1}

    cursor = _Cursor(encendido["base"])
    cursor.execute = ejecutar
    encendido["base"].cursor = lambda: cursor
    _, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", json.dumps({"cuales": "todas"}),
                                                 "admin")
    assert [a["numero"] for a in adjuntos] == ["1000001", "1000002"]
    assert [d["comentarios"].split(" · ")[-1] for _, d in encendido["base"].lotes] == [
        "borrador", "costo con margen 10%"]


# --- Buscar y mandar las de la serie de Jarvis ---

FILA_JH = {
    "numero": 120, "creada_at": "2026-12-17T14:00:00+00:00", "usuario": "Jorge",
    "subtotal": 200.0, "itbis": 36.0, "total": 236.0, "estado": "emitida",
    "pdf_ruta": "jh-1000003.pdf", "nfactura_jh": 1000003, "sec_jh": 7, "estado_jh": "guardada",
    "cliente": {"codigo": "6177", "nombre": "FERRETERIA ELIAM MAX EIRL", "nivel": "P4", "factor": 1.0},
    "productos": [{"codigo": "3790", "descripcion": "BREAKER 2P 40AMP", "unidad": "UND",
                   "cantidad": 2, "precio_unitario": 118.0, "TipoItbis": 18, "costo": 100.0,
                   "precio_bruto": 100.0, "itbis_linea": 36.0, "subtotal_linea": 236.0}],
}


@pytest.fixture
def con_fila_jh(servicios, monkeypatch):
    pedidas = []

    def filas(params):
        pedidas.append(params)
        if params.get("nfactura_jh") == "eq.1000003":
            return [dict(FILA_JH, **servicios.get("cambios_fila", {}))]
        return []

    monkeypatch.setattr(cotizaciones, "_filas_emitidas", filas)
    servicios["pedidas"] = pedidas
    servicios["panel"] = []
    monkeypatch.setattr(cotizaciones, "_subir_al_panel",
                        lambda ruta, b: servicios["panel"].append((ruta, b)))
    return servicios


def test_mandar_una_de_la_serie_usa_el_pdf_guardado(con_fila_jh, catalogo):
    datos = cotizaciones.archivo_para_envio("1000003")
    assert datos == {"referencia": "1000003", "titulo": "FERRETERIA ELIAM MAX EIRL",
                     "ruta": "jh-1000003.pdf", "total": 236.0}
    assert con_fila_jh["pdf"] == []
    # No se rehace desde JH.
    assert not any("iCotizacionesWebIA" in sql for sql in catalogo)


def test_una_sin_pdf_se_rehace_al_mandarla_sin_volver_a_guardar(con_fila_jh, base_jh):
    con_fila_jh["cambios_fila"] = {"estado": "sin_pdf", "pdf_ruta": None}
    datos = cotizaciones.archivo_para_envio("1000003")
    assert datos["ruta"] == "jh-1000003.pdf"
    html, nombre = con_fila_jh["pdf"][0]
    assert "1000003" in html and nombre == "FERRETERIA ELIAM MAX EIRL - 1000003.pdf"
    assert con_fila_jh["subir"] == [("jh-1000003.pdf", b"%PDF-1.7 prueba")]
    assert con_fila_jh["panel"] == [("cotizacion_1000003.pdf", b"%PDF-1.7 prueba")]
    assert con_fila_jh["actualizar"] == [(120, {"pdf_ruta": "jh-1000003.pdf", "estado": "emitida"})]
    assert base_jh.lotes == []


def test_buscar_una_de_la_serie_la_trae_de_jarvis(con_fila_jh, catalogo):
    texto = herramientas.ejecutar("buscar_cotizacion", json.dumps({"consulta": "la 1000003"}), "admin")
    assert "Cotizacion 1000003" in texto
    encontrada = cotizaciones.encontrada_de("admin")
    assert encontrada.numero == "1000003" and encontrada.fuente == "jv"
    assert not any("iCotizacionesWebIA" in sql and "1000003" in sql for sql in catalogo)


def test_si_no_esta_en_jarvis_se_busca_en_jh(servicios, catalogo, monkeypatch):
    def falla(params):
        raise RuntimeError("column nfactura_jh does not exist")

    monkeypatch.setattr(cotizaciones, "_filas_emitidas", falla)
    monkeypatch.setattr(cotizaciones, "buscar_emitida", lambda numero: None)
    with pytest.raises(cotizaciones.ErrorCotizacion, match="No encontre la cotizacion 1000009"):
        cotizaciones.archivo_para_envio("1000009")
    assert any("nfactura = 1000009" in sql for sql in catalogo)


def test_el_pdf_de_la_serie_se_abre_con_sesion(servicios, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    assert cliente.get("/api/cotizaciones/1000001.pdf", follow_redirects=False).status_code == 401
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    respuesta = cliente.get("/api/cotizaciones/1000001.pdf", follow_redirects=False)
    assert respuesta.headers["location"] == "https://firmado/jh-1000001.pdf?t=300"
    # Las de Camila no se abren por aqui: no estan en el bucket de Jarvis.
    assert cliente.get("/api/cotizaciones/3807.pdf", follow_redirects=False).status_code == 404
    assert cliente.get("/api/cotizaciones/JV-00007.pdf", follow_redirects=False).status_code == 302


# --- Lo de Camila sigue igual ---

def test_la_ultima_y_las_del_cliente_son_solo_de_camila(catalogo):
    cotizaciones._ultima_jh()
    cotizaciones._cotiz_jh_de_cliente(6177)
    sqls = [s for s in catalogo if "iCotizacionesWebIA" in s]
    assert len(sqls) == 2 and all("ISNULL(Fuente, '') <> 'Jarvis'" in s for s in sqls)
    for sql in sqls:
        fuentes.validar_solo_lectura(sql)


def test_precios_dados_y_margenes_no_cuentan_las_de_jarvis(monkeypatch):
    pedidas = []
    monkeypatch.setattr(cotizaciones, "_consultar", lambda sql, limite=60: pedidas.append(sql) or [])
    monkeypatch.setattr(cotizaciones, "_consultar_precios", lambda sql, limite=60: [])
    historial.referencias(["9681"], "")
    historial._lineas("9681", "", "")
    margen_clientes._lineas("2026-01-01", "2026-12-31")
    assert len(pedidas) == 3
    for sql in pedidas:
        assert "FROM dbo.iCotizacionesWebIA WHERE ISNULL(Fuente, '') <> 'Jarvis' GROUP BY nfactura" in sql
        fuentes.validar_solo_lectura(sql)


def test_el_filtro_de_solo_lectura_sigue_igual():
    with pytest.raises(ValueError):
        fuentes.validar_solo_lectura(cotizaciones_jh.lote(1))


def test_la_conexion_de_lectura_no_cambio(monkeypatch):
    import sys
    import types

    llamadas, sentencias = [], []

    class Cursor:
        def execute(self, sql):
            sentencias.append(sql)

        def close(self):
            pass

    class Conexion:
        def cursor(self):
            return Cursor()

    monkeypatch.setitem(sys.modules, "pymssql", types.SimpleNamespace(
        connect=lambda **kw: llamadas.append(kw) or Conexion(), OperationalError=_ErrorSQL))
    fuentes._tds_viejo.clear()
    config = {"host": "h", "base": "b", "usuario": "u", "password": "p"}
    fuentes.abrir_mssql(config)
    fuentes.abrir_mssql(config, aislamiento="READ COMMITTED", autocommit=True)
    assert "autocommit" not in llamadas[0] and llamadas[1]["autocommit"] is True
    assert sentencias == ["SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED;",
                          "SET TRANSACTION ISOLATION LEVEL READ COMMITTED;"]
    with pytest.raises(ValueError):
        fuentes.abrir_mssql(config, aislamiento="SERIALIZABLE; DROP TABLE x")


def test_la_mesa_no_se_toca_si_no_hay_variantes(encendido):
    assert "No hay ninguna cotizacion sin emitir" in herramientas.ejecutar("emitir_cotizacion", "{}", "admin")
    assert encendido["base"].lotes == [] and mesa.cargar("admin")["variantes"] == []
