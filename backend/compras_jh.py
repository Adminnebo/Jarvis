"""Descubrir las tablas de compras de JH, para el Agente de compras de JH.

El agente necesita saber cada cuanto se pone una orden, cuando llega de verdad y
de que proveedor es cada producto. Esas tablas estan al dia en Nueva Data JH
(gemelo-kpi), que solo acepta la IP de este servidor, y todavia no sabemos sus
columnas. Esta ruta las muestra una vez: columnas, cuantas filas, desde y hasta
que fecha, y unas pocas filas de muestra.

Solo corre consultas fijas de solo lectura. Quien llama no manda nada: ni SQL ni
nombres de tabla. Es solo para quien administra Jarvis (acceso.exige_admin).
"""

import os
import re

from . import fuentes, puente_reactivacion

FUENTE = "JARVIS_COMPRAS_FUENTE"

# Las que el agente va a leer: se cuentan y se muestran.
TABLAS = ("List_ComprasIA", "List_OrdenComprasIA", "List_ProductosIA", "List_VentasxProductosIA")

# Otras que pueden tener proveedores, recepciones o traslados: solo sus columnas.
PISTAS = ("Compra", "Orden", "Proveed", "Suplid", "Recep", "Transfer", "Almacen", "Existen")

MUESTRA = 5
# (segundos para entrar, segundos por consulta): contar una tabla grande puede tardar.
ESPERAS = (15, 90)

_EN_TABLAS = ", ".join(f"'{t}'" for t in TABLAS)
_CON_PISTAS = " OR ".join(f"TABLE_NAME LIKE '%{p}%'" for p in PISTAS)

SQL_COLUMNAS = f"""
SELECT TABLE_NAME AS tabla, COLUMN_NAME AS columna, DATA_TYPE AS tipo
  FROM INFORMATION_SCHEMA.COLUMNS
 WHERE TABLE_NAME IN ({_EN_TABLAS}) OR {_CON_PISTAS}
 ORDER BY TABLE_NAME, ORDINAL_POSITION
"""

# Un nombre de columna que viene del esquema solo se usa si es una palabra simple.
_NOMBRE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def fuente() -> str:
    """La misma base que los otros puentes de JH, salvo que se diga otra."""
    return os.getenv(FUENTE, "").strip() or puente_reactivacion.FUENTE_POR_DEFECTO


def _columna_fecha(columnas: list[dict]) -> str | None:
    nombres = [c["nombre"] for c in columnas if _NOMBRE.match(c["nombre"])]
    return next((n for n in nombres if n.lower() == "fecha"), None)


def _resumen(id_fuente: str, tabla: str, columnas: list[dict]) -> dict:
    """Filas, rango de fechas y muestra de una de TABLAS. Si una consulta falla, lo dice y sigue."""
    fecha = _columna_fecha(columnas)
    resumen = {"tabla": tabla, "columnas": columnas, "filas": None, "desde": None, "hasta": None,
               "muestra": [], "error": None}
    try:
        if fecha:
            sql = f"SELECT COUNT(*) AS filas, MIN({fecha}) AS desde, MAX({fecha}) AS hasta FROM dbo.{tabla}"
        else:
            sql = f"SELECT COUNT(*) AS filas FROM dbo.{tabla}"
        fila = fuentes.consultar(id_fuente, sql, 1, esperas=ESPERAS)[0]
        resumen.update({k: fila.get(k) for k in ("filas", "desde", "hasta")})
        orden = f" ORDER BY {fecha} DESC" if fecha else ""
        resumen["muestra"] = fuentes.consultar(
            id_fuente, f"SELECT TOP {MUESTRA} * FROM dbo.{tabla}{orden}", MUESTRA, esperas=ESPERAS)
    except Exception as error:  # noqa: BLE001 - una tabla que falla no tapa a las demas
        print(f"  Compras JH: {tabla} fallo: {type(error).__name__}: {error}", flush=True)
        resumen["error"] = fuentes.explicar(error)
    return resumen


def descubrir() -> dict:
    """Columnas de las tablas de compras y vecinas; filas, fechas y muestra de las de TABLAS."""
    id_fuente = fuente()
    filas = fuentes.consultar(id_fuente, SQL_COLUMNAS, 5000, esperas=ESPERAS)

    columnas: dict[str, list[dict]] = {}
    for fila in filas:
        columnas.setdefault(fila["tabla"], []).append({"nombre": fila["columna"], "tipo": fila["tipo"]})

    tablas = [_resumen(id_fuente, t, columnas[t]) for t in TABLAS if t in columnas]
    faltan = [t for t in TABLAS if t not in columnas]
    otras = [{"tabla": t, "columnas": c} for t, c in columnas.items() if t not in TABLAS]
    return {"fuente": id_fuente, "tablas": tablas, "faltan": faltan, "otras": otras}
