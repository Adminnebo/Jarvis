"""consultar_powerbi: el catalogo arma DAX con las medidas del informe de JH, el acceso
renueva la sesion cifrada y los errores le dicen al modelo como seguir."""

import json
from datetime import date

import httpx
import pytest

from backend import acceso, cerebro, herramientas, powerbi


@pytest.fixture
def pbi(monkeypatch):
    """Power BI y el login de Microsoft simulados. Devuelve la lista de DAX recibidos."""
    monkeypatch.setenv("JARVIS_POWERBI_REFRESH_TOKEN", "refresh-viejo")
    monkeypatch.setattr(powerbi, "hoy_rd", lambda: date(2026, 12, 21))
    powerbi.olvidar_token()
    powerbi._refrescos.clear()
    monkeypatch.setattr(powerbi, "_marcas", (0.0, []))
    estado = {"dax": [], "respuestas": [], "login": []}

    def manejar(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "login.microsoftonline.com" in url:
            estado["login"].append(dict(httpx.QueryParams(request.content.decode())))
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600,
                                             "refresh_token": "refresh-nuevo"})
        if url.endswith("/executeQueries"):
            assert request.headers["Authorization"] == "Bearer tok"
            estado["dax"].append(json.loads(request.content)["queries"][0]["query"])
            filas = estado["respuestas"].pop(0) if estado["respuestas"] else []
            if isinstance(filas, int):
                return httpx.Response(filas, json={"error": {"code": "x"}})
            return httpx.Response(200, json={"results": [{"tables": [{"rows": filas}]}]})
        if "/refreshes" in url:
            return httpx.Response(200, json={"value": [
                {"status": "Completed", "startTime": "2026-12-21T14:30:00Z", "endTime": "2026-12-21T14:31:10Z"}]})
        return httpx.Response(404)

    monkeypatch.setattr(powerbi, "_http", lambda: httpx.Client(transport=httpx.MockTransport(manejar)))
    return estado


def test_sin_sesion_no_se_ofrece(monkeypatch):
    assert not powerbi.configurado()
    assert herramientas.REGISTRO["consultar_powerbi"]["disponible"]() is False
    assert "CATALOGO DE POWER BI" not in cerebro.instrucciones(acceso.Usuario("u", "Ana", "usuario"))


def test_se_activa_con_sesion_o_aplicacion_y_se_puede_apagar(monkeypatch):
    monkeypatch.setenv("JARVIS_POWERBI_REFRESH_TOKEN", "r")
    assert powerbi.configurado()
    monkeypatch.setenv("JARVIS_POWERBI", "no")
    assert not powerbi.configurado()
    monkeypatch.delenv("JARVIS_POWERBI")
    monkeypatch.delenv("JARVIS_POWERBI_REFRESH_TOKEN")
    monkeypatch.setenv("JARVIS_POWERBI_CLIENT_ID", "app")
    monkeypatch.setenv("JARVIS_POWERBI_CLIENT_SECRET", "secreto")
    assert powerbi.configurado()


def test_el_catalogo_va_en_las_instrucciones(pbi):
    texto = cerebro.instrucciones(acceso.Usuario("u", "Ana", "usuario"))
    assert "consultar_powerbi" in texto and "avance_metas(" in texto and "antiguedad_cxc(" in texto


def test_renueva_la_sesion_y_la_guarda_cifrada(pbi):
    pbi["respuestas"] = [[{"[d]": "2026-12-19T00:00:00"}], [{"[CxC]": 482806177.88}]]
    powerbi.consultar("balances_del_dia", "{}")
    assert pbi["login"][0]["refresh_token"] == "refresh-viejo"
    guardado = powerbi.ARCHIVO_SESION().read_text()
    assert "refresh-nuevo" not in guardado          # cifrado en disco
    assert powerbi._leer_refresh() == "refresh-nuevo"  # y la proxima vez usa el nuevo


