"""Leido / no leido de los correos dentro de Jarvis, de cada persona (pedido de Ed,
2026-12-16: «sistema de reads y unreads en los emails, asi sea solo interno»).

Aqui se guarda solo lo que la persona hizo en Jarvis: abrir un correo (en la pestaña
Correo o pidiendoselo a Jarvis) lo marca leido; «Marcar como no leido» lo deja sin
leer. Mientras un correo no tenga marca, manda lo que diga el proveedor, que se puede
leer con los permisos de solo lectura (Gmail: la etiqueta UNREAD; Outlook: isRead). Si
el proveedor no dice nada (Outlook por Zernio puede no traerlo), lo de los ultimos
DIAS_NUEVO dias empieza sin leer y lo anterior, leido. Despues de marcarlo en Jarvis,
gana la marca de Jarvis.

La marca es por correo (mensaje), no por hilo: si a un hilo leido le llega una
respuesta, ese correo nuevo no tiene marca y el hilo vuelve a salir sin leer. En
Outlook por Zernio la lista no trae los ids de cada correo: ahi la marca es del hilo
(mensaje = hilo) y vale para lo que habia cuando se marco; si entra algo despues,
vuelve a mandar el proveedor.

Cada persona ve y cambia solo lo suyo: todo va con su usuario_id, que pone el servidor
(la sesion o la herramienta), nunca el navegador ni el modelo. Lo de mas de
RETENCION_DIAS se borra (esos correos ya son viejos: sin marca salen como diga el
proveedor). Lo que habla con Gmail y Outlook esta en correos_sin_leer.py.
"""

import threading
import time
from collections.abc import Iterable

from . import basedatos

BUZONES = ("gmail", "outlook")
RETENCION_DIAS = 120
DIAS_NUEVO = 7
DIA_MS = 86_400_000
PODAR_CADA = 3600   # segundos
_TROZO = 400        # ids por consulta (SQLite acepta 999 parametros)

_candado = threading.Lock()
_ultima_poda = {"cuando": 0.0}


def ahora_ms() -> int:
    return int(time.time() * 1000)


def _buzon(buzon: str) -> str:
    if buzon not in BUZONES:
        raise ValueError(f"Buzon desconocido: {buzon}")
    return buzon


# --------------------------------------------------------------------------
# Guardar
# --------------------------------------------------------------------------

def marcar_pares(usuario_id: str, buzon: str, pares: Iterable[tuple[str, str]], leido: bool) -> int:
    """Marca leidos (o no) varios correos: pares (hilo, mensaje). Devuelve cuantos."""
    _buzon(buzon)
    ahora = ahora_ms()
    filas = [(usuario_id, buzon, str(m), str(h), 1 if leido else 0, ahora)
             for h, m in pares if h and m]
    if not filas:
        return 0
    with basedatos.conexion() as con:
        con.executemany(
            "INSERT INTO correos_leidos (usuario_id, buzon, mensaje, hilo, leido, marcado) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (usuario_id, buzon, mensaje) DO UPDATE SET "
            "hilo = excluded.hilo, leido = excluded.leido, marcado = excluded.marcado", filas)
    podar_si_toca()
    return len(filas)


def marcar(usuario_id: str, buzon: str, hilo: str, mensajes: Iterable[str], leido: bool) -> int:
    """Marca los correos de un hilo. Sin ids de correo (Zernio), la marca es del hilo."""
    ids = [str(m) for m in mensajes if m] or [hilo]
    return marcar_pares(usuario_id, buzon, [(hilo, m) for m in ids], leido)


def leer_marcados(usuario_id: str, buzon: str, hilos: Iterable[str]) -> int:
    """Los hilos que la persona habia dejado sin leer en Jarvis pasan a leidos (Marcar todo)."""
    _buzon(buzon)
    lista = [str(h) for h in hilos if h]
    cambiados = 0
    ahora = ahora_ms()
    with basedatos.conexion() as con:
        for i in range(0, len(lista), _TROZO):
            trozo = lista[i:i + _TROZO]
            marcas_ = ",".join("?" * len(trozo))
            cambiados += con.execute(
                f"UPDATE correos_leidos SET leido = 1, marcado = ? WHERE usuario_id = ? AND buzon = ? "
                f"AND leido = 0 AND hilo IN ({marcas_})", (ahora, usuario_id, buzon, *trozo)).rowcount
    return cambiados


