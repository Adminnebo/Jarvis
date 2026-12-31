"""Descubrir las tablas de compras de JH para el Agente de compras.

Consultas fijas de solo lectura sobre Nueva Data JH; quien llama no manda nada.
Solo la abre quien administra Jarvis.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend import acceso, compras_jh, fuentes, puente_reactivacion

COLUMNAS = [
    ("List_ComprasIA", "Codigo", "varchar"), ("List_ComprasIA", "Fecha", "datetime"),
    ("List_ComprasIA", "Costo", "decimal"),
    ("List_OrdenComprasIA", "NoOrden", "int"), ("List_OrdenComprasIA", "Proveedor", "varchar"),
    ("List_ProductosIA", "Codigo", "varchar"), ("List_ProductosIA", "Fecha", "datetime"),
    ("List_VentasxProductosIA", "Fecha", "datetime"),
    ("List_ProveedoresIA", "Codigo", "int"), ("List_ProveedoresIA", "Nombre", "varchar"),
]


@pytest.fixture
def consultas(monkeypatch):
    """Simula la fuente, revisa que todo sea de solo lectura y guarda lo que se pidio."""
    pedidas = []

    def falsa(id_fuente, sql, limite=200, parametros=None, esperas=None):
        fuentes.validar_solo_lectura(sql)  # lo mismo que haria la fuente real
        pedidas.append({"fuente": id_fuente, "sql": sql, "limite": limite, "parametros": parametros})
        if "INFORMATION_SCHEMA" in sql:
            return [{"tabla": t, "columna": c, "tipo": d} for t, c, d in COLUMNAS]
        if "COUNT(*)" in sql:
            if "MIN(" in sql:
                return [{"filas": 1200, "desde": datetime(2023, 1, 2), "hasta": datetime(2026, 12, 24)}]
            return [{"filas": 300}]
        return [{"Codigo": "8227", "Fecha": datetime(2026, 12, 24), "Costo": Decimal("15.16")}]

    monkeypatch.setattr(fuentes, "consultar", falsa)
    return pedidas


def test_descubre_columnas_filas_fechas_y_muestra(consultas):
    datos = compras_jh.descubrir()
    assert datos["fuente"] == puente_reactivacion.FUENTE_POR_DEFECTO
    assert [t["tabla"] for t in datos["tablas"]] == list(compras_jh.TABLAS)
    assert datos["faltan"] == []
    compras = datos["tablas"][0]
    assert [c["nombre"] for c in compras["columnas"]] == ["Codigo", "Fecha", "Costo"]
    assert compras["filas"] == 1200 and compras["hasta"] == datetime(2026, 12, 24)
    assert compras["muestra"][0]["Costo"] == Decimal("15.16")
    assert compras["error"] is None
    # Sin columna Fecha: se cuenta igual, sin rango, y la muestra no se ordena.
    ordenes = datos["tablas"][1]
    assert ordenes["filas"] == 300 and ordenes["desde"] is None
    assert any(c["sql"] == "SELECT TOP 5 * FROM dbo.List_OrdenComprasIA" for c in consultas)
    # Las vecinas salen con sus columnas, sin contarlas ni leer filas.
    assert datos["otras"] == [{"tabla": "List_ProveedoresIA", "columnas": [
        {"nombre": "Codigo", "tipo": "int"}, {"nombre": "Nombre", "tipo": "varchar"}]}]
    assert not any("List_ProveedoresIA" in c["sql"] for c in consultas if "INFORMATION_SCHEMA" not in c["sql"])
    assert all(c["parametros"] is None for c in consultas)


def test_la_muestra_es_corta_y_ordenada_por_fecha(consultas):
    compras_jh.descubrir()
    muestras = [c for c in consultas if c["sql"].startswith("SELECT TOP")]
    assert len(muestras) == 4
    assert all(c["limite"] == compras_jh.MUESTRA for c in muestras)
    assert "SELECT TOP 5 * FROM dbo.List_ComprasIA ORDER BY Fecha DESC" in [c["sql"] for c in muestras]


def test_una_tabla_que_falla_no_tapa_a_las_demas(consultas, monkeypatch):
    real = fuentes.consultar

    def falla_ventas(id_fuente, sql, limite=200, parametros=None, esperas=None):
        if "List_VentasxProductosIA" in sql and "INFORMATION_SCHEMA" not in sql:
            raise RuntimeError("Query timeout expired")
        return real(id_fuente, sql, limite, parametros, esperas)

    monkeypatch.setattr(fuentes, "consultar", falla_ventas)
    datos = compras_jh.descubrir()
    ventas = datos["tablas"][3]
    assert ventas["tabla"] == "List_VentasxProductosIA" and ventas["error"]
    assert datos["tablas"][0]["filas"] == 1200


def test_dice_que_tablas_no_encontro(consultas, monkeypatch):
    monkeypatch.setattr(compras_jh, "TABLAS", compras_jh.TABLAS + ("List_RecepcionesIA",))
    assert compras_jh.descubrir()["faltan"] == ["List_RecepcionesIA"]


def test_la_fuente_se_puede_cambiar_por_variable(consultas, monkeypatch):
    monkeypatch.setenv("JARVIS_COMPRAS_FUENTE", "otra")
    compras_jh.descubrir()
    assert {c["fuente"] for c in consultas} == {"otra"}


def test_un_nombre_raro_de_columna_no_entra_al_sql(consultas, monkeypatch):
    columnas = [{"nombre": "Fecha; DROP", "tipo": "x"}, {"nombre": "fecha", "tipo": "datetime"}]
    assert compras_jh._columna_fecha(columnas) == "fecha"
    assert compras_jh._columna_fecha([{"nombre": "Fecha]--", "tipo": "x"}]) is None


# --------------------------------------------------------------------------
# La ruta
# --------------------------------------------------------------------------

RUTA = "/api/compras-jh/descubrir"


def test_la_ruta_es_solo_para_admin():
    assert acceso.exige_admin(RUTA, "GET") is True
    assert not acceso.es_libre(RUTA)


@pytest.fixture
def servidor(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    from backend.main import app

    return app


def test_sin_sesion_no_entra(servidor, consultas):
    assert TestClient(servidor).get(RUTA).status_code == 401
    assert consultas == [], "sin sesion no se toca la base"


def test_una_cuenta_de_organizacion_no_entra(servidor, consultas):
    from backend import cuentas

    cuentas.crear_organizacion("JH", "Ana", "ana@jh.com", "una-clave-larga")
    ana = TestClient(servidor)
    ana.post("/acceso/cuenta", data={"email": "ana@jh.com", "password": "una-clave-larga"}, follow_redirects=False)
    assert ana.get(RUTA).status_code == 403
    assert consultas == []


def test_el_admin_ve_las_tablas(servidor, consultas):
    admin = TestClient(servidor)
    admin.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    respuesta = admin.get(RUTA)
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["tablas"][0]["hasta"].startswith("2026-12-24")
    assert cuerpo["tablas"][0]["muestra"][0]["Costo"] == 15.16


def test_si_la_base_falla_es_502(servidor, monkeypatch):
    def caida(*_a, **_k):
        raise RuntimeError("Adaptive Server connection failed")

    monkeypatch.setattr(fuentes, "consultar", caida)
    admin = TestClient(servidor)
    admin.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    assert admin.get(RUTA).status_code == 502


# --------------------------------------------------------------------------
# El perfil
# --------------------------------------------------------------------------

def test_el_perfil_corre_todas_sus_consultas_de_solo_lectura(consultas):
    datos = compras_jh.perfil()
    assert set(compras_jh.PERFIL) <= set(datos)
    assert datos["dias"] == compras_jh.DIAS
    assert all(datos[n]["error"] is None for n in compras_jh.PERFIL)
    assert len(consultas) == len(compras_jh.PERFIL)
    assert all(c["parametros"] is None for c in consultas)


def test_una_consulta_del_perfil_que_falla_no_tapa_a_las_demas(consultas, monkeypatch):
    real = fuentes.consultar

    def falla_suplidores(id_fuente, sql, limite=200, parametros=None, esperas=None):
        if "LEFT JOIN c" in sql:
            raise RuntimeError("Query timeout expired")
        return real(id_fuente, sql, limite, parametros, esperas)

    monkeypatch.setattr(fuentes, "consultar", falla_suplidores)
    datos = compras_jh.perfil()
    assert datos["suplidores"]["error"] and datos["suplidores"]["filas"] == []
    assert datos["inventario"]["error"] is None


def test_el_perfil_es_solo_para_admin(servidor, consultas):
    assert acceso.exige_admin("/api/compras-jh/perfil", "GET") is True
    assert TestClient(servidor).get("/api/compras-jh/perfil").status_code == 401
    assert consultas == []
    admin = TestClient(servidor)
    admin.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    respuesta = admin.get("/api/compras-jh/perfil")
    assert respuesta.status_code == 200 and "suplidores" in respuesta.json()
