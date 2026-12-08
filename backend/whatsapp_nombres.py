"""Nombres y numeros para los chats de WhatsApp que Evolution deja sin ellos.

evolution_wa.chats ya toma el nombre de findChats y de la lista de contactos, pero hay
contactos que no tienen ninguno ahi. Lo que si queda es el nombre que la persona tiene
puesto en su propio WhatsApp (pushName), que viaja en cada mensaje que manda. Igual con
el numero: en los chats @lid WhatsApp lo esconde y solo viene en algunos mensajes
(remoteJidAlt). Aqui se guardan los dos por chat:

- al llegar un mensaje por el webhook (aprender), y
- con un barrido de los chats que siguen sin nombre (completar): se miran sus ultimos
  mensajes una vez y, si no hay nombre, no se vuelve a mirar hasta pasado un dia.

Solo nombres que la persona se puso ella misma: nada de la base de clientes ni de otros
datos (decision del 2026-12-03).
"""

import re
import time

from . import basedatos, evolution_wa, whatsapp_agenda

REINTENTO = 86400          # un chat sin nombre en sus mensajes se vuelve a mirar al dia
MAX_POR_VEZ = 10           # cuantos chats sin nombre se barren por llamada (el resto, en la siguiente)
MENSAJES_A_MIRAR = 50


def valido(nombre) -> str:
    """El nombre limpio, o '' si no sirve (vacio o solo el numero)."""
    limpio = str(nombre or "").strip()
    return "" if not limpio or re.fullmatch(r"[\d\s+()-]+", limpio) else limpio[:80]


def _guardar(con, instancia: str, jid: str, nombre: str, telefono: str = "") -> None:
    con.execute(
        "INSERT INTO whatsapp_nombres (instancia, jid, nombre, telefono, probado) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (instancia, jid) DO UPDATE SET nombre = COALESCE(excluded.nombre, nombre), "
        "telefono = COALESCE(excluded.telefono, telefono), probado = excluded.probado",
        (instancia, jid, nombre or None, telefono or None, time.time()))


def aprender(instancia: str, jid: str, nombre, telefono: str = "") -> None:
    """Un mensaje entrante trae el nombre de quien lo manda (y a veces su numero): se guarda."""
    nombre = valido(nombre)
    telefono = re.sub(r"\D", "", str(telefono or ""))
    if not (instancia and evolution_wa.es_chat_personal(jid) and (nombre or telefono)):
        return
    with basedatos.conexion() as con:
        _guardar(con, instancia, jid, nombre, telefono)


def _poner(chat: dict, nombre, telefono) -> None:
    """Completa lo que le falta al chat, sin pisar lo que ya trae."""
    if nombre and not chat.get("nombre"):
        chat["nombre"] = nombre
    if telefono and not chat.get("telefono"):
        chat["telefono"] = telefono


def completar(instancia: str, chats: list[dict]) -> list[dict]:
    """Pone nombre y numero a los chats que vienen sin ellos, y el nombre de la agenda del
    telefono de la persona si la sincronizo (whatsapp_agenda). Cambia la lista y la devuelve."""
    agenda = whatsapp_agenda.de_instancia(instancia)
    whatsapp_agenda.aplicar(chats, agenda)
    _completar(instancia, chats)
    return whatsapp_agenda.aplicar(chats, agenda)   # otra vez: el barrido pudo hallar numeros


def _completar(instancia: str, chats: list[dict]) -> list[dict]:
    faltan = [c for c in chats if not c.get("nombre") or not c.get("telefono")]
    if not faltan:
        return chats
    with basedatos.conexion() as con:
        guardados = {f["jid"]: (f["nombre"], f["telefono"], f["probado"]) for f in con.execute(
            "SELECT jid, nombre, telefono, probado FROM whatsapp_nombres WHERE instancia = ?", (instancia,))}
    por_barrer = []
    for chat in faltan:
        nombre, telefono, probado = guardados.get(chat["id"], (None, None, 0))
        _poner(chat, nombre, telefono)
        if (not chat.get("nombre") or not chat.get("telefono")) and time.time() - probado > REINTENTO:
            por_barrer.append(chat)
    hallados = {}
    for chat in por_barrer[:MAX_POR_VEZ]:
        try:
            mensajes = evolution_wa.mensajes(instancia, chat["id"], MENSAJES_A_MIRAR)
        except evolution_wa.ErrorEvolution:
            continue   # se intenta en la proxima llamada
        nombre = next((valido(m.get("nombre")) for m in reversed(mensajes)
                       if m.get("entrante") and valido(m.get("nombre"))), "")
        telefono = next((m["telefono"] for m in reversed(mensajes) if m.get("telefono")), "")
        hallados[chat["id"]] = (nombre, telefono)
        _poner(chat, nombre, telefono)
    if hallados:
        with basedatos.conexion() as con:
            for jid, (nombre, telefono) in hallados.items():
                _guardar(con, instancia, jid, nombre, telefono)
    return chats