def restaurar(usuario_id: str, buzon: str, antes: Iterable[tuple[str, str, bool | None]]) -> int:
    """Deja las marcas como estaban (Deshacer de «Marcar todo»): (hilo, mensaje, leido de
    antes); None = no tenia marca y se borra."""
    _buzon(buzon)
    antes = list(antes)
    ahora = ahora_ms()
    with basedatos.conexion() as con:
        for hilo, mensaje, leido in antes:
            if leido is None:
                con.execute("DELETE FROM correos_leidos WHERE usuario_id = ? AND buzon = ? AND mensaje = ?",
                            (usuario_id, buzon, mensaje))
            else:
                con.execute(
                    "INSERT INTO correos_leidos (usuario_id, buzon, mensaje, hilo, leido, marcado) "
                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (usuario_id, buzon, mensaje) DO UPDATE SET "
                    "hilo = excluded.hilo, leido = excluded.leido, marcado = excluded.marcado",
                    (usuario_id, buzon, mensaje, hilo, 1 if leido else 0, ahora))
    return len(antes)


def filas_sin_leer(usuario_id: str, buzon: str, hilos: Iterable[str]) -> list[tuple[str, str]]:
    """(hilo, mensaje) de lo que la persona dejo sin leer en Jarvis en esos hilos."""
    _buzon(buzon)
    lista = [str(h) for h in hilos if h]
    salida = []
    with basedatos.conexion() as con:
        for i in range(0, len(lista), _TROZO):
            trozo = lista[i:i + _TROZO]
            salida += [(f["hilo"], f["mensaje"]) for f in con.execute(
                f"SELECT hilo, mensaje FROM correos_leidos WHERE usuario_id = ? AND buzon = ? AND leido = 0 "
                f"AND hilo IN ({','.join('?' * len(trozo))})", (usuario_id, buzon, *trozo))]
    return salida


def olvidar_sin_leer(usuario_id: str, buzon: str, hilos: Iterable[str]) -> None:
    """Quita las marcas de «no leido» de esos hilos (se archivaron o borraron desde Jarvis):
    asi el contador de Recibidos no sigue contandolos."""
    _buzon(buzon)
    lista = [str(h) for h in hilos if h]
    with basedatos.conexion() as con:
        for i in range(0, len(lista), _TROZO):
            trozo = lista[i:i + _TROZO]
            con.execute(f"DELETE FROM correos_leidos WHERE usuario_id = ? AND buzon = ? AND leido = 0 "
                        f"AND hilo IN ({','.join('?' * len(trozo))})", (usuario_id, buzon, *trozo))


def podar(ahora: int | None = None) -> int:
    limite = (ahora or ahora_ms()) - RETENCION_DIAS * DIA_MS
    with basedatos.conexion() as con:
        return con.execute("DELETE FROM correos_leidos WHERE marcado < ?", (limite,)).rowcount


def podar_si_toca() -> None:
    with _candado:
        if time.time() - _ultima_poda["cuando"] < PODAR_CADA:
            return
        _ultima_poda["cuando"] = time.time()
    try:
        podar()
    except Exception as error:  # noqa: BLE001 - podar es un extra: no tumba la marca
        print(f"  correos_leidos: no se pudo podar ({type(error).__name__}).")


# --------------------------------------------------------------------------
# Leer
# --------------------------------------------------------------------------

def marcas(usuario_id: str, buzon: str, mensajes: Iterable[str]) -> dict[str, tuple[bool, int]]:
    """{id del correo: (leido, marcado en ms)} de los que tienen marca de esa persona."""
    _buzon(buzon)
    lista = list(dict.fromkeys(str(m) for m in mensajes if m))
    salida: dict[str, tuple[bool, int]] = {}
    with basedatos.conexion() as con:
        for i in range(0, len(lista), _TROZO):
            trozo = lista[i:i + _TROZO]
            for f in con.execute(
                    f"SELECT mensaje, leido, marcado FROM correos_leidos WHERE usuario_id = ? AND buzon = ? "
                    f"AND mensaje IN ({','.join('?' * len(trozo))})", (usuario_id, buzon, *trozo)):
                salida[f["mensaje"]] = (bool(f["leido"]), int(f["marcado"]))
    return salida


