"""El calendario de Outlook de cada persona dentro de Jarvis (/apps/calendario), por Zernio.

Entrega lo mismo que apps_calendario.py (Google) para que la vista no distinga: la lista
de calendarios, los eventos de un rango, crear, cambiar (uno o toda la serie), borrar y
responder invitaciones. Los ids de sus calendarios llevan «o:» delante, como los correos
de Outlook, y asi la ruta sabe con quien hablar.

Diferencias de Outlook que se cuidan aqui:
- La videollamada es de Teams, y su enlace vive dentro de la descripcion: cambiarla la
  borraria, por eso esos eventos llevan `descripcion_fija`.
- Un solo aviso por evento, y no se puede mover una serie entera a otro dia.
"""

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import zernio

PREFIJO = "o:"
EN_PARALELO = 6
PAGINAS = 10
RESPUESTAS = {"si": "accepted", "no": "declined", "quizas": "tentative"}
_ESTADO = {"accepted": "si", "declined": "no", "tentative": "quizas", "pending": "pendiente"}
# Outlook casi nunca dice el color de un calendario: uno distinto para cada uno.
COLORES = ("#0f6cbd", "#8764b8", "#038387", "#ca5010", "#7a7574")
# Outlook no marca cuales son de feriados: se sabe por el nombre que les pone.
FERIADOS = re.compile(r"\b(feriados?|festivos?|holidays?)\b", re.I)
VIDEO = {"teams": "Teams", "google_meet": "Google Meet"}


class NoSePuede(Exception):
    """Algo que Outlook no deja hacer, dicho para la persona."""


def es(calendario: str) -> bool:
    return calendario.startswith(PREFIJO)


def _crudo(calendario: str) -> str:
    return calendario.removeprefix(PREFIJO)


# --------------------------------------------------------------------------
# Leer
# --------------------------------------------------------------------------

def calendarios(cuenta_id: str) -> list[dict]:
    """Los calendarios de la persona, el principal primero."""
    datos = zernio._llamar("GET", "/calendar/calendars", params={"accountId": cuenta_id}).get("data") or []
    salida = []
    for c in sorted(datos, key=lambda c: (not c.get("primary"), (c.get("name") or "").lower())):
        color = c.get("color") or ""
        salida.append({
            "id": PREFIJO + str(c["id"]), "nombre": c.get("name") or "Calendario",
            "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else COLORES[len(salida) % len(COLORES)],
            "texto": "#ffffff", "principal": bool(c.get("primary")), "puede_editar": not c.get("readOnly"),
            "feriados": bool(FERIADOS.search(c.get("name") or "")),
        })
    return salida


def _normalizar(e: dict, calendario: str, puede_editar: bool, direccion: str) -> dict:
    """El evento de Zernio con la forma de apps_calendario._normalizar."""
    todo_el_dia = bool(e.get("allDay"))
    invitados, mi_respuesta, soy_yo = [], None, False
    for p in e.get("participants") or []:
        if p.get("resource"):
            continue
        estado = _ESTADO.get(p.get("status"), "pendiente")
        invitados.append({"correo": p.get("email"), "nombre": p.get("name"), "estado": estado,
                          "yo": bool(p.get("self")), "organizador": bool(p.get("organizer"))})
        if p.get("self"):
            mi_respuesta = estado
            soy_yo = bool(p.get("organizer"))
    organizador = (e.get("organizer") or {}).get("email") or ""
    soy_organizador = (soy_yo or not organizador or not invitados
                       or organizador.lower() == (direccion or "").lower())
    video = e.get("conferencing") or {}
    avisos = (e.get("reminders") or {}).get("overrides") or []
    corte = 10 if todo_el_dia else None
    return {
        "id": e.get("id"), "calendario": calendario, "titulo": e.get("title") or "(Sin título)",
        "inicio": (e.get("start") or "")[:corte], "fin": (e.get("end") or "")[:corte],
        "todo_el_dia": todo_el_dia, "ubicacion": e.get("location") or "", "descripcion": e.get("description") or "",
        "color": None, "meet": video.get("url"), "video": VIDEO.get(video.get("provider")),
        "descripcion_fija": bool(video.get("url")),
        "invitados": invitados, "mi_respuesta": mi_respuesta,
        "organizador": organizador or None, "soy_organizador": soy_organizador,
        "recurrente": e.get("masterEventId"), "puede_editar": bool(puede_editar and soy_organizador),
        "aviso_min": min((a.get("minutes", 0) for a in avisos), default=None), "enlace": e.get("htmlLink"),
    }


