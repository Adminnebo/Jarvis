"""La pestaña Meet (/apps/meet) y la herramienta crear_videollamada: las proximas reuniones
con videollamada de la persona (Meet, Teams, Zoom) y crear un Google Meet o un Teams al
momento o para luego.

No guarda nada: los eventos se piden cada vez a Google Calendar (con el token del Gmail
de la persona y el permiso calendar.events que ya tiene) y a Outlook (Zernio). Un Meet
nuevo es un evento del calendario con conferenceData (createRequest hangoutsMeet): asi
no hace falta ningun permiso nuevo de Google. Un Teams nuevo es un evento de su Outlook por
Zernio con conferencing "teams" (si su cuenta de Microsoft no tiene Teams, el evento vuelve
sin enlace y se dice asi). Zernio no tiene chats de Teams: solo reuniones.

Google no deja abrir Meet dentro de un marco (X-Frame-Options), asi que la pestaña lo
abre en una ventana aparte. Lo grabado (el bot de Meet, las presenciales, la sala) sigue
en /apps/reuniones: esta pestaña es para entrar y crear, aquella para lo que quedo.
"""

import re
import time
from datetime import datetime, timedelta
from email.utils import getaddresses
from zoneinfo import ZoneInfo

from . import apps_calendario, calendario, confirmacion, gmail, integraciones
from .google_calendario import ErrorGoogleCalendario, _api

DIAS = 7                 # cuanto hacia adelante mira la lista
ATRAS = timedelta(hours=8)   # para que salga la que ya empezo y sigue en curso
MAX_REUNIONES = 60
MAX_INVITADOS = 50
TITULO_RAPIDA = "Reunión rápida"

# Enlaces de videollamada escritos en el lugar o la descripcion de un evento.
ENLACE = re.compile(
    r"https://(?:meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}"
    r"|teams\.microsoft\.com/l/meetup-join/[^\s\"'<>]+"
    r"|teams\.live\.com/meet/[^\s\"'<>]+"
    r"|[\w.-]*zoom\.us/(?:j|my)/[^\s\"'<>]+)",
    re.IGNORECASE)
_ETIQUETA = re.compile(r"<[^>]+>")


class ErrorMeet(Exception):
    """Algo que se le puede decir a la persona tal cual. `conectar`: no tiene Google;
    `reconectar`: lo tiene, pero sin la casilla del calendario."""

    def __init__(self, mensaje: str, conectar: bool = False, reconectar: bool = False):
        super().__init__(mensaje)
        self.conectar = conectar or reconectar
        self.reconectar = reconectar


def plataforma(url: str) -> str:
    url = (url or "").lower()
    if "meet.google.com" in url:
        return "meet"
    if "teams.microsoft.com" in url or "teams.live.com" in url:
        return "teams"
    if "zoom.us" in url:
        return "zoom"
    return "video"


def enlace_en(*textos: str) -> str | None:
    for texto in textos:
        m = ENLACE.search(texto or "")
        if m:
            return m.group(0).rstrip(".,;)")
    return None


def _zona(usuario_id: str) -> ZoneInfo:
    return ZoneInfo(integraciones.horario(usuario_id)["zona"])


def token(usuario_id: str) -> str:
    """El token de Google de la persona con permiso de calendario, o ErrorMeet."""
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        raise ErrorMeet("Conecta tu cuenta de Google para crear y ver tus Meet.", conectar=True)
    try:
        acceso = gmail.token_de_acceso(conexion["token"])
        permisos = gmail.permisos(conexion["token"])
    except gmail.ErrorGmail as error:
        if error.revocado:
            integraciones.marcar_desconectado(usuario_id, str(error))
        raise ErrorMeet("Google retiró el acceso: vuelve a conectar tu cuenta.", conectar=True) from error
    if gmail.CALENDARIO not in permisos:
        raise ErrorMeet("Falta el permiso del calendario: toca Agregar permisos y marca la casilla del calendario.",
                        reconectar=True)
    return acceso


def _de_google_error(error: ErrorGoogleCalendario) -> ErrorMeet:
    if error.revocado or error.sin_permiso:
        return ErrorMeet("Reconecta tu Google para usar el calendario.", reconectar=True)
    return ErrorMeet(f"Google Calendar no respondió: {error}")