def hilos_sin_leer(usuario_id: str, buzon: str, limite: int = 20) -> list[str]:
    """Los hilos que la persona dejo sin leer en Jarvis (los mas recientes primero)."""
    _buzon(buzon)
    with basedatos.conexion() as con:
        return [f["hilo"] for f in con.execute(
            "SELECT hilo, MAX(marcado) AS cuando FROM correos_leidos WHERE usuario_id = ? AND buzon = ? "
            "AND leido = 0 GROUP BY hilo ORDER BY cuando DESC LIMIT ?", (usuario_id, buzon, limite))]


def version(usuario_id: str) -> str:
    """Cambia cada vez que la persona marca algo: la pestaña lo usa para enterarse de lo
    que se marco en otro aparato o desde el chat."""
    with basedatos.conexion() as con:
        f = con.execute("SELECT COUNT(*) AS n, COALESCE(MAX(marcado), 0) AS ultimo FROM correos_leidos "
                        "WHERE usuario_id = ?", (usuario_id,)).fetchone()
    return f"{f['n']}.{f['ultimo']}"


# --------------------------------------------------------------------------
# La regla
# --------------------------------------------------------------------------

def sin_leer_por_defecto(fecha_ms: int, ahora: int | None = None) -> bool:
    """Sin marca y sin dato del proveedor: lo de los ultimos DIAS_NUEVO dias, sin leer."""
    return bool(fecha_ms) and fecha_ms >= (ahora or ahora_ms()) - DIAS_NUEVO * DIA_MS


def no_leido(proveedor: bool | None, fecha_ms: int, marca: tuple[bool, int] | None,
             de_hilo: bool = False) -> bool:
    """Si un correo esta sin leer para la persona.

    `proveedor`: lo que dice Gmail/Outlook (None si no dice nada). `marca`: la de Jarvis.
    `de_hilo`: la marca es del hilo entero (Zernio): vale solo si no entro nada despues."""
    if marca is not None:
        leido, marcado = marca
        if not de_hilo or not fecha_ms or fecha_ms <= marcado:
            return not leido
    if proveedor is not None:
        return bool(proveedor)
    return sin_leer_por_defecto(fecha_ms)


def estado_de_mensajes(usuario_id: str, buzon: str, hilo: str, mensajes: list[dict]) -> dict[str, bool]:
    """{id: sin leer} de los correos de un hilo. Cada uno: {"id", "no_leido" (del proveedor
    o None), "fecha" (ms)}."""
    guardadas = marcas(usuario_id, buzon, [m["id"] for m in mensajes])
    return {m["id"]: no_leido(m.get("no_leido"), int(m.get("fecha") or 0), guardadas.get(m["id"]), m["id"] == hilo)
            for m in mensajes}


def aplicar(usuario_id: str, buzon: str, resumenes: list[dict]) -> list[dict]:
    """Pone en cada renglon de la lista su no_leido de Jarvis.

    Cada renglon trae `_mensajes` ([{"id", "no_leido", "fecha"}], lo arma quien pide la
    lista al proveedor); se quita aqui, no viaja al navegador. Un renglon sin `_mensajes`
    queda como venia."""
    guardadas = marcas(usuario_id, buzon, [m["id"] for r in resumenes for m in r.get("_mensajes") or []])
    for r in resumenes:
        mensajes = r.pop("_mensajes", None)
        if not mensajes:
            continue
        # el id del hilo como id de correo: la marca del hilo entero (Zernio; en Gmail el
        # primer correo tiene el id del hilo y ahi la condicion siempre se cumple)
        r["no_leido"] = any(no_leido(m.get("no_leido"), int(m.get("fecha") or 0), guardadas.get(m["id"]),
                                     m["id"] == r.get("id")) for m in mensajes)
    return resumenes