def test_avance_metas_usa_las_medidas_del_informe_hasta_el_ultimo_dia(pbi):
    pbi["respuestas"] = [
        [{"[d]": "2026-12-19T00:00:00"}],
        [{"[Facturado]": 184848434.29, "[Meta facturado]": 212990000.0, "[% facturado]": 0.868}],
    ]
    texto = powerbi.consultar("avance_metas", json.dumps({"periodo": "mes"}))
    corte, consulta = pbi["dax"]
    assert "DATE(2026,12,21)" in corte                       # pide el ultimo dia con datos hasta hoy
    assert "[FACTURADO MTD nuevo]" in consulta and "[% FACTUDADO MTD NUEVO]" in consulta
    assert "DATE(2026,1,1)" in consulta and "DATE(2026,12,19)" in consulta
    assert "RD$ 184,848,434.29" in texto and "86.8 %" in texto
    assert "Power BI" in texto and "actualizado hoy a las 10:31" in texto
    assert "promedio" in texto                               # la nota de las metas


def test_por_vendedor_filtra_por_texto_escapado(pbi):
    pbi["respuestas"] = [[{"Resumenxdia[VENDEDOR]": "SERGIO", "[Facturado]": 1.0}]]
    powerbi.consultar("ventas_por_vendedor", {"vendedor": 'ser"gio', "desde": "2026-12-01",
                                              "hasta": "2026-12-19", "top": "5"})
    q = pbi["dax"][0]
    assert 'CONTAINSSTRING(\'Resumenxdia\'[VENDEDOR], "ser""gio")' in q
    assert q.startswith("EVALUATE TOPN(5,") and "[Total Facturado]" in q


def test_antiguedad_va_al_informe_de_gerencia(pbi, monkeypatch):
    rutas_pedidas = []
    original = powerbi._api

    def espiar(metodo, ruta, **kw):
        rutas_pedidas.append(ruta)
        return original(metodo, ruta, **kw)

    monkeypatch.setattr(powerbi, "_api", espiar)
    pbi["respuestas"] = [[{"[d]": "2026-12-20T00:00:00"}],
                         [{"Hist_AnalisisAntiguedadClientes[Cliente]": "ELECTRICOS X", "[Total]": 100.0}]]
    texto = powerbi.consultar("antiguedad_cxc", {"agrupar": "cliente", "cliente": "electricos"})
    assert powerbi.DATASET_GERENCIA_JH in rutas_pedidas[0]
    assert "Rango_Desde_151" in pbi["dax"][1] and "ELECTRICOS X" in texto


def test_parametros_malos_se_explican_sin_llamar_a_power_bi(pbi):
    assert "no acepta" in powerbi.consultar("bancos", {"tienda": "x"})
    assert "AAAA-MM-DD" in powerbi.consultar("ventas_por_tienda", {"desde": "ayer"})
    assert "puede ser" in powerbi.consultar("margenes", {"agrupar": "cliente"})
    assert "no existe" in powerbi.consultar("ventas_magicas")
    assert "JSON" in powerbi.consultar("bancos", "{no")
    assert pbi["dax"] == []


def test_si_power_bi_falla_sugiere_la_base_y_avisarlo(pbi):
    pbi["respuestas"] = [400]
    texto = powerbi.consultar("ventas_por_tienda", {})
    assert texto.startswith("Error:") and "KPIS" in texto and "no de Power BI" in texto


def test_rango_por_defecto_es_el_mes_en_curso(pbi):
    pbi["respuestas"] = [[]]
    texto = powerbi.consultar("ventas_por_tienda", {})
    assert "DATE(2026,12,1)" in pbi["dax"][0] and "DATE(2026,12,21)" in pbi["dax"][0]
    assert "Sin datos" in texto


def test_la_herramienta_llama_al_modulo(pbi):
    pbi["respuestas"] = [[{"[d]": "2026-12-19T00:00:00"}], [{"[CxC]": 1.0}]]
    texto = herramientas.consultar_powerbi("balances_del_dia", "{}")
    assert "CxC" in texto


def test_el_corte_de_metas_es_el_ultimo_dia_con_facturacion(pbi):
    # El domingo trae filas en cero y abre semana nueva: la semana saldria vacia.
    pbi["respuestas"] = [[{"[d]": "2026-12-19T00:00:00"}], [{"[Facturado]": 5.0}]]
    texto = powerbi.consultar("avance_metas", {"periodo": "semana"})
    assert "[Total Facturados] > 0" in pbi["dax"][0]
    assert "[Facturado WTD nuevo]" in pbi["dax"][1] and "hasta el 19-12-2026" in texto


