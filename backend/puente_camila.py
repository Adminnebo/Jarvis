"""Puente de Camila (los bots de JH en n8n) hacia Nueva Data JH, con la Base JH de respaldo.

Nueva Data JH (gemelo-kpi) tiene los precios y costos al dia, pero solo acepta
conexiones de este servidor; el n8n de Camila corre en otro. Aqui n8n manda la
consulta de productos que antes corria directo en la Base JH (la herramienta
dbo.list_precios y los nodos fijos de generar_cotizacion) y recibe las filas,
igual que las daba el nodo de SQL Server.

- Entra con su propia clave (JARVIS_CAMILA_CLAVE) en Authorization: Bearer; sin
  la variable la ruta responde como si no existiera.
- Solo lecturas sobre las vistas de productos y clientes (TABLAS): nada de
  escribir, ni otras tablas, ni otra base.
- Corre primero en JARVIS_CAMILA_FUENTE (Nueva Data JH). Si falla (la oficina de
  JH sin internet, una demora, una columna que alli no esta) corre la misma
  consulta en JARVIS_CAMILA_RESPALDO (Base JH) y Camila no se entera. Despues de
  una caida de conexion no se vuelve a probar el gemelo hasta pasado PAUSA, para
  no hacer esperar a cada cliente (decision de Ed, 2026-12-07).
"""

import hmac
import os
import re
import threading
import time

from . import fuentes

CLAVE = "JARVIS_CAMILA_CLAVE"
FUENTE = "JARVIS_CAMILA_FUENTE"
RESPALDO = "JARVIS_CAMILA_RESPALDO"
FUENTE_POR_DEFECTO = "89e5caf5"    # Nueva Data JH (gemelo-kpi, base sim)
RESPALDO_POR_DEFECTO = "656ef47a"  # Base JH (sql5045, la de siempre de Camila)

# Las vistas que lee Camila. Son iguales en las dos bases (mismas columnas; la
# de clientes tiene 5 de mas en la Base JH: si se piden, responde el respaldo).
TABLAS = {"list_productosia", "list_clientesia"}
# Funciones que pueden ir en un FROM sin leer ninguna tabla.
FUNCIONES_DE_TABLA = {"string_split", "openjson"}

# El catalogo entero son ~14.000 productos (Product Query (Voice) lo pide todo).
LIMITE = 20_000
MAXIMO_SQL = 50_000
# El gemelo tarda ~0,4 s; si no entra en 5 s o una consulta pasa de 20 s, al respaldo.
ESPERAS = (5, 20)
PAUSA = 60

# Fuera de un texto no hay razon para nada de esto en una consulta de productos.
PROHIBIDO = re.compile(
    r"\b(into|openrowset|opendatasource|openquery|openxml|waitfor|declare|set|use|"
    r"dbcc|bulk|backup|restore|shutdown|kill|reconfigure|sys|information_schema)\b|@",
    re.IGNORECASE,
)
_FIN_DEL_FROM = {
    "where", "group", "order", "having", "union", "except", "intersect", "on", "option",
    "join", "inner", "left", "right", "full", "outer", "cross", "pivot", "unpivot", "for",
    "select",
}
_PARTE = r"(?:\[[^\]]*\]|\"[^\"]*\"|[A-Za-z_#][\w#$]*)"
_TOKEN = re.compile(rf"{_PARTE}(?:\s*\.\s*{_PARTE})*|[(),]|\S")


def clave() -> str:
    return os.getenv(CLAVE, "").strip()


def configurado() -> bool:
    return bool(clave())


def clave_valida(recibida: str | None) -> bool:
    """Compara en tiempo constante: la clave no se adivina midiendo demoras."""
    esperada = clave()
    if not esperada or not recibida:
        return False
    return hmac.compare_digest(esperada.encode(), recibida.strip().encode())


def fuente() -> str:
    return os.getenv(FUENTE, "").strip() or FUENTE_POR_DEFECTO


def respaldo() -> str:
    return os.getenv(RESPALDO, "").strip() or RESPALDO_POR_DEFECTO


