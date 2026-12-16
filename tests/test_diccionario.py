"""Diccionario por tabla: leyenda, significado de columnas y reglas."""

import pytest

from backend import fuentes

ESQUEMA = {"fuente": "ERP", "tipo": "mssql", "tablas": [
    {"tabla": "List_ClientesIA", "columnas": "Codigo varchar, Nombre varchar, Estado char"},
]}


@pytest.fixture
def fuente(monkeypatch):
    guardadas = [{"id": "erp", "nombre": "ERP", "tipo": "mssql", "activa": True, "config": {}, "tablas": {}}]
    monkeypatch.setattr(fuentes, "_leer", lambda: guardadas)
    monkeypatch.setattr(fuentes, "_escribir", lambda lista: guardadas.__setitem__(slice(None), lista))
    monkeypatch.setattr(fuentes, "esquema_de", lambda _id, refrescar=False: ESQUEMA)
    monkeypatch.setattr(fuentes, "contar_filas", lambda *_: None)
    return guardadas


def test_se_guardan_columnas_y_reglas(fuente):
    fuentes.guardar_config_tablas("erp", {"List_ClientesIA": {
        "activa": True, "leyenda": " clientes ",
        "columnas": {"Estado": " 'A' = activo ", "Inventada": "no existe", "Nombre": ""},
        "reglas": " Activo es Estado = 'A'. ",
    }})
    cfg = fuente[0]["tablas"]["List_ClientesIA"]
    assert cfg == {"activa": True, "leyenda": "clientes",
                   "columnas": {"Estado": "'A' = activo"}, "reglas": "Activo es Estado = 'A'."}


def test_los_textos_largos_se_recortan(fuente):
    fuentes.guardar_config_tablas("erp", {"List_ClientesIA": {
        "columnas": {"Estado": "x" * 500}, "reglas": "y" * 5000}})
    cfg = fuente[0]["tablas"]["List_ClientesIA"]
    assert len(cfg["columnas"]["Estado"]) == 200 and len(cfg["reglas"]) == 1000


def test_el_panel_recibe_el_diccionario(fuente):
    fuentes.guardar_config_tablas("erp", {"List_ClientesIA": {
        "leyenda": "clientes", "columnas": {"Estado": "'A' = activo"}, "reglas": "r"}})
    tabla = fuentes.esquema_con_estado("erp")["tablas"][0]
    assert tabla["columnas_significado"] == {"Estado": "'A' = activo"}
    assert tabla["reglas"] == "r"


def test_el_prompt_lleva_columnas_y_reglas(fuente, monkeypatch):
    monkeypatch.setattr(fuentes, "activas", lambda: fuente)
    fuentes.guardar_config_tablas("erp", {"List_ClientesIA": {
        "leyenda": "clientes", "columnas": {"Estado": "'A' = activo"}, "reglas": "Activo es Estado = 'A'."}})
    texto = fuentes.resumen_para_prompt()
    assert "List_ClientesIA (clientes)" in texto
    assert "Estado: 'A' = activo" in texto
    assert "Reglas: Activo es Estado = 'A'." in texto


GRANDE = {"fuente": "ERP", "tipo": "mssql", "tablas": [
    {"tabla": f"Tabla{i}", "columnas": ", ".join(f"Columna{j} varchar" for j in range(40))} for i in range(12)
] + [{"tabla": "List_ClientesIA", "columnas": "Codigo varchar, Nombre varchar, Estado char"}]}


def test_en_una_fuente_grande_lo_curado_no_se_pierde(fuente, monkeypatch):
    """Nueva Data JH pasaba el tope y solo iban los nombres de tabla: lo curado se perdia."""
    monkeypatch.setattr(fuentes, "activas", lambda: fuente)
    monkeypatch.setattr(fuentes, "esquema_de", lambda _id, refrescar=False: GRANDE)
    fuentes.guardar_config_tablas("erp", {"List_ClientesIA": {
        "leyenda": "clientes", "columnas": {"Estado": "'A' = activo"}, "reglas": "Activo es Estado = 'A'."}})
    texto = fuentes.resumen_para_prompt()
    assert "List_ClientesIA (clientes): Codigo varchar" in texto
    assert "Estado: 'A' = activo" in texto and "Reglas: Activo es Estado = 'A'." in texto
    assert "otras tablas: Tabla0" in texto and "Columna39" not in texto
    assert len(texto) < fuentes.TOPE_ESQUEMA_EN_PROMPT + 500


def test_si_lo_curado_es_enorme_se_quitan_las_columnas_crudas_no_el_diccionario(fuente, monkeypatch):
    monkeypatch.setattr(fuentes, "activas", lambda: fuente)
    monkeypatch.setattr(fuentes, "esquema_de", lambda _id, refrescar=False: GRANDE)
    fuentes.guardar_config_tablas("erp", {f"Tabla{i}": {
        "leyenda": f"tabla {i}", "columnas": {f"Columna{j}": "x" * 150 for j in range(10)}} for i in range(12)})
    texto = fuentes.resumen_para_prompt()
    assert "Tabla5 (tabla 5)" in texto and "Columna9: " + "x" * 150 in texto
    assert "Columna39 varchar" not in texto and "usa ver_esquema_fuente" in texto


def test_ver_esquema_fuente_trae_lo_curado_y_no_las_apagadas(fuente, monkeypatch):
    from backend import herramientas

    monkeypatch.setattr(fuentes, "esquema_de", lambda _id, refrescar=False: GRANDE)
    fuentes.guardar_config_tablas("erp", {
        "List_ClientesIA": {"leyenda": "clientes", "columnas": {"Estado": "'A' = activo"}, "reglas": "r1"},
        "Tabla3": {"activa": False}})
    texto = herramientas.ver_esquema_fuente("erp")
    assert "List_ClientesIA (clientes): Codigo varchar" in texto
    assert "  Estado: 'A' = activo" in texto and "  Reglas: r1" in texto
    assert "Tabla3" not in texto and "Tabla4:" in texto