def eventos(cuenta_id: str, calendario: str, desde: str, hasta: str, zona: str, puede_editar: bool = True,
            direccion: str = "") -> tuple[list[dict], bool]:
    """(eventos entre dos momentos ISO, si son de una lectura vieja). Las repeticiones vienen
    desplegadas. Cuando Outlook no contesta, Zernio entrega lo ultimo que leyo (`stale`)."""
    vistos, salida, cursor, viejo = set(), [], None, False
    for _ in range(PAGINAS):
        datos = zernio._llamar("GET", "/calendar/events", params={
            "accountId": cuenta_id, "calendarId": _crudo(calendario), "from": desde, "to": hasta,
            "timezone": zona, "limit": "200", "cursor": cursor})
        viejo = viejo or bool(datos.get("stale"))
        for e in datos.get("data") or []:
            if e.get("id") in vistos or e.get("status") == "cancelled":   # el borde de una pagina se repite
                continue
            vistos.add(e.get("id"))
            salida.append(_normalizar(e, calendario, puede_editar, direccion))
        cursor = (datos.get("pagination") or {}).get("nextCursor")
        if not cursor:
            break
    return salida, viejo


def eventos_de(cuenta_id: str, calendarios_: list[tuple[str, bool]], desde: str, hasta: str, zona: str,
               direccion: str = "", fallidos: list[str] | None = None) -> tuple[list[dict], bool]:
    """Eventos de varios calendarios ((id, puede_editar)) en paralelo. El que falla queda en `fallidos`;
    si fallan todos, el error sale."""
    def uno(par):
        try:
            return eventos(cuenta_id, par[0], desde, hasta, zona, par[1], direccion)
        except zernio.ErrorZernio as error:
            return error

    with ThreadPoolExecutor(max_workers=EN_PARALELO) as grupo:
        partes = list(grupo.map(uno, calendarios_))
    errores = [p for p in partes if isinstance(p, Exception)]
    if errores and len(errores) == len(partes):
        raise errores[0]
    if fallidos is not None:
        fallidos += [c for (c, _), p in zip(calendarios_, partes) if isinstance(p, Exception)]
    buenas = [p for p in partes if not isinstance(p, Exception)]
    return [e for lista, _ in buenas for e in lista], any(viejo for _, viejo in buenas)


# --------------------------------------------------------------------------
# Escribir
# --------------------------------------------------------------------------

def _uno(cuenta_id: str, calendario: str, evento_id: str, zona: str) -> dict:
    return zernio._llamar("GET", f"/calendar/events/{zernio._id(evento_id)}", params={
        "accountId": cuenta_id, "calendarId": _crudo(calendario), "timezone": zona}).get("data") or {}


def _cuerpo(datos: dict) -> dict:
    """Los campos de Zernio para lo que vino (solo los presentes)."""
    cuerpo: dict = {}
    corte = 10 if datos.get("todo_el_dia") else None
    if "titulo" in datos:
        cuerpo["title"] = datos["titulo"] or "(Sin título)"
    if "inicio" in datos:
        cuerpo["start"] = datos["inicio"][:corte]
    if "fin" in datos:
        cuerpo["end"] = datos["fin"][:corte]
    if "todo_el_dia" in datos and ("inicio" in datos or "fin" in datos):
        cuerpo["allDay"] = bool(datos["todo_el_dia"])
    if "ubicacion" in datos:
        cuerpo["location"] = datos["ubicacion"] or ""
    if "descripcion" in datos:
        cuerpo["description"] = html.escape(datos["descripcion"] or "").replace("\n", "<br>")
    if "invitados" in datos:
        cuerpo["participants"] = [{"email": c.strip()} for c in datos["invitados"] if str(c).strip()]
    if datos.get("meet"):
        cuerpo["conferencing"] = "teams"
    if datos.get("aviso_min") is not None:
        cuerpo["reminders"] = {"useDefault": False,
                               "overrides": [{"method": "popup", "minutes": int(datos["aviso_min"])}]}
    return cuerpo


def crear(cuenta_id: str, calendario: str, datos: dict, zona: str, direccion: str = "") -> dict:
    cuerpo = {"accountId": cuenta_id, "calendarId": _crudo(calendario), "timezone": zona, **_cuerpo(datos)}
    e = zernio._llamar("POST", "/calendar/events", cuerpo=cuerpo).get("data") or {}
    return _normalizar(e, calendario, True, direccion)


def _hora(texto: str, zona: ZoneInfo) -> datetime:
    momento = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    return momento.astimezone(zona) if momento.tzinfo else momento.replace(tzinfo=zona)


def _dia(texto: str, zona: ZoneInfo) -> date:
    return date.fromisoformat(texto) if len(texto) == 10 else _hora(texto, zona).date()


