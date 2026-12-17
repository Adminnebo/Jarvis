"""Las notificaciones del telefono (APK v6, AvisosServicio): los avisos de WhatsApp sin ver.

El servicio de Android queda conectado a /api/avisos/telefono (Server-Sent Events) y
recibe la lista entera de avisos de WhatsApp sin ver cada vez que cambia. Con esa lista
muestra lo nuevo y quita de la barra lo que ya no esta: un aviso deja de estar cuando
queda visto, y queda visto al leer ese chat (en el WhatsApp del telefono, que Evolution
cuenta con un READ, o en Jarvis) o al tocar la notificacion.

Mandar la lista entera (y no "lo nuevo") hace que reconectar sea solo volver a mirar.
Decision de Ed (2026-12-08): solo los avisos importantes de WhatsApp, no cada mensaje.
Jarvis pasivo (2026-12-16): tambien lo que Jarvis le entrega a la persona (entrega.py: el
resumen «Al día», recordatorios) si ella dejo encendido el canal del telefono. Esos llevan
"canal": "jarvis" y un id que empieza con «jv».
Reuniones (2026-12-17): el aviso de una reunion que empieza (calendario.py, Google u Outlook)
tambien va al telefono, con el mismo canal del telefono de entrega.py. Lleva "canal": "jarvis",
"tipo": "reunion" y jid vacio: al tocarlo, la web abre el Calendario.
"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone

from . import basedatos, entrega, whatsapp_agenda

DIAS = 2              # lo mas viejo que se notifica
MAXIMO = 20
REVISAR_CADA = 3.0    # segundos entre miradas a la base
LATIDO = 40.0         # el telefono corta si no oye nada en 100 s


def pendientes(usuario_id: str) -> list[dict]:
    """Los avisos de WhatsApp sin ver de los ultimos dias, el mas nuevo primero."""
    desde = (datetime.now(timezone.utc) - timedelta(days=DIAS)).isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute(
            "SELECT id, hilo, remitente, resumen, creado FROM avisos WHERE usuario_id = ? AND app = 'whatsapp' "
            "AND visto = 0 AND creado >= ? ORDER BY creado DESC LIMIT ?", (usuario_id, desde, MAXIMO))]
    agenda = whatsapp_agenda.nombres(usuario_id) if filas else {}
    salida = []
    for f in filas:
        remitente = str(f["remitente"] or "")
        telefono = re.search(r"\(\+(\d+)\)\s*$", remitente)
        nombre = None
        for clave in (whatsapp_agenda.normalizar(telefono.group(1)) if telefono else "", f["hilo"]):
            if clave and clave in agenda:
                nombre = agenda[clave]
                break
        if not nombre:
            nombre = re.sub(r"\s*\(\+\d+\)\s*$", "", remitente).strip() or "WhatsApp"
        salida.append({"id": f["id"], "jid": f["hilo"], "nombre": nombre,
                       "texto": str(f["resumen"] or "")[:300], "creado": f["creado"]})
    salida += entrega.para_el_telefono(usuario_id, dias=DIAS, maximo=MAXIMO)
    salida += reuniones_para_el_telefono(usuario_id)
    salida.sort(key=lambda a: a["creado"], reverse=True)
    return salida[:MAXIMO]


def texto_de_reunion(resumen: str) -> str:
    """El resumen de la campanita sin los enlaces (Grabar / No grabar): en la barra no se tocan."""
    lineas = [l for l in str(resumen or "").splitlines() if "http" not in l]
    return "\n".join(lineas).strip()[:300]


def reuniones_para_el_telefono(usuario_id: str) -> list[dict]:
    """Los avisos de reuniones sin ver, si la persona dejo encendido el canal del telefono."""
    if not entrega.canales(usuario_id)["telefono"]:
        return []
    # Una reunion que ya empezo hace rato no sirve en la barra: solo las de las ultimas 3 horas.
    desde = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT id, remitente, resumen, creado FROM avisos WHERE usuario_id = ? AND tipo = 'reunion' "
            "AND visto = 0 AND creado >= ? ORDER BY creado DESC LIMIT ?", (usuario_id, desde, MAXIMO)).fetchall()
    return [{"id": f["id"], "jid": "", "nombre": f"📅 {f['remitente'] or 'Reunión'}",
             "texto": texto_de_reunion(f["resumen"]), "creado": f["creado"], "canal": "jarvis",
             "tipo": "reunion"} for f in filas]


def vistos_del_chat(usuario_id: str, jid: str) -> int:
    """Marca vistos los avisos de WhatsApp de un chat (se leyo). Devuelve cuantos."""
    if not jid:
        return 0
    with basedatos.conexion() as con:
        return con.execute("UPDATE avisos SET visto = 1 WHERE usuario_id = ? AND app = 'whatsapp' "
                           "AND hilo = ? AND visto = 0", (usuario_id, jid)).rowcount


async def flujo(usuario_id: str, peticion, revisar: float = REVISAR_CADA, latido: float = LATIDO):
    """Server-Sent Events: la lista cada vez que cambia (y la primera vez siempre)."""
    anterior = None
    callado = 0.0
    while not await peticion.is_disconnected():
        lista = await asyncio.to_thread(pendientes, usuario_id)
        if lista != anterior:
            anterior = lista
            callado = 0.0
            yield f"data: {json.dumps({'avisos': lista}, ensure_ascii=False)}\n\n"
        elif callado >= latido:
            callado = 0.0
            yield ": latido\n\n"
        await asyncio.sleep(revisar)
        callado += revisar
