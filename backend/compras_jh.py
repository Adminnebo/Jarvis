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


# --------------------------------------------------------------------------
# Perfil: las preguntas que el agente necesita contestadas con la data real
# --------------------------------------------------------------------------
# descubrir() dio las columnas. Faltan cosas que no salen de ahi: que es cada
# Empresa (sucursal o razon social), si las 4 columnas de inventario de
# List_ProductosIA suman el total, que quiere decir Procesada en las ordenes,
# si FechaEntrega es una promesa o un valor fijo, y cuanto tarda de verdad cada
# suplidor (orden -> factura de compra del mismo suplidor, codigo y empresa).
# Son consultas fijas que agrupan: no salen filas sueltas, salvo 5 de gastos.

DIAS = 365       # ventana para contar y medir
LLEGADA = 180    # una compra cuenta como la llegada de una orden si cae en estos dias

_DESDE = f"DATEADD(day, -{DIAS}, GETDATE())"

PERFIL = {
    "ventas_por_empresa": f"""
SELECT Empresa, IdEmpresa, COUNT(*) AS lineas, COUNT(DISTINCT Codigo) AS productos,
       SUM(TotalVenta) AS venta, MIN(Fecha) AS desde, MAX(Fecha) AS hasta
  FROM dbo.List_VentasxProductosIA
 WHERE Fecha >= {_DESDE}
 GROUP BY Empresa, IdEmpresa
 ORDER BY lineas DESC""",
    "ventas_por_usuario": f"""
SELECT TOP 40 Empresa, Usuario, zona, COUNT(*) AS lineas
  FROM dbo.List_VentasxProductosIA
 WHERE Fecha >= {_DESDE}
 GROUP BY Empresa, Usuario, zona
 ORDER BY lineas DESC""",
    "compras_por_empresa": f"""
SELECT Empresa, Pais, COUNT(*) AS lineas, COUNT(DISTINCT nFactura) AS facturas,
       COUNT(DISTINCT Suplidor) AS suplidores, SUM(SubTotalItem) AS monto
  FROM dbo.List_ComprasIA
 WHERE Fecha >= {_DESDE}
 GROUP BY Empresa, Pais
 ORDER BY monto DESC""",
    "ordenes_por_estado": f"""
SELECT Empresa, Procesada, Autorizada, COUNT(*) AS lineas, COUNT(DISTINCT sec) AS ordenes,
       SUM(SubTotalItem) AS monto, MIN(Fecha) AS desde, MAX(Fecha) AS hasta
  FROM dbo.List_OrdenComprasIA
 WHERE Fecha >= {_DESDE}
 GROUP BY Empresa, Procesada, Autorizada
 ORDER BY Empresa, Procesada, Autorizada""",
    "dias_de_entrega_prometidos": f"""
SELECT TOP 15 DATEDIFF(day, Fecha, FechaEntrega) AS dias, COUNT(*) AS lineas
  FROM dbo.List_OrdenComprasIA
 WHERE Fecha >= {_DESDE}
 GROUP BY DATEDIFF(day, Fecha, FechaEntrega)
 ORDER BY lineas DESC""",
    "inventario": """
SELECT COUNT(*) AS productos,
       SUM(CASE WHEN Inventario > 0 THEN 1 ELSE 0 END) AS con_inventario,
       SUM(CASE WHEN BajaRotacion = 1 THEN 1 ELSE 0 END) AS baja_rotacion,
       SUM(Inventario) AS total, SUM(JHLV) AS JHLV, SUM(JHSD) AS JHSD,
       SUM(JHPO) AS JHPO, SUM(JHBAPC) AS JHBAPC,
       SUM(CASE WHEN ABS(Inventario - (JHLV + JHSD + JHPO + JHBAPC)) > 0.01 THEN 1 ELSE 0 END)
           AS no_cuadran,
       SUM(Inventario * costo) AS valor
  FROM dbo.List_ProductosIA""",
    "traslados": f"""
SELECT Origen, Destino, COUNT(*) AS lineas, COUNT(DISTINCT nFactura) AS traslados,
       SUM(SubTotalItem) AS monto, MAX(Fecha) AS ultimo
  FROM dbo.List_TransferenciasIA
 WHERE Fecha >= {_DESDE}
 GROUP BY Origen, Destino
 ORDER BY lineas DESC""",
    "pedidos_de_clientes": """
SELECT Empresa, Estatus, COUNT(*) AS lineas, COUNT(DISTINCT sec) AS pedidos,
       SUM(SubTotalItem) AS monto, MIN(fecha) AS desde, MAX(fecha) AS hasta
  FROM dbo.List_OrdenVentasIA
 WHERE fecha >= DATEADD(day, -90, GETDATE())
 GROUP BY Empresa, Estatus
 ORDER BY lineas DESC""",
    "gastos_de_compras": f"""
SELECT Empresa, COUNT(*) AS lineas, COUNT(DISTINCT nFactura) AS facturas, SUM(SubTotalItem) AS monto
  FROM dbo.List_GastosComprasIA
 WHERE Fecha >= {_DESDE}
 GROUP BY Empresa""",
    "gastos_muestra": """
SELECT TOP 5 nFactura, NombreSuplidor, Fecha, Codigo, Descripcion, Cantidad, Costo, SubTotalItem, Empresa
  FROM dbo.List_GastosComprasIA
 ORDER BY Fecha DESC""",
    # Cada linea de orden autorizada contra las compras del mismo suplidor, codigo y
    # empresa que llegaron despues: la primera da el tiempo real; la suma, si llego todo.
    # Un join por igualdad (no un APPLY por linea) para que la base lo resuelva de una vez.
    "suplidores": f"""
WITH o AS (
    SELECT sec, CAST(Suplidor AS int) AS sup, NombreSuplidor, Pais, Empresa,
           RTRIM(LTRIM(Codigo)) AS cod, Fecha, Cantidad, SubTotalItem
      FROM dbo.List_OrdenComprasIA
     WHERE Autorizada = 1 AND Fecha >= {_DESDE} AND Fecha < DATEADD(day, -30, GETDATE())
), c AS (
    SELECT CAST(Suplidor AS int) AS sup, Empresa, RTRIM(LTRIM(Codigo)) AS cod, Fecha, Cantidad
      FROM dbo.List_ComprasIA
     WHERE Fecha >= {_DESDE}
), m AS (
    SELECT o.sec, o.sup, o.NombreSuplidor, o.Pais, o.cod, o.Fecha, o.Cantidad, o.SubTotalItem,
           MIN(c.Fecha) AS primera, ISNULL(SUM(c.Cantidad), 0) AS recibido
      FROM o
      LEFT JOIN c ON c.sup = o.sup AND c.Empresa = o.Empresa AND c.cod = o.cod
                 AND c.Fecha >= o.Fecha AND c.Fecha < DATEADD(day, {LLEGADA}, o.Fecha)
     GROUP BY o.sec, o.sup, o.NombreSuplidor, o.Pais, o.cod, o.Fecha, o.Cantidad, o.SubTotalItem
)
SELECT TOP 60 sup AS suplidor, MAX(NombreSuplidor) AS nombre, MAX(Pais) AS pais,
       COUNT(DISTINCT sec) AS ordenes, COUNT(*) AS lineas, SUM(SubTotalItem) AS monto,
       SUM(CASE WHEN primera IS NOT NULL THEN 1 ELSE 0 END) AS llegaron,
       AVG(CASE WHEN primera IS NOT NULL THEN DATEDIFF(day, Fecha, primera) * 1.0 END) AS dias_promedio,
       MIN(CASE WHEN primera IS NOT NULL THEN DATEDIFF(day, Fecha, primera) END) AS dias_min,
       MAX(CASE WHEN primera IS NOT NULL THEN DATEDIFF(day, Fecha, primera) END) AS dias_max,
       STDEV(CASE WHEN primera IS NOT NULL THEN DATEDIFF(day, Fecha, primera) * 1.0 END) AS dias_desv,
       SUM(CASE WHEN recibido >= Cantidad * 0.98 THEN 1 ELSE 0 END) AS completas,
       SUM(CASE WHEN recibido > 0 AND recibido < Cantidad * 0.98 THEN 1 ELSE 0 END) AS parciales
  FROM m
 GROUP BY sup
 ORDER BY monto DESC""",
}