def _correr_serie(cuerpo: dict, instancia: dict, madre: dict, zona: ZoneInfo) -> None:
    """La hora nueva de una repeticion, llevada a la serie: la madre se corre lo mismo."""
    todo_el_dia = bool(instancia.get("allDay"))
    if cuerpo.pop("allDay", todo_el_dia) != todo_el_dia:
        raise NoSePuede("En Outlook no se puede pasar toda la serie a todo el día (o al revés) desde Jarvis: "
                        "cambia solo este evento, o hazlo en Outlook.")
    if "start" in cuerpo and _dia(cuerpo["start"], zona) != _dia(instancia["start"], zona):
        raise NoSePuede("En Outlook no se puede mover toda la serie a otro día desde Jarvis: "
                        "mueve solo este evento, o hazlo en Outlook.")
    for clave in ("start", "end"):
        if clave not in cuerpo:
            continue
        if todo_el_dia:
            delta = date.fromisoformat(cuerpo[clave][:10]) - date.fromisoformat(instancia[clave][:10])
            cuerpo[clave] = (date.fromisoformat(madre[clave][:10]) + delta).isoformat()
        else:   # con la hora del reloj, para que un cambio de horario no la corra de mas
            delta = _hora(cuerpo[clave], zona).replace(tzinfo=None) - _hora(instancia[clave], zona).replace(tzinfo=None)
            cuerpo[clave] = (_hora(madre[clave], zona) + delta).isoformat()


def _conservar(nuevos: list[dict], actuales: list[dict], direccion: str) -> list[dict]:
    """La lista de invitados se manda entera: se conservan los datos de los que siguen y las
    salas (que la vista no muestra), y se quita a la propia persona, que es quien organiza."""
    de_antes = {(p.get("email") or "").lower(): p for p in actuales}
    propias = {(direccion or "").lower()} | {c for c, p in de_antes.items() if p.get("self")}
    salida = []
    for p in nuevos:
        correo = p["email"].lower()
        if correo in propias:
            continue
        antes = de_antes.get(correo) or {}
        salida.append({"email": p["email"], **{k: antes[k] for k in ("name", "optional") if antes.get(k)}})
    salida += [{k: p[k] for k in ("email", "name", "resource") if p.get(k)} for p in actuales if p.get("resource")]
    return salida


def cambiar(cuenta_id: str, calendario: str, evento_id: str, datos: dict, zona: str, todos: bool = False,
            direccion: str = "") -> dict:
    """Cambia un evento. Con `todos` y una repeticion, cambia la serie entera."""
    cuerpo = _cuerpo(datos)
    destino = evento_id
    if todos or "participants" in cuerpo or "description" in cuerpo:
        actual = _uno(cuenta_id, calendario, evento_id, zona)
        if "description" in cuerpo and (actual.get("conferencing") or {}).get("url"):
            raise NoSePuede("La descripción de una reunión con Teams se cambia en Outlook: ahí va su enlace.")
        if "participants" in cuerpo:
            cuerpo["participants"] = _conservar(cuerpo["participants"], actual.get("participants") or [], direccion)
        if todos and actual.get("masterEventId"):
            destino = actual["masterEventId"]
            if "start" in cuerpo or "end" in cuerpo:
                _correr_serie(cuerpo, actual, _uno(cuenta_id, calendario, destino, zona), ZoneInfo(zona))
    e = zernio._llamar("PATCH", f"/calendar/events/{zernio._id(destino)}", cuerpo={
        "accountId": cuenta_id, "calendarId": _crudo(calendario), **cuerpo}).get("data") or {}
    return _normalizar(e, calendario, True, direccion)


def borrar(cuenta_id: str, calendario: str, evento_id: str, zona: str, todos: bool = False) -> None:
    destino = evento_id
    if todos:
        destino = _uno(cuenta_id, calendario, evento_id, zona).get("masterEventId") or evento_id
    zernio._llamar("DELETE", f"/calendar/events/{zernio._id(destino)}",
                   params={"accountId": cuenta_id, "calendarId": _crudo(calendario)})


def responder(cuenta_id: str, calendario: str, evento_id: str, respuesta: str) -> dict:
    """Si/no/quizas a una invitacion. Outlook le avisa a quien la organiza."""
    if respuesta not in RESPUESTAS:
        raise ValueError("La respuesta tiene que ser si, no o quizas.")
    zernio._llamar("POST", f"/calendar/events/{zernio._id(evento_id)}/rsvp", cuerpo={
        "accountId": cuenta_id, "calendarId": _crudo(calendario), "status": RESPUESTAS[respuesta]})
    return {"mi_respuesta": respuesta}
