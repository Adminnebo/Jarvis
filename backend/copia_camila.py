"""Copia propia del catalogo del gemelo, para cuando el gemelo se recarga.

Nueva Data JH (gemelo) vacia y vuelve a llenar su vista de productos mas o menos cada
hora (visto a las :13-:18). Mientras tanto devuelve menos productos sin dar error. Para
no caer en esos minutos a la Base JH (con precios viejos), Jarvis guarda aqui una copia
del catalogo completo tomada con el gemelo estable, y el puente la usa:

- siempre dentro de la franja JARVIS_CAMILA_VENTANA (minutos de cada hora, por defecto
  "10-20"; "no" la apaga), y
- cuando el puente ve el gemelo incompleto o caido.

La copia es un SQLite en la carpeta de datos (sobrevive a los reinicios). Las consultas
de Camila vienen en el SQL de SQL Server: se traducen con sqlglot; si algo no se puede
traducir o falla, el puente va a la Base JH como antes. Decision de Ed, 2026-12-07.
"""

import os
import re
import sqlite3
import threading
import unicodedata
import time
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache

import sqlglot
from sqlglot import ErrorLevel, exp
from sqlglot.dialects.sqlite import SQLite

from . import fuentes, rutas

VENTANA = "JARVIS_CAMILA_VENTANA"
VENTANA_POR_DEFECTO = "10-20"
REFRESCAR = 15 * 60          # se renueva como mucho cada 15 min (fuera de la franja)
MAXIMA_EDAD = 3 * 3600       # una copia de mas de 3 h ya no se usa: mejor la Base JH
TABLA = "List_ProductosIA"
SQL_TODO = f"SELECT * FROM dbo.{TABLA}"
SQL_CONTEO = f"SELECT COUNT(*) AS n FROM dbo.{TABLA}"

_candado = threading.Lock()
_renovando = False
_ultimo_error: dict = {}


def archivo() -> str:
    return str(rutas.archivo("copia_catalogo_camila.db"))


# --------------------------------------------------------------------------
# Cuando se usa
# --------------------------------------------------------------------------
def ventana() -> tuple[int, int] | None:
    """(desde, hasta) en minutos de cada hora, o None si esta apagada."""
    texto = os.getenv(VENTANA, VENTANA_POR_DEFECTO).strip().lower()
    m = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})", texto)
    if not m:
        return None
    desde, hasta = int(m.group(1)), int(m.group(2))
    return (desde, hasta) if 0 <= desde < hasta <= 60 else None


def en_ventana(ahora: float | None = None) -> bool:
    franja = ventana()
    if not franja:
        return False
    minuto = time.localtime(ahora if ahora is not None else time.time()).tm_min
    return franja[0] <= minuto < franja[1]


def _info() -> dict | None:
    """{'cuando', 'filas'} de la copia guardada, o None si no hay."""
    try:
        with sqlite3.connect(f"file:{archivo()}?mode=ro", uri=True) as con:
            con.create_collation(COTEJO, _cotejo)
            cuando, filas = con.execute("SELECT cuando, filas FROM copia_info").fetchone()
            return {"cuando": float(cuando), "filas": int(filas)}
    except (sqlite3.Error, TypeError):
        return None


def edad() -> float | None:
    info = _info()
    return None if info is None else time.time() - info["cuando"]


def vigente() -> bool:
    e = edad()
    return e is not None and e < MAXIMA_EDAD


def estado() -> dict:
    info = _info()
    return {"ventana": "-".join(map(str, ventana())) if ventana() else None,
            "enVentana": en_ventana(),
            "copiaMinutos": None if info is None else round((time.time() - info["cuando"]) / 60, 1),
            "copiaFilas": None if info is None else info["filas"],
            "ultimoError": dict(_ultimo_error) or None}


# --------------------------------------------------------------------------
# Tomar la copia
# --------------------------------------------------------------------------
# Como compara y ordena SQL Server en español (Modern_Spanish_CI_AS): sin mayusculas ni
# minusculas, con acentos, y la ñ como letra aparte despues de la n.
COTEJO = "JH"


@lru_cache(maxsize=65536)
def _clave(texto: str) -> tuple[str, str]:
    minusculas = texto.casefold()
    base = unicodedata.normalize("NFD", minusculas.replace("ñ", "n\uffff"))
    base = "".join(c for c in base if not unicodedata.combining(c))
    return base, minusculas


