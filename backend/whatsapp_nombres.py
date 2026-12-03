"""Nombres para los chats de WhatsApp que Evolution deja sin nombre.

evolution_wa.chats ya toma el nombre de findChats y de la lista de contactos, pero hay
contactos que no tienen ninguno ahi. Lo que si queda es el nombre que la persona tiene
puesto en su propio WhatsApp (pushName), que viaja en cada mensaje que manda. Aqui se
guarda ese nombre por chat:

- al llegar un mensaje por el webhook (aprender), y
- con un barrido de los chats que siguen sin nombre (completar): se miran sus ultimos
  mensajes una vez y, si no hay nombre, no se vuelve a mirar hasta pasado un dia.

Solo nombres que la persona se puso ella misma: nada de la base de clientes ni de otros
datos (decision del 2026-12-03).
"""

import re
import time

from . import basedatos, evolution_wa

REINTENTO = 86400          # un chat sin nombre en sus mensajes se vuelve a mirar al dia
MAX_POR_VEZ = 10           # cuantos chats sin nombre se barren por llamada (el resto, en la siguiente)
MENSAJES_A_MIRAR = 50


def valido(nombre) -> str:
    """El nombre limpio, o '' si no sirve (vacio o solo el numero)."""
    limpio = str(nombre or "").strip()
    return "" if not limpio or re.fullmatch(r"[\d\s+()-]+", limpio) else limpio[:80]


def _guardar(con, instancia: str, jid: str, nombre: str) -> None:
    con.execute(
        "INSERT INTO whatsapp_nombres (instancia, jid, nombre, probado) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (instancia, jid) DO UPDATE SET nombre = COALESCE(excluded.nombre, nombre), "
        "probado = excluded.probado",
        (instancia, jid, nombre or None, time.time()))


def aprender(instancia: str, jid: str, nombre) -> None:
    """Un mensaje entrante trae el nombre de quien lo manda: se guarda para su chat."""
    nombre = valido(nombre)
    if not (instancia and evolution_wa.es_chat_personal(jid) and nombre):
        return
    with basedatos.conexion() as con:
        _guardar(con, instancia, jid, nombre)


def completar(instancia: str, chats: list[dict]) -> list[dict]:
    """Pone nombre a los chats que vienen sin el. Cambia la lista y la devuelve."""
    faltan = [c for c in chats if not c.get("nombre")]
    if not faltan:
        return chats
    with basedatos.conexion() as con:
        guardados = {f["jid"]: (f["nombre"], f["probado"]) for f in con.execute(
            "SELECT jid, nombre, probado FROM whatsapp_nombres WHERE instancia = ?", (instancia,))}
    por_barrer = []
    for chat in faltan:
        nombre, probado = guardados.get(chat["id"], (None, 0))
        if nombre:
            chat["nombre"] = nombre
        elif time.time() - probado > REINTENTO:
            por_barrer.append(chat)
    hallados = {}
    for chat in por_barrer[:MAX_POR_VEZ]:
        try:
            mensajes = evolution_wa.mensajes(instancia, chat["id"], MENSAJES_A_MIRAR)
        except evolution_wa.ErrorEvolution:
            continue   # se intenta en la proxima llamada
        nombre = next((valido(m.get("nombre")) for m in reversed(mensajes)
                       if m.get("entrante") and valido(m.get("nombre"))), "")
        hallados[chat["id"]] = nombre
        if nombre:
            chat["nombre"] = nombre
    if hallados:
        with basedatos.conexion() as con:
            for jid, nombre in hallados.items():
                _guardar(con, instancia, jid, nombre)
    return chats
