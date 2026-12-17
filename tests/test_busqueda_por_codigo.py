"""Buscar por codigo: JH pidio '307089' y Jarvis dijo que no existia (2026-12-17).

La busqueda por palabras solo mira las ocho columnas mas utiles, y en
List_ProductosIA esas son las descriptivas: Codigo, Referencia y CodBar se
quedaban fuera.
"""

import pytest

from backend import fuentes, herramientas

COLUMNAS = ["Codigo", "Referencia", "CodBar", "Descripcion", "DescripcionWEB", "Und",
            "Marca", "Area", "Dpto", "UsoComun", "DescripcionAlterna", "NotaGarantia",
            "Suplidor"]

PRODUCTOS = [
    {"Codigo": "307089", "Referencia": "AM-12 ROJO", "CodBar": "3070890000016",
     "Descripcion": "MIGUELEZ ALAMBRE THHN #12 ROJO"},
    {"Codigo": "307090", "Referencia": "AM-12 ROJO C", "CodBar": "3070900000012",
     "Descripcion": "MIGUELEZ ALAMBRE THHN #12 CARRETE ROJO"},
]


# --- De lo dicho a los codigos -------------------------------------------------------

@pytest.mark.parametrize("dicho", [
    "307089", "307 089", "307-089", "30.70.89", "30 70 89", "30 70 8 9",
    "codigo 307089", "código 307089", "el codigo 307-089", "#307089",
    "tres cero siete cero ocho nueve", "el producto código tres cero siete cero ocho nueve",
])
def test_un_codigo_dicho_de_cualquier_forma(dicho):
    codigos, solo = fuentes.codigos_de(dicho)
    assert "307089" in codigos
    assert solo


@pytest.mark.parametrize("dicho", ["alambre 307089", "307089 alambre rojo",
                                   "cotizame el 307-089 al costo"])
def test_un_codigo_dentro_de_una_frase(dicho):
    codigos, solo = fuentes.codigos_de(dicho)
    assert "307089" in codigos
    assert not solo


def test_los_ceros_a_la_izquierda_tambien_se_prueban():
    codigos, _ = fuentes.codigos_de("008227")
    assert "008227" in codigos and "8227" in codigos


@pytest.mark.parametrize("dicho", [
    "alambre THHN 12 rojo", "miguelez alambre thhn numero doce rojo",
    "letra LB tres cuartos", "casco protector truper amarillo", "12",
])
def test_lo_que_no_es_codigo_no_se_busca_como_codigo(dicho):
    assert fuentes.codigos_de(dicho) == ([], False)


def test_las_referencias_con_letras_tambien_cuentan():
    codigos, _ = fuentes.codigos_de("ACV-14/3")
    assert "ACV-14/3" in codigos


def test_nada_que_pueda_cerrar_la_cadena_sql():
    codigos, _ = fuentes.codigos_de("3070'89; drop")
    assert all("'" not in c and ";" not in c for c in codigos)


def test_las_columnas_de_codigo_no_incluyen_la_unidad():
    assert fuentes.columnas_de_codigo(COLUMNAS) == ["Codigo", "Referencia", "CodBar"]


# --- La busqueda ---------------------------------------------------------------------

@pytest.fixture
def catalogo(monkeypatch):
    """Un SQL Server de mentira: responde a la busqueda por codigo y a la de palabras."""
    consultas = []

    def motor(config, sql, limite, id_fuente=None):
        consultas.append(sql)
        if " in (" in sql:   # por codigo: exacto
            return [dict(p) for p in PRODUCTOS if f"'{p['Codigo']}'" in sql]
        if "_relevancia" in sql:   # por palabras: cualquier alambre rojo
            return [dict(p, _relevancia=3) for p in PRODUCTOS if "%rojo%" in sql]
        return []

    monkeypatch.setattr(fuentes, "obtener", lambda id_fuente: {"tipo": "mssql", "config": {}})
    monkeypatch.setattr(fuentes, "columnas_de_texto",
                        lambda id_fuente, tabla: ("List_ProductosIA", COLUMNAS))
    monkeypatch.setattr(fuentes, "contar_filas", lambda id_fuente, tabla: None)
    monkeypatch.setitem(fuentes.MOTORES, "mssql", motor)
    return consultas


def test_el_codigo_solo_encuentra_el_producto_sin_buscar_por_palabras(catalogo):
    filas = fuentes.buscar_en_tabla("f1", "List_ProductosIA", "307089")

    assert [f["Codigo"] for f in filas] == ["307089"]
    assert filas[0]["_coincide"] == "codigo"
    assert len(catalogo) == 1
    sql = catalogo[0]
    for columna in ("Codigo", "Referencia", "CodBar"):
        assert f"upper(ltrim(rtrim({columna}))) in (" in sql
    assert "Und" not in sql


def test_el_codigo_dicho_por_grupos_encuentra_el_producto(catalogo):
    filas = fuentes.buscar_en_tabla("f1", "List_ProductosIA", "307 089")
    assert [f["Codigo"] for f in filas] == ["307089"]


def test_sin_el_codigo_cae_a_la_descripcion(catalogo):
    filas = fuentes.buscar_en_tabla("f1", "List_ProductosIA", "999999")
    assert filas == []
    assert len(catalogo) == 2   # probo el codigo y luego las palabras


def test_codigo_y_palabras_el_del_codigo_va_primero_sin_repetirse(catalogo):
    filas = fuentes.buscar_en_tabla("f1", "List_ProductosIA", "alambre rojo 307090")
    assert [f["Codigo"] for f in filas] == ["307090", "307089"]
    assert filas[0]["_coincide"] == "codigo"


def test_sin_forma_de_codigo_no_hay_consulta_de_codigo(catalogo):
    fuentes.buscar_en_tabla("f1", "List_ProductosIA", "alambre thhn 12 rojo")
    assert len(catalogo) == 1 and "_relevancia" in catalogo[0]


def test_una_tabla_enorme_no_se_busca_ni_por_codigo(catalogo, monkeypatch):
    monkeypatch.setattr(fuentes, "contar_filas", lambda id_fuente, tabla: 10_000_000)
    with pytest.raises(ValueError, match="demasiadas"):
        fuentes.buscar_en_tabla("f1", "Ventas", "307089")
    assert catalogo == []


def test_postgres_usa_limit(catalogo, monkeypatch):
    monkeypatch.setattr(fuentes, "obtener", lambda id_fuente: {"tipo": "postgres", "config": {}})
    monkeypatch.setitem(fuentes.MOTORES, "postgres", fuentes.MOTORES["mssql"])
    fuentes.buscar_en_tabla("f1", "List_ProductosIA", "307089")
    assert catalogo[0].endswith("limit 8") and "top" not in catalogo[0]


# --- Lo que ve el modelo -------------------------------------------------------------

def test_si_el_codigo_no_existe_pide_confirmarlo_cifra_por_cifra(monkeypatch):
    monkeypatch.setattr(herramientas, "_fuente_al_dia", lambda f, t: None)
    monkeypatch.setattr(herramientas, "_cerrada_para_jarvis", lambda f: None)
    monkeypatch.setattr(fuentes, "buscar_en_tabla", lambda f, t, x, limite=8: [])

    assert "cifra por cifra" in herramientas.buscar_en_fuente("f1", "List_ProductosIA", "30789")
    assert "Prueba con menos palabras" in herramientas.buscar_en_fuente(
        "f1", "List_ProductosIA", "alambre azul")