def _cotejo(a: str, b: str) -> int:
    ka, kb = _clave(a), _clave(b)
    return (ka > kb) - (ka < kb)


def _valor(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, str):
        return v.rstrip()          # SQL Server compara sin los espacios del final
    if isinstance(v, (bytes, bytearray)):
        return None
    return v


def _tipo(valores) -> str:
    for v in valores:
        if v is None:
            continue
        if isinstance(v, bool) or isinstance(v, int):
            return "INTEGER"
        if isinstance(v, (float, Decimal)):
            return "REAL"
        return f"TEXT COLLATE {COTEJO}"
    return f"TEXT COLLATE {COTEJO}"


def guardar(filas: list[dict], destino: str | None = None, cuando: float | None = None) -> None:
    """Escribe la copia en un archivo nuevo y lo pone en su lugar de una vez."""
    destino = destino or archivo()
    columnas = list(filas[0].keys())
    tipos = {c: _tipo(f.get(c) for f in filas) for c in columnas}
    temporal = f"{destino}.nuevo"
    if os.path.exists(temporal):
        os.remove(temporal)
    with sqlite3.connect(temporal) as con:
        con.create_collation(COTEJO, _cotejo)
        definicion = ", ".join(f'"{c}" {tipos[c]}' for c in columnas)
        con.execute(f'CREATE TABLE "{TABLA}" ({definicion})')
        marcas = ", ".join("?" for _ in columnas)
        con.executemany(f'INSERT INTO "{TABLA}" VALUES ({marcas})',
                        ([_valor(f.get(c)) for c in columnas] for f in filas))
        con.execute("CREATE TABLE copia_info (cuando REAL, filas INTEGER)")
        con.execute("INSERT INTO copia_info VALUES (?, ?)", (cuando or time.time(), len(filas)))
    os.replace(temporal, destino)


def anotar_error(detalle: str) -> None:
    _ultimo_error.clear()
    _ultimo_error.update(cuando=time.time(), detalle=detalle)


def renovar(principal: str, minimo: int | None, esperas=(5, 60)) -> bool:
    """Baja el catalogo del gemelo y lo guarda si esta completo y no cambio mientras se bajaba."""
    filas = fuentes.consultar(principal, SQL_TODO, 30_000, esperas=esperas)
    despues = int(fuentes.consultar(principal, SQL_CONTEO, 1, esperas=esperas)[0]["n"])
    if not filas or len(filas) != despues or (minimo and len(filas) < minimo):
        anotar_error(f"copia descartada: {len(filas)} filas, conteo {despues}, minimo {minimo}")
        return False
    guardar(filas)
    return True


def renovar_si_toca(principal: str, minimo: int | None) -> None:
    """En un hilo aparte, si la copia es vieja y no estamos en la franja de la recarga."""
    global _renovando
    if en_ventana():
        return
    e = edad()
    if e is not None and e < REFRESCAR:
        return
    with _candado:
        if _renovando:
            return
        _renovando = True

    def trabajo():
        global _renovando
        try:
            if renovar(principal, minimo):
                print(f"  Copia de Camila: renovada ({_info()['filas']} productos).")
        except Exception as error:  # noqa: BLE001 - se intenta en la proxima
            anotar_error(f"renovar: {type(error).__name__}: {str(error)[:200]}")
            print(f"  Copia de Camila: no se pudo renovar ({type(error).__name__}).")
        finally:
            with _candado:
                _renovando = False

    threading.Thread(target=trabajo, daemon=True, name="copia-camila").start()


# --------------------------------------------------------------------------
# Consultar la copia
# --------------------------------------------------------------------------
class _SQLite(SQLite):
    """SQLite de sqlglot, aceptando WITH kw(a, b) AS (...), que SQLite si entiende."""

    class Generator(SQLite.Generator):
        def tablealias_sql(self, expression: exp.TableAlias) -> str:
            if expression.columns and isinstance(expression.parent, exp.CTE):
                columnas = self.expressions(expression, key="columns", flat=True)
                return f"{self.sql(expression, 'this')}({columnas})"
            return super().tablealias_sql(expression)