def _una(id_fuente: str, nombre: str, sql: str) -> dict:
    """Corre una consulta del perfil. Si falla, lo dice y sigue con las demas."""
    import time

    inicio = time.monotonic()
    try:
        filas = fuentes.consultar(id_fuente, sql, 200, esperas=ESPERAS)
        error = None
    except Exception as falla:  # noqa: BLE001 - una consulta que falla no tapa a las demas
        print(f"  Compras JH: perfil {nombre} fallo: {type(falla).__name__}: {falla}", flush=True)
        filas, error = [], fuentes.explicar(falla)
    return {"filas": filas, "error": error, "segundos": round(time.monotonic() - inicio, 1)}


def perfil() -> dict:
    """Lo que hay que saber de la data real de JH antes de conectar el agente de compras."""
    from concurrent.futures import ThreadPoolExecutor

    id_fuente = fuente()
    # De a 4 a la vez: cada una puede tardar, y en fila no caben en lo que espera el navegador.
    with ThreadPoolExecutor(max_workers=4) as grupo:
        hechas = {nombre: grupo.submit(_una, id_fuente, nombre, sql) for nombre, sql in PERFIL.items()}
    return {"fuente": id_fuente, "dias": DIAS, **{nombre: f.result() for nombre, f in hechas.items()}}