# --------------------------------------------------------------------------
# Que consultas se aceptan
# --------------------------------------------------------------------------
def _sin_textos(sql: str) -> str:
    """Sin comentarios y con cada texto ('...', N'...') vacio: lo que queda es la consulta."""
    sql = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"N?'(?:[^']|'')*'", "''", sql)


def _nombre(token: str) -> list[str]:
    """dbo.[List_ProductosIA] -> ['dbo', 'list_productosia']."""
    partes = re.split(r"\s*\.\s*", token)
    return [p.strip().strip('[]"').lower() for p in partes]


def _ctes(sql: str) -> set[str]:
    return {n.lower() for n in re.findall(
        r"(?:\bwith\b|,)\s*\[?([A-Za-z_]\w*)\]?\s*(?:\([^()]*\))?\s*\bas\s*\(", sql, re.IGNORECASE)}


def tablas_de(sql: str) -> list[list[str]]:
    """Lo que la consulta lee en sus FROM, JOIN y APPLY (con las comas de un FROM).

    Recorre los tokens llevando la cuenta de los parentesis: en cada nivel
    recuerda si esta en la lista de un FROM, y tras FROM, JOIN, APPLY o una coma
    de esa lista lo que sigue es una tabla (o un parentesis: una subconsulta, que
    se revisa sola al recorrerla).
    """
    tokens = _TOKEN.findall(sql)
    leidas: list[list[str]] = []
    en_from: dict[int, bool] = {}
    nivel, espera_tabla = 0, False
    for i, token in enumerate(tokens):
        bajo = token.lower()
        if token == "(":
            espera_tabla = False
            nivel += 1
            en_from[nivel] = False
            continue
        if token == ")":
            en_from.pop(nivel, None)
            nivel = max(0, nivel - 1)
            continue
        if espera_tabla:
            espera_tabla = False
            siguiente = tokens[i + 1] if i + 1 < len(tokens) else ""
            if siguiente == "(":
                # Una funcion en el FROM: solo las que no leen tablas.
                leidas.append(["()"] if bajo in FUNCIONES_DE_TABLA else _nombre(token) + ["()"])
            else:
                leidas.append(_nombre(token))
            continue
        if bajo in ("from", "join", "apply"):
            espera_tabla = True
            en_from[nivel] = True
        elif token == "," and en_from.get(nivel):
            espera_tabla = True
        elif bajo in _FIN_DEL_FROM:
            en_from[nivel] = False
    return leidas