def test_la_vega_es_la_tienda_srl(pbi):
    pbi["respuestas"] = [[]]
    powerbi.consultar("margenes", {"tienda": "La Vega"})
    assert '"ELECTROALAMBRES SRL"' in pbi["dax"][0]


def test_bancos_y_contabilidad_no_dicen_con_itbis(pbi):
    pbi["respuestas"] = [[{"[d]": "2026-12-19T00:00:00"}],
                         [{"Balances[BANCO]": "BHD", "Balances[MONEDA]": "US$", "[Total]": 1500.0}]]
    texto = powerbi.consultar("bancos", {})
    assert "Balances'[# DE CUENTA]" in pbi["dax"][1]
    assert "Total: 1,500.00" in texto and "RD$ 1,500" not in texto and "ITBIS" not in texto
    pbi["respuestas"] = [[{"[Ingresos]": 1.0}]]
    assert "sin ITBIS" in powerbi.consultar("estado_resultados", {"mes": 11, "agrupar": "total"})


def test_vendedor_sin_meta_no_dice_infinity(pbi):
    pbi["respuestas"] = [[{"[d]": "2026-12-19T00:00:00"}],
                         [{"x[VENDEDOR]": "ANA", "[% facturado]": "Infinity", "[% cobrado]": "NaN"}]]
    texto = powerbi.consultar("avance_metas", {"agrupar": "vendedor"})
    assert "% facturado: sin meta" in texto and "Infinity" not in texto and "NaN" not in texto


_LISTA = [{"Hist_VentasVendedorMarcas[MARCA]": m} for m in ("ACME", "LS", "PULSAR", "ACME PRO", None)]


def test_ventas_por_marca_va_al_informe_de_marcas(pbi, monkeypatch):
    rutas = []
    api = powerbi._api
    monkeypatch.setattr(powerbi, "_api", lambda m, r, **k: (rutas.append(r), api(m, r, **k))[1])
    pbi["respuestas"] = [[{"Hist_VentasVendedorMarcas[MARCA]": "ACME", "[Facturado]": 1500.0, "[Pedidos]": 20.0,
                           "[% de lo facturado]": 0.25}]]
    texto = powerbi.consultar("ventas_por_marca", {})
    assert all(powerbi.DATASET_MARCAS_JH in r for r in rutas)
    assert "RD$ 1,500.00" in texto and "25.0 %" in texto and "Reunión Marcas Azure" in texto
    assert "[MONTO FACTURADO (RD$)]" in pbi["dax"][0] and "DATE(2026,12,1)" in pbi["dax"][0]
    assert pbi["dax"][0].startswith("EVALUATE TOPN(20,")


def test_una_marca_igual_no_arrastra_a_las_que_la_contienen(pbi):
    pbi["respuestas"] = [_LISTA, []]
    powerbi.consultar("ventas_por_marca", {"marca": "ls | acme", "agrupar": "vendedor"})
    assert 'TREATAS({"LS", "ACME"}, ' in pbi["dax"][1] and "PULSAR" not in pbi["dax"][1]
    pbi["respuestas"] = [[]]
    powerbi.consultar("ventas_por_marca", {"marca": "puls", "agrupar": "mes"})
    assert '{"PULSAR"}' in pbi["dax"][2] and "GROUPBY(" in pbi["dax"][2]   # la lista ya estaba guardada


def test_una_marca_que_no_existe_da_las_parecidas(pbi):
    pbi["respuestas"] = [_LISTA]
    texto = powerbi.consultar("ventas_por_marca", {"marca": "pulsor"})
    assert texto.startswith("Error") and "PULSAR" in texto and len(pbi["dax"]) == 1


def test_en_kpis_sabe_donde_estan_las_marcas(pbi):
    from backend import kpis_pantalla
    assert "marcas_informe" in kpis_pantalla.instruccion() and "ventas_por_marca" in kpis_pantalla.instruccion()


def test_rentabilidad_por_marca(pbi):
    powerbi.consultar("ventas_por_marca", {"orden": "margen", "top": 5})
    q = pbi["dax"][0]
    assert "[COSTO DE LOS PRODUCTOS (RD$)]" in q and q.endswith("ORDER BY [Margen bruto] DESC")
    powerbi.consultar("ventas_por_marca", {"agrupar": "mes"})
    assert '"Ganancia bruta", [Facturado] - [Costo]' in pbi["dax"][1]