def traducir(sql: str) -> str:
    """SQL de SQL Server -> SQLite. ValueError si algo no tiene traduccion segura."""
    try:
        arbol = sqlglot.parse_one(sql, read="tsql")
        # (VALUES ...) v(a, b): SQLite no le pone nombre a las columnas de VALUES; se
        # envuelve en SELECT column1 AS a, column2 AS b FROM (VALUES ...).
        for valores in list(arbol.find_all(exp.Values)):
            alias = valores.args.get("alias")
            if alias is None or not alias.columns:
                continue
            nombres = [c.name for c in alias.columns]
            sin_alias = valores.copy()
            sin_alias.set("alias", None)
            seleccion = exp.select(*[exp.alias_(exp.column(f"column{i + 1}"), n)
                                     for i, n in enumerate(nombres)]).from_(sin_alias)
            valores.replace(exp.Subquery(this=seleccion, alias=exp.TableAlias(this=alias.this.copy())))
        # En SQL Server '+' tambien junta textos ('%' + Marca + '%'); en SQLite es '||'.
        # De adentro hacia afuera, para que 'a' + b + c quede a || b || c.
        for suma in reversed(list(arbol.find_all(exp.Add))):
            lados = (suma.left, suma.right)
            if any((isinstance(x, exp.Literal) and x.is_string) or isinstance(x, exp.DPipe) for x in lados):
                suma.replace(exp.DPipe(this=suma.left, expression=suma.right))
        # ORDER BY con el orden del español. A los numeros no les cambia nada, y en SQLite
        # el resultado de una funcion (LTRIM(Dpto)) no hereda el cotejo de la columna.
        for orden in list(arbol.find_all(exp.Ordered)):
            if not isinstance(orden.this, exp.Collate):
                orden.set("this", exp.Collate(this=orden.this.copy(), expression=exp.var(COTEJO)))
        return arbol.sql(dialect=_SQLite, unsupported_level=ErrorLevel.RAISE)
    except Exception as error:  # noqa: BLE001 - sin traduccion, al respaldo
        raise ValueError(f"no se puede traducir: {type(error).__name__}: {str(error)[:150]}") from error


@lru_cache(maxsize=4096)
def _patron(patron: str) -> re.Pattern:
    """Un LIKE de SQL Server (%, _, [abc], [^abc]) como expresion regular sin mayusculas."""
    partes, i = [], 0
    while i < len(patron):
        c = patron[i]
        if c == "%":
            partes.append(".*")
        elif c == "_":
            partes.append(".")
        elif c == "[" and "]" in patron[i + 1:]:
            fin = patron.index("]", i + 1)
            dentro = patron[i + 1:fin]
            negado = dentro.startswith("^")
            dentro = dentro[1:] if negado else dentro
            partes.append("[" + ("^" if negado else "") + dentro.replace("\\", "\\\\") + "]")
            i = fin
        else:
            partes.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(partes) + "$", re.IGNORECASE | re.DOTALL)


@lru_cache(maxsize=4096)
def _contiene(patron: str) -> str | None:
    """'%texto%' sin otros comodines -> 'texto' en minusculas, para buscar sin regex."""
    if len(patron) >= 2 and patron[0] == patron[-1] == "%" and not re.search(r"[%_\[]", patron[1:-1]):
        return patron[1:-1].casefold()
    return None


def _like(patron, valor, escape=None):
    if patron is None or valor is None:
        return None
    patron, valor = str(patron), str(valor)
    texto = _contiene(patron)
    if texto is not None:
        return 1 if texto in valor.casefold() else 0
    try:
        return 1 if _patron(patron).match(valor) else 0
    except re.error:
        return 0


def consultar(sql: str, limite: int) -> list[dict]:
    """Corre la consulta (ya validada por el puente) en la copia. Lanza si no se puede."""
    traducida = traducir(sql)
    con = sqlite3.connect("file::memory:", uri=True)
    try:
        con.create_collation(COTEJO, _cotejo)
        con.execute("ATTACH DATABASE ? AS dbo", (f"file:{archivo()}?mode=ro",))
        con.create_function("like", 2, _like, deterministic=True)
        con.create_function("like", 3, _like, deterministic=True)
        cursor = con.execute(traducida)
        nombres = [d[0] for d in cursor.description]
        return [dict(zip(nombres, fila)) for fila in cursor.fetchmany(limite)]
    finally:
        con.close()