def _momento(texto: str, zona: ZoneInfo) -> datetime | None:
    try:
        valor = datetime.fromisoformat((texto or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return valor if valor.tzinfo else valor.replace(tzinfo=zona)


def _texto_corto(texto: str, largo: int = 400) -> str:
    limpio = _ETIQUETA.sub(" ", texto or "").replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", limpio).strip()[:largo]


# --------------------------------------------------------------------------
# Las proximas
# --------------------------------------------------------------------------

def _de_google(e: dict) -> dict | None:
    """Un evento de apps_calendario._normalizar, si tiene videollamada y no lo rechazo."""
    if e.get("todo_el_dia") or e.get("mi_respuesta") == "no":
        return None
    enlace = e.get("meet") or enlace_en(e.get("ubicacion"), e.get("descripcion"))
    if not enlace:
        return None
    return {
        "id": e["id"], "origen": "google", "calendario": e.get("calendario") or "primary",
        "titulo": e.get("titulo") or "(Sin título)", "inicio": e["inicio"], "fin": e["fin"],
        "enlace": enlace, "plataforma": plataforma(enlace),
        "invitados": [{"correo": a.get("correo"), "nombre": a.get("nombre"), "estado": a.get("estado")}
                      for a in e.get("invitados") or [] if not a.get("yo")],
        "organizador": e.get("organizador") or "", "soy_organizador": bool(e.get("soy_organizador")),
        "mi_respuesta": e.get("mi_respuesta"), "descripcion": _texto_corto(e.get("descripcion") or ""),
        "en_calendario": e.get("enlace") or "",
    }


_ESTADO_OUTLOOK = {"accepted": "si", "declined": "no", "tentative": "quizas", "pending": "pendiente"}
_PROVEEDOR = {"google_meet": "meet", "teams": "teams"}   # conferencing.provider de Zernio


def _de_outlook(e: dict, mi_correo: str = "") -> dict | None:
    """Un evento de Zernio (Outlook), con la misma forma que los de Google."""
    if e.get("allDay") or e.get("status") == "cancelled":
        return None
    yo = next((p for p in e.get("participants") or [] if p.get("self")), None)
    if yo and yo.get("status") == "declined":
        return None
    lugar = e.get("location")
    lugar = lugar.get("displayName", "") if isinstance(lugar, dict) else (lugar or "")
    conferencia = e.get("conferencing") or {}
    enlace = conferencia.get("url") or enlace_en(lugar, str(e.get("description") or ""))
    if not enlace:
        return None
    organizador = (e.get("organizer") or {}).get("email") or ""
    return {
        "id": str(e.get("id") or ""), "origen": "outlook", "calendario": "",
        "titulo": e.get("title") or "(Sin título)", "inicio": e.get("start") or "", "fin": e.get("end") or "",
        "enlace": enlace, "plataforma": _PROVEEDOR.get(conferencia.get("provider")) or plataforma(enlace),
        "invitados": [{"correo": p.get("email"), "nombre": p.get("name"),
                       "estado": _ESTADO_OUTLOOK.get(p.get("status"), "pendiente")}
                      for p in e.get("participants") or [] if not p.get("self") and not p.get("resource")],
        "organizador": organizador,
        "soy_organizador": bool(organizador and mi_correo and organizador.lower() == mi_correo.lower()),
        "mi_respuesta": _ESTADO_OUTLOOK.get((yo or {}).get("status")) if yo else None,
        "descripcion": _texto_corto(str(e.get("description") or "")), "en_calendario": e.get("htmlLink") or "",
    }


def proximas(usuario_id: str, dias: int = DIAS) -> dict:
    """{reuniones, avisos, google, outlook}: las reuniones con videollamada que siguen o
    estan en curso, de su Google Calendar (principal) y de su Outlook, por hora de inicio.
    Un calendario que falla se avisa y no tapa al otro."""
    zona = _zona(usuario_id)
    ahora = datetime.now(zona)
    desde, hasta = ahora - ATRAS, ahora + timedelta(days=dias)
    tiene_outlook = bool(integraciones.cuenta_outlook(usuario_id))
    reuniones, avisos = [], []
    acceso = None
    try:
        acceso = token(usuario_id)
    except ErrorMeet as error:
        if not tiene_outlook:
            raise
        avisos.append(str(error))
    if acceso:
        try:
            eventos = apps_calendario.eventos(acceso, "primary", desde.isoformat(), hasta.isoformat())
        except ErrorGoogleCalendario as error:
            if not tiene_outlook:
                raise _de_google_error(error) from error
            avisos.append(str(_de_google_error(error)))
            eventos = []
        reuniones.extend(r for r in map(_de_google, eventos) if r)
    if tiene_outlook:
        try:
            eventos = calendario._eventos(usuario_id, "outlook", desde, hasta, zona)
        except calendario.ErrorCalendario as error:
            avisos.append(f"Outlook: {error}")
            eventos = []
        mi_correo = (integraciones.conexion(usuario_id, "outlook") or {}).get("cuenta") or ""
        reuniones.extend(r for r in (_de_outlook(e, mi_correo) for e in eventos) if r)

    vigentes = []
    for r in reuniones:
        inicio, fin = _momento(r["inicio"], zona), _momento(r["fin"], zona)
        if inicio is None or fin is None or fin <= ahora:
            continue
        vigentes.append((inicio, r))
    vigentes.sort(key=lambda par: par[0])
    return {"reuniones": [r for _, r in vigentes][:MAX_REUNIONES], "avisos": avisos,
            "google": acceso is not None, "outlook": tiene_outlook}


# --------------------------------------------------------------------------
# Crear un Meet
# --------------------------------------------------------------------------

def correos(texto_o_lista) -> list[str]:
    """Los correos validos, sin repetir (en el orden en que vinieron)."""
    texto = ", ".join(texto_o_lista) if isinstance(texto_o_lista, (list, tuple)) else str(texto_o_lista or "")
    vistos, salida = set(), []
    for _, direccion in getaddresses([texto]):
        direccion = direccion.strip()
        if "@" in direccion and "." in direccion.split("@")[-1] and direccion.lower() not in vistos:
            vistos.add(direccion.lower())
            salida.append(direccion)
    return salida


PLATAFORMAS = ("meet", "teams")
NOMBRE = {"meet": "Meet", "teams": "Teams"}


def plataformas(usuario_id: str) -> list[str]:
    """Con que puede crear: Meet si tiene Google con el calendario, Teams si tiene Outlook
    (por Zernio). Sin errores: lo que falta simplemente no esta."""
    salida = []
    try:
        token(usuario_id)
        salida.append("meet")
    except ErrorMeet:
        pass
    if integraciones.cuenta_outlook(usuario_id):
        salida.append("teams")
    return salida


def elegir_plataforma(usuario_id: str, pedida: str = "") -> str:
    """'meet' o 'teams': la pedida si la tiene; sin pedir, la que tenga (Meet si tiene las dos)."""
    pedida = (pedida or "").strip().lower()
    pedida = {"google": "meet", "google meet": "meet", "outlook": "teams", "microsoft teams": "teams"}.get(pedida, pedida)
    if pedida == "teams":
        if not integraciones.cuenta_outlook(usuario_id):
            raise ErrorMeet("Para crear un Teams conecta tu Outlook en Integraciones.")
        return "teams"
    if pedida == "meet":
        token(usuario_id)
        return "meet"
    tiene = plataformas(usuario_id)
    if not tiene:
        token(usuario_id)   # el error de conectar Google
    return tiene[0]


def _limpiar(titulo, inicio, minutos, invitados, zona) -> tuple[str, datetime, datetime, list[str]]:
    if not 5 <= int(minutos) <= 480:
        raise ErrorMeet("La duración tiene que ser entre 5 y 480 minutos.")
    invitados = list(invitados or [])
    if len(invitados) > MAX_INVITADOS:
        raise ErrorMeet(f"Son demasiados invitados (máximo {MAX_INVITADOS}).")
    comienzo = (inicio or datetime.now(zona)).astimezone(zona).replace(second=0, microsecond=0)
    if comienzo < datetime.now(zona) - timedelta(minutes=5):
        raise ErrorMeet("Esa hora ya pasó.")
    return (titulo or "").strip()[:200] or TITULO_RAPIDA, comienzo, comienzo + timedelta(minutes=int(minutos)), invitados


def _sin_enlace(evento_id: str, origen: str, titulo: str, comienzo: datetime, final: datetime, aviso: str) -> dict:
    """El evento quedo en el calendario pero sin videollamada: se dice, no se inventa un enlace."""
    return {"id": evento_id, "origen": origen, "titulo": titulo, "inicio": comienzo.isoformat(),
            "fin": final.isoformat(), "enlace": "", "plataforma": "", "aviso": aviso}


def crear(usuario_id: str, titulo: str = "", inicio: datetime | None = None, minutos: int = 30,
          invitados: list[str] | None = None, descripcion: str = "", con: str = "meet") -> dict:
    """Crea la reunion en su calendario: con Meet en Google (conferenceData) o con Teams en
    Outlook (Zernio, conferencing teams). Sin `inicio`, empieza ahora. Con invitados les
    llega la invitacion. Devuelve la reunion; sin enlace, con `aviso` y `enlace` vacio."""
    zona = _zona(usuario_id)
    titulo, comienzo, final, invitados = _limpiar(titulo, inicio, minutos, invitados, zona)
    notas = (descripcion or "").strip()[:4000]
    if con == "teams":
        return _crear_teams(usuario_id, titulo, comienzo, final, invitados, notas, zona)
    acceso = token(usuario_id)
    datos = {"titulo": titulo, "inicio": comienzo.isoformat(), "fin": final.isoformat(), "meet": True}
    if invitados:
        datos["invitados"] = invitados
    if notas:
        datos["descripcion"] = notas
    try:
        evento = apps_calendario.crear(acceso, "primary", datos)
        if not evento.get("meet"):
            # Google a veces arma la videollamada un instante despues ("pending").
            time.sleep(1.5)
            crudo = _api("GET", f"/calendars/primary/events/{apps_calendario._c(evento['id'])}", acceso)
            evento = apps_calendario._normalizar(crudo, "primary", True, {})
    except ErrorGoogleCalendario as error:
        raise _de_google_error(error) from error
    reunion = _de_google(evento)
    if reunion is None:
        return _sin_enlace(evento.get("id") or "", "google", titulo, comienzo, final,
                           "Se creó el evento en tu Google Calendar, pero Google no le puso Meet "
                           "(tu cuenta no lo permite).")
    return reunion


def _crear_teams(usuario_id, titulo, comienzo, final, invitados, notas, zona) -> dict:
    from . import outlook, zernio

    cuenta_id = integraciones.cuenta_outlook(usuario_id)
    if not cuenta_id:
        raise ErrorMeet("Para crear un Teams conecta tu Outlook en Integraciones.")
    try:
        evento = zernio.crear_evento(cuenta_id, titulo, comienzo.isoformat(), final.isoformat(), zona.key,
                                     invitados, notas)
    except zernio.ErrorZernio as error:
        raise ErrorMeet(str(outlook.explicar(usuario_id, error))) from error
    mi_correo = (integraciones.conexion(usuario_id, "outlook") or {}).get("cuenta") or ""
    reunion = _de_outlook({"title": titulo, "start": comienzo.isoformat(), "end": final.isoformat(),
                           "participants": [{"email": c} for c in invitados], **evento}, mi_correo)
    if reunion is None:
        return _sin_enlace(str(evento.get("id") or ""), "outlook", titulo, comienzo, final,
                           "Tu cuenta de Microsoft no tiene Teams: se creó el evento en tu Outlook sin enlace.")
    return reunion


# --------------------------------------------------------------------------
# Para Jarvis (herramienta crear_videollamada)
# --------------------------------------------------------------------------

def adjunto(enlace: str, titulo: str) -> dict:
    """El boton «Entrar» que se ve en el chat."""
    return {"tipo": "meet", "titulo": titulo or "Videollamada", "url": enlace}


def para_jarvis(usuario_id: str, invitados: str = "", inicio: str = "", duracion: str = "30",
                titulo: str = "", plataforma_pedida: str = "") -> tuple[str, list[dict]]:
    """(texto para el modelo, adjuntos). Solo para la persona: la crea ya. Con invitados:
    deja el borrador en calendario (lo crea confirmar_reunion) y pide un solo si."""
    try:
        con = elegir_plataforma(usuario_id, plataforma_pedida)
        zona = _zona(usuario_id)
        minutos = calendario._minutos(duracion)
        pedido = (inicio or "").strip().lower()
        comienzo = None
        if pedido and pedido not in ("ahora", "ya", "now"):
            if len(pedido) == 10:
                return "Falta la hora (AAAA-MM-DD HH:MM).", []
            comienzo = calendario._momento(inicio, zona).astimezone(zona)
            if comienzo < datetime.now(zona) - timedelta(minutes=5):
                return "Esa hora ya pasó.", []
        lista = correos(invitados)
        if (invitados or "").strip() and not lista:
            return (f"«{invitados}» no son correos. Busca sus direcciones con buscar_contacto "
                    "(o pídeselas) y vuelve a llamar a crear_videollamada."), []
    except (ErrorMeet, calendario.ErrorCalendario) as error:
        return str(error), []
    nombre = NOMBRE[con]

    if not lista:
        try:
            r = crear(usuario_id, titulo, comienzo, minutos, con=con)
        except ErrorMeet as error:
            return f"No se creó: {error}", []
        if not r["enlace"]:
            return f"{r['aviso']} Díselo así, sin inventar un enlace.", []
        cuando = "ahora" if comienzo is None else f"el {calendario._legible(_momento(r['inicio'], zona).astimezone(zona))}"
        return (f"Listo, creé la videollamada de {nombre} «{r['titulo']}» {cuando} (id {r['id']}). "
                f"Enlace: {r['enlace']} . En la pantalla quedó el botón para entrar; también está en la "
                "pestaña Meet. No leas el enlace en voz alta."), [adjunto(r["enlace"], r["titulo"])]

    comienzo = comienzo or datetime.now(zona).replace(second=0, microsecond=0)
    reunion = calendario.Reunion((titulo or "").strip()[:200] or TITULO_RAPIDA, comienzo,
                                 comienzo + timedelta(minutes=minutos), zona.key, lista, "",
                                 "outlook" if con == "teams" else "google")
    with calendario._candado:
        calendario._borradores[usuario_id] = reunion
    cuando = "para ahora mismo" if comienzo is None or pedido in ("", "ahora", "ya", "now") \
        else f"para el {calendario._legible(comienzo)}"
    return (f"{nombre} listo para crear: «{reunion.titulo}» {cuando}, {minutos} minutos, con "
            f"{', '.join(lista)}. Al crearlo les llega la invitación por correo."
            + confirmacion.al_preparar("confirmar_reunion", "va a invitar a otras personas")), []


def con_boton(texto: str) -> tuple[str, list[dict]]:
    """Si el texto trae un enlace de videollamada (lo que devuelve confirmar_reunion),
    el boton para entrar va al chat."""
    enlace = enlace_en(texto)
    return texto, ([adjunto(enlace, "Entrar a la reunión")] if enlace else [])


# --------------------------------------------------------------------------
# Grabar con el bot (lo grabado se ve en /apps/reuniones)
# --------------------------------------------------------------------------

def grabar(usuario_id: str, enlace: str, titulo: str, inicio: str, fin: str) -> str:
    """Pide el bot para un Meet de la lista. La reunion se arma igual que en el aviso
    previo (calendario._avisar: codigo + hora de inicio en su zona), asi que pedirla aqui
    y desde el aviso es la misma grabacion, no dos bots."""
    from . import bot_meet, reuniones

    if not bot_meet.configurado():
        raise ErrorMeet("El bot de grabación no está configurado en este Jarvis.")
    zona = _zona(usuario_id)
    a, b = _momento(inicio, zona), _momento(fin, zona)
    if a is None or b is None or b <= a:
        raise ErrorMeet("La hora de la reunión no es válida.")
    if b <= datetime.now(zona):
        raise ErrorMeet("Esa reunión ya terminó.")
    evento = {"title": (titulo or "").strip()[:200] or "Reunión", "start": a.astimezone(zona).isoformat(),
              "end": b.astimezone(zona).isoformat(), "conferencing": {"url": enlace or ""}}
    reunion = reuniones.proponer(usuario_id, evento)
    if reunion is None:
        raise ErrorMeet("Solo se pueden grabar reuniones de Google Meet.")
    return reuniones.pedir(usuario_id, reunion["id"])