def validar(sql) -> str:
    """La consulta limpia, o ValueError con lo que no se acepta."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("Falta la consulta (sql).")
    if len(sql) > MAXIMO_SQL:
        raise ValueError("La consulta es demasiado larga.")
    sql = sql.strip()
    fuentes.validar_solo_lectura(sql)
    limpia = _sin_textos(sql)
    prohibido = PROHIBIDO.search(limpia)
    if prohibido:
        raise ValueError(f"'{prohibido.group()}' no se permite en este puente.")
    # dbo.algo(...) en cualquier parte es una funcion de la base, que puede leer lo que sea.
    tokens = _TOKEN.findall(limpia)
    for token, siguiente in zip(tokens, tokens[1:] + [""]):
        if siguiente == "(" and "." in token:
            raise ValueError(f"La funcion '{token}' no se permite en este puente.")
    propias = _ctes(limpia)
    # Sin FROM (p. ej. la consulta vacia de "ITBIS desde la base") no lee nada: se acepta.
    for partes in tablas_de(limpia):
        if partes == ["()"]:
            continue
        if partes[-1] == "()":
            raise ValueError(f"La funcion '{'.'.join(partes[:-1])}' no se permite en el FROM.")
        if len(partes) == 1 and partes[0] in propias:
            continue
        if len(partes) > 2 or (len(partes) == 2 and partes[0] != "dbo") or partes[-1] not in TABLAS:
            raise ValueError(
                f"Solo se pueden leer {', '.join(sorted(TABLAS))}; no '{'.'.join(partes)}'.")
    return sql


# --------------------------------------------------------------------------
# Correr con respaldo
# --------------------------------------------------------------------------
_candado = threading.Lock()
_gemelo_caido_hasta = 0.0
_cuentas = {"gemelo": 0, "respaldo": 0, "fallos": 0}
_ultimo_problema: dict = {}


def _es_de_conexion(error: Exception) -> bool:
    """Una caida o demora (no una consulta mal escrita): conviene dejar de probar un rato."""
    if isinstance(error, (OSError, TimeoutError)) or type(error).__name__ == "InterfaceError":
        return True
    texto = str(error).lower()
    # FreeTDS: 20002 login, 20003 demora, 20004/20006 lectura/escritura, 20009 sin servidor,
    # 20017 corte, 20047 conexion muerta. (20018 es "error de SQL Server": la consulta.)
    return bool(re.search(r"\b200(?:02|03|04|06|09|17|47)\b", texto)) or any(
        m in texto for m in ("timed out", "timeout", "unable to connect", "connection", "eof"))


def _anotar(que: str, problema: dict | None = None) -> None:
    with _candado:
        _cuentas[que] += 1
        if problema:
            _ultimo_problema.clear()
            _ultimo_problema.update(problema, cuando=time.time())


def estado() -> dict:
    with _candado:
        caido = max(0, round(_gemelo_caido_hasta - time.time()))
        return {"cuentas": dict(_cuentas), "gemeloEnPausaSegundos": caido,
                "ultimoProblema": dict(_ultimo_problema) or None}


def _detalle(error: Exception) -> str:
    """El mensaje de la base sin la parte de DB-Lib (que repite el servidor)."""
    texto = str(error)
    m = re.search(r"""b(['"])(.*?)(?:DB-Lib error|\1\))""", texto, re.DOTALL)
    return re.sub(r"\s+", " ", (m.group(2) if m else texto)).strip()[:300]


class ConsultaMala(Exception):
    """La consulta fallo en las dos bases por como esta escrita: se le dice a quien la mando."""


def consultar(sql: str) -> tuple[list[dict], str]:
    """(filas, 'gemelo' | 'respaldo'). ConsultaMala o la excepcion del respaldo si fallan las dos."""
    global _gemelo_caido_hasta
    sql = validar(sql)
    problema = None
    if time.time() >= _gemelo_caido_hasta:
        inicio = time.time()
        try:
            filas = fuentes.consultar(fuente(), sql, LIMITE, esperas=ESPERAS)
        except Exception as error:  # noqa: BLE001 - cualquier falla pasa al respaldo
            de_conexion = _es_de_conexion(error)
            if de_conexion:
                with _candado:
                    _gemelo_caido_hasta = time.time() + PAUSA
            problema = {"donde": "gemelo", "tipo": type(error).__name__,
                        "conexion": de_conexion, "detalle": _detalle(error)}
            print(f"  Puente de Camila: el gemelo fallo en {time.time() - inicio:.1f} s "
                  f"({type(error).__name__}: {_detalle(error)}); va la Base JH"
                  + (f" y no se prueba el gemelo por {PAUSA} s." if de_conexion else "."))
        else:
            _anotar("gemelo")
            return filas, "gemelo"

    try:
        filas = fuentes.consultar(respaldo(), sql, LIMITE)
    except Exception as error:  # noqa: BLE001
        _anotar("fallos", {"donde": "respaldo", "tipo": type(error).__name__,
                           "conexion": _es_de_conexion(error), "detalle": _detalle(error)})
        print(f"  Puente de Camila: la Base JH tambien fallo ({type(error).__name__}: {_detalle(error)}).")
        if not _es_de_conexion(error):
            raise ConsultaMala(_detalle(error)) from error
        raise
    _anotar("respaldo", problema)
    return filas, "respaldo"


def reiniciar() -> None:
    """Para las pruebas: sin pausa ni cuentas."""
    global _gemelo_caido_hasta
    with _candado:
        _gemelo_caido_hasta = 0.0
        for k in _cuentas:
            _cuentas[k] = 0
        _ultimo_problema.clear()
