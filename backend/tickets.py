"""Tickets de soporte: Jarvis reporta un problema al tablero de soporte del Monitor de Nebo.

Es el mismo tablero donde caen los tickets de los paneles de JH, JDL y Supletodo. Entra por
su webhook: POST {JARVIS_TICKETS_URL} con la cabecera x-api-key: {JARVIS_TICKETS_CLAVE} y un
JSON con title, description, priority (low|medium|high|urgent), category, reportedBy, email
y app ("Jarvis"). Responde {ok: true, id, task: {id}}.

Va en dos pasos, como los correos (confirmacion.py): `preparar` guarda el ticket y devuelve
el resumen para preguntar UNA vez; `confirmar` lo manda. Asi funciona igual en el chat y en
la voz en vivo.

Cuidados:
- `urgent` en el Monitor dispara un aviso critico fijo y un push al equipo: por defecto va
  `medium` y el prompt dice que urgente es solo si algo esta caido o bloquea del todo.
- Al final de la descripcion va un bloque «Contexto» que arma Jarvis (quien reporta, su
  correo, organizacion, canal, version, fecha y hora). Nunca la conversacion ni secretos.
- Tope de TOPE_DIARIO por persona al dia y, si el mismo titulo ya salio hace menos de
  VENTANA_DUPLICADO, se devuelve ese en vez de mandar otro.
- Sin JARVIS_TICKETS_CLAVE no se manda nada: la herramienta dice que no esta configurado.

Por el panel de JH: si estan JARVIS_TICKETS_PANEL_URL y JARVIS_TICKETS_PANEL_CLAVE, los tickets
de quienes entran desde los paneles (ids sb-...) salen por POST /api/tickets/externo del panel de
JH en vez de ir directo al Monitor. El panel lo guarda con el usuario de esa persona (lo ven en
su pestana Tickets, con estado y respuestas) y lo reenvia al Monitor por el mismo camino que los
tickets creados en el panel. Los ids de JARVIS_TICKETS_SIN_PANEL (separados por coma) siguen
yendo directo, para el equipo de Nebo que no quiere sus tickets en el panel de JH. Si el
panel falla, el ticket sale directo al Monitor como antes: nunca se queda sin mandar.
"""

import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from . import basedatos, confirmacion, supabase_sesion

URL_POR_DEFECTO = "https://monitor.neboaiconsulting.com/hooks/tickets"
TIEMPO = 10.0              # segundos: corto, que la voz no se quede colgada esperando
TOPE_DIARIO = 10           # tickets enviados por persona en el dia (hora local)
VENTANA_DUPLICADO = 600    # mismo titulo en estos segundos = el mismo ticket
VIGENCIA = 600             # lo que dura un ticket preparado esperando el «si»

# Lo que acepta el Monitor
MAX_TITULO = 200
MAX_DESCRIPCION = 20000
MAX_CATEGORIA = 60

PRIORIDADES = {
    "low": "low", "baja": "low",
    "medium": "medium", "media": "medium", "normal": "medium",
    "high": "high", "alta": "high",
    "urgent": "urgent", "urgente": "urgent",
}
NOMBRE_PRIORIDAD = {"low": "baja", "medium": "media", "high": "alta", "urgent": "urgente"}

# Como se nombra cada aparato en el bloque de contexto.
_APARATOS = {
    "navegador": "web",
    "reloj": "reloj", "reloj-sin-vincular": "reloj",
    "lentes": "lentes", "lentes-sin-vincular": "lentes",
    "oficina": "oficina 3D",
    "pruebas": "banco de pruebas",
}


class ErrorTicket(Exception):
    """Algo que se le puede decir a la persona tal cual."""


class ErrorDeEnvio(ErrorTicket):
    """El Monitor no respondio o no lo acepto: se puede intentar otra vez."""


def url() -> str:
    return os.getenv("JARVIS_TICKETS_URL", "").strip() or URL_POR_DEFECTO


def _clave() -> str:
    return os.getenv("JARVIS_TICKETS_CLAVE", "").strip()


def configurado() -> bool:
    return bool(_clave())


def url_panel() -> str:
    return os.getenv("JARVIS_TICKETS_PANEL_URL", "").strip()


def _clave_panel() -> str:
    return os.getenv("JARVIS_TICKETS_PANEL_CLAVE", "").strip()


def va_por_el_panel(usuario) -> bool:
    """Si el ticket de esa persona sale por el panel de JH (para que lo vea alli)."""
    if not (url_panel() and _clave_panel()):
        return False
    id_usuario = getattr(usuario, "id", "") or ""
    if not id_usuario.startswith(supabase_sesion.PREFIJO):
        return False
    return id_usuario not in sin_panel()


def sin_panel() -> set[str]:
    """Ids que van directo al Monitor aunque sean de los paneles (JARVIS_TICKETS_SIN_PANEL)."""
    return {i.strip() for i in os.getenv("JARVIS_TICKETS_SIN_PANEL", "").split(",") if i.strip()}


NO_CONFIGURADO = ("El soporte de Nebo no esta configurado en este Jarvis todavia, asi que no pude abrir "
                  "el ticket. Dile que avise al equipo de Nebo por otro medio.")


def prioridad(texto: str | None) -> str:
    """low|medium|high|urgent. Vacio o algo que no se entiende = medium."""
    return PRIORIDADES.get((texto or "").strip().lower(), "medium")


def _ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Quien reporta y desde donde
# --------------------------------------------------------------------------

def _zona(usuario_id: str) -> ZoneInfo:
    from . import integraciones

    try:
        return ZoneInfo(integraciones.horario(usuario_id)["zona"])
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return ZoneInfo(integraciones.HORARIO_DEFECTO["zona"])


def correo_de(usuario) -> str:
    """El correo de quien reporta: el de su cuenta de Jarvis o, si no tiene, el de su
    Gmail u Outlook conectado. '' si no se sabe."""
    from . import cuentas

    try:
        with basedatos.conexion() as con:
            crudo = cuentas.id_crudo(usuario.id)
            if crudo:
                fila = con.execute("SELECT email FROM usuarios WHERE id = ?", (crudo,)).fetchone()
                if fila and fila["email"]:
                    return fila["email"]
            filas = con.execute(
                "SELECT app, cuenta FROM integraciones WHERE usuario_id = ? AND estado = 'conectado' "
                "AND app IN ('gmail', 'outlook') ORDER BY app", (usuario.id,)).fetchall()
    except Exception:  # noqa: BLE001 - sin correo el ticket sale igual
        return ""
    for fila in filas:
        cuenta = (fila["cuenta"] or "").strip()
        if "@" in cuenta:
            return cuenta
    return ""


def _organizacion_de(usuario) -> str:
    from . import cuentas

    try:
        return cuentas.nombre_organizacion(getattr(usuario, "organizacion_id", None)) or ""
    except Exception:  # noqa: BLE001
        return ""


def etiqueta_canal(canal: str, dispositivo: str) -> str:
    """«chat (web)», «voz en vivo (lentes)», «chat (panel conversaciones)»..."""
    canal = (canal or "chat").strip()
    if "(" in canal:
        return canal
    dispositivo = dispositivo or "navegador"
    if dispositivo.startswith("panel"):
        aparato = dispositivo.replace("-", " ", 1)
    else:
        aparato = _APARATOS.get(dispositivo, dispositivo)
    return f"{canal} ({aparato})"


def _version() -> str:
    from . import version

    try:
        return version.actual()[:7]
    except Exception:  # noqa: BLE001
        return "desconocida"


def contexto(usuario, canal: str, momento: datetime | None = None) -> str:
    """El bloque que Jarvis agrega al final de la descripcion. Nada de la conversacion."""
    momento = momento or _ahora_utc()
    zona = _zona(usuario.id)
    correo = correo_de(usuario)
    lineas = [f"- Reporta: {usuario.nombre}" + (f" <{correo}>" if correo else "")]
    organizacion = _organizacion_de(usuario)
    if organizacion:
        lineas.append(f"- Organizacion: {organizacion}")
    lineas += [
        f"- Canal: {canal}",
        f"- Version de Jarvis: {_version()}",
        f"- Fecha y hora: {momento.astimezone(zona):%Y-%m-%d %H:%M} ({zona.key})",
    ]
    return "---\nContexto (lo agrega Jarvis)\n" + "\n".join(lineas)


# --------------------------------------------------------------------------
# Lo enviado
# --------------------------------------------------------------------------

def _inicio_del_dia(usuario_id: str, momento: datetime) -> str:
    local = momento.astimezone(_zona(usuario_id))
    return _iso(local.replace(hour=0, minute=0, second=0, microsecond=0))


def enviados_hoy(usuario_id: str, momento: datetime | None = None) -> int:
    momento = momento or _ahora_utc()
    with basedatos.conexion() as con:
        fila = con.execute(
            "SELECT COUNT(*) FROM tickets_enviados WHERE usuario_id = ? AND estado = 'enviado' AND creado >= ?",
            (usuario_id, _inicio_del_dia(usuario_id, momento))).fetchone()
    return int(fila[0])


def _mismo_titulo(usuario_id: str, titulo: str, momento: datetime | None = None) -> dict | None:
    """El ticket con ese titulo que salio hace menos de VENTANA_DUPLICADO, o None."""
    momento = momento or _ahora_utc()
    desde = _iso(datetime.fromtimestamp(momento.timestamp() - VENTANA_DUPLICADO, timezone.utc))
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT * FROM tickets_enviados WHERE usuario_id = ? AND estado = 'enviado' AND creado >= ? "
            "ORDER BY creado DESC", (usuario_id, desde)).fetchall()
    buscado = " ".join(titulo.split()).casefold()
    for fila in filas:
        if " ".join(fila["titulo"].split()).casefold() == buscado:
            return dict(fila)
    return None


def _anotar(usuario_id: str, titulo: str, prioridad_: str, categoria: str, canal: str,
            estado: str, id_monitor: str = "", error: str = "") -> str:
    id_local = uuid.uuid4().hex[:12]
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO tickets_enviados (id, usuario_id, id_monitor, titulo, prioridad, categoria, canal, "
            "creado, estado, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (id_local, usuario_id, id_monitor or None, titulo, prioridad_, categoria or None, canal,
             _iso(_ahora_utc()), estado, error[:500] or None))
    return id_local


def listar(usuario_id: str, limite: int = 5) -> list[dict]:
    """Los ultimos que mando esa persona (solo los que el Monitor acepto)."""
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT * FROM tickets_enviados WHERE usuario_id = ? AND estado = 'enviado' "
            "ORDER BY creado DESC LIMIT ?", (usuario_id, limite)).fetchall()
    return [dict(f) for f in filas]


# --------------------------------------------------------------------------
# Mandarlo
# --------------------------------------------------------------------------

def _cliente() -> httpx.Client:
    """El cliente HTTP. Las pruebas lo cambian por uno con httpx.MockTransport."""
    return httpx.Client(timeout=TIEMPO)


def _limpio(texto: str | None) -> str:
    return (texto or "").strip()


def _revisar_antes(usuario_id: str, titulo: str) -> dict | None:
    """El ticket ya creado si es duplicado; ErrorTicket si se paso del tope del dia."""
    previo = _mismo_titulo(usuario_id, titulo)
    if previo:
        return previo
    if enviados_hoy(usuario_id) >= TOPE_DIARIO:
        raise ErrorTicket(f"Ya mandaste {TOPE_DIARIO} tickets hoy, que es el tope por persona. Si es algo "
                          "urgente, avisale al equipo de Nebo directamente.")
    return None


def _motivo(respuesta: httpx.Response) -> str:
    try:
        datos = respuesta.json()
        if isinstance(datos, dict):
            motivo = datos.get("error") or datos.get("message") or datos.get("mensaje")
            if motivo:
                return str(motivo)[:200]
    except ValueError:
        pass
    return (respuesta.text or f"HTTP {respuesta.status_code}")[:200]


def _por_el_panel(http: httpx.Client, usuario, datos: dict) -> tuple[bool, str]:
    """(lo acepto, id de la tarea en el Monitor). Si no lo acepto, se manda directo."""
    try:
        respuesta = http.post(url_panel(), json={**datos, "userId": usuario.id, "origin": "jarvis"},
                              headers={"x-api-key": _clave_panel()})
    except httpx.HTTPError as error:
        print(f"  Ticket: el panel de JH no respondio ({type(error).__name__}); va directo al Monitor.")
        return False, ""
    leido: dict = {}
    if respuesta.status_code < 300:
        try:
            cuerpo = respuesta.json()
        except ValueError:
            cuerpo = None
        leido = cuerpo if isinstance(cuerpo, dict) else {}
    if not leido.get("ok"):
        print(f"  Ticket: el panel de JH no lo acepto ({respuesta.status_code}: {_motivo(respuesta)}); "
              "va directo al Monitor.")
        return False, ""
    return True, str(leido.get("externalId") or "")


def crear(usuario, titulo: str, descripcion: str, prioridad_: str = "medium", categoria: str = "",
          canal: str = "chat (web)") -> dict:
    """Manda el ticket al Monitor. {id_local, id_monitor, titulo, prioridad, duplicado}.

    `usuario` es el acceso.Usuario de quien reporta. Lanza ErrorTicket con un mensaje para
    la persona si no esta configurado, se paso del tope o el Monitor no lo acepto.
    """
    if not configurado():
        raise ErrorTicket(NO_CONFIGURADO)
    titulo = " ".join(_limpio(titulo).split())[:MAX_TITULO]
    if not titulo:
        raise ErrorTicket("Falta el titulo del ticket (que es lo que falla, en una linea).")
    prioridad_ = prioridad(prioridad_)
    categoria = _limpio(categoria)[:MAX_CATEGORIA]

    previo = _revisar_antes(usuario.id, titulo)
    if previo:
        return {"id_local": previo["id"], "id_monitor": previo["id_monitor"], "titulo": previo["titulo"],
                "prioridad": previo["prioridad"], "duplicado": True}

    bloque = contexto(usuario, canal)
    cuerpo = _limpio(descripcion) or titulo
    cuerpo = cuerpo[:MAX_DESCRIPCION - len(bloque) - 2] + "\n\n" + bloque
    datos = {"title": titulo, "description": cuerpo, "priority": prioridad_,
             "reportedBy": usuario.nombre, "app": "Jarvis"}
    if categoria:
        datos["category"] = categoria
    correo = correo_de(usuario)
    if correo:
        datos["email"] = correo

    if va_por_el_panel(usuario):
        with _cliente() as http:
            aceptado, id_monitor = _por_el_panel(http, usuario, datos)
        if aceptado:
            id_local = _anotar(usuario.id, titulo, prioridad_, categoria, canal, "enviado", id_monitor=id_monitor)
            return {"id_local": id_local, "id_monitor": id_monitor, "titulo": titulo, "prioridad": prioridad_,
                    "duplicado": False}

    try:
        with _cliente() as http:
            respuesta = http.post(url(), json=datos, headers={"x-api-key": _clave()})
    except httpx.HTTPError as error:
        _anotar(usuario.id, titulo, prioridad_, categoria, canal, "error", error=type(error).__name__)
        raise ErrorDeEnvio("No pude comunicarme con el soporte de Nebo ahora mismo; el ticket no salio. "
                          "Prueba otra vez en un rato.") from error

    respuesta_ok = False
    cuerpo_resp: dict = {}
    if respuesta.status_code < 300:
        try:
            leido = respuesta.json()
        except ValueError:
            leido = None
        cuerpo_resp = leido if isinstance(leido, dict) else {}
        respuesta_ok = bool(cuerpo_resp.get("ok"))
    if not respuesta_ok:
        motivo = _motivo(respuesta)
        _anotar(usuario.id, titulo, prioridad_, categoria, canal, "error",
                error=f"{respuesta.status_code}: {motivo}")
        raise ErrorDeEnvio(f"El soporte de Nebo no acepto el ticket ({motivo}). No salio.")

    tarea = cuerpo_resp.get("task") if isinstance(cuerpo_resp.get("task"), dict) else {}
    id_monitor = str(cuerpo_resp.get("id") or tarea.get("id") or "")
    id_local = _anotar(usuario.id, titulo, prioridad_, categoria, canal, "enviado", id_monitor=id_monitor)
    return {"id_local": id_local, "id_monitor": id_monitor, "titulo": titulo, "prioridad": prioridad_,
            "duplicado": False}


# --------------------------------------------------------------------------
# En dos pasos: preparar -> «si» -> confirmar (una sola pregunta)
# --------------------------------------------------------------------------

@dataclass
class Pendiente:
    titulo: str
    descripcion: str
    prioridad: str
    categoria: str
    creado: float = field(default_factory=time.time)


_pendientes: dict[str, Pendiente] = {}
_candado = threading.Lock()


def _resumen(titulo: str, prioridad_: str, categoria: str) -> str:
    return f"«{titulo}» · prioridad {NOMBRE_PRIORIDAD[prioridad_]}" + (f" · {categoria}" if categoria else "")


def preparar(usuario_id: str, titulo: str, descripcion: str, prioridad_: str = "", categoria: str = "") -> str:
    if not configurado():
        raise ErrorTicket(NO_CONFIGURADO)
    titulo = " ".join(_limpio(titulo).split())[:MAX_TITULO]
    descripcion = _limpio(descripcion)
    if not titulo:
        raise ErrorTicket("Falta el titulo del ticket: que es lo que falla, en una linea.")
    if not descripcion:
        raise ErrorTicket("Falta la descripcion: que paso, donde, desde cuando y que esperaba que pasara. "
                          "Preguntaselo antes de preparar el ticket.")
    previo = _revisar_antes(usuario_id, titulo)
    if previo:
        return (f"Ese ticket ya salio hace unos minutos (id {previo['id_monitor'] or previo['id']}): "
                f"«{previo['titulo']}». No lo mandes otra vez; diselo.")
    prioridad_ = prioridad(prioridad_)
    categoria = _limpio(categoria)[:MAX_CATEGORIA]
    with _candado:
        _pendientes[usuario_id] = Pendiente(titulo, descripcion, prioridad_, categoria)
    aviso = (" Ojo: urgente le manda un aviso critico al equipo de Nebo en el momento; diselo al "
             "preguntar." if prioridad_ == "urgent" else "")
    return (f"Ticket listo para soporte de Nebo: {_resumen(titulo, prioridad_, categoria)}.{aviso}"
            + confirmacion.al_preparar("confirmar_ticket_soporte",
                                       "lo redactaste tu y le llega al equipo de soporte de Nebo; "
                                       "di el titulo y la prioridad y pregunta si lo mandas"))


def pendiente_de(usuario_id: str, ahora: float | None = None) -> Pendiente | None:
    ahora = time.time() if ahora is None else ahora
    with _candado:
        p = _pendientes.get(usuario_id)
    if p is None or ahora - p.creado > VIGENCIA:
        return None
    return p


def confirmar(usuario, canal: str) -> str:
    with _candado:
        p = _pendientes.pop(usuario.id, None)   # un «si» repetido no manda dos veces
    if p is None or time.time() - p.creado > VIGENCIA:
        raise ErrorTicket("No hay ningun ticket preparado esperando confirmacion (o pasaron mas de 10 "
                          "minutos). Preparalo de nuevo con crear_ticket_soporte.")
    try:
        hecho = crear(usuario, p.titulo, p.descripcion, p.prioridad, p.categoria, canal)
    except ErrorDeEnvio:
        # Si fallo al mandarlo, queda preparado: «intentalo otra vez» no obliga a redactarlo de nuevo.
        with _candado:
            _pendientes.setdefault(usuario.id, p)
        raise
    numero = hecho["id_monitor"] or hecho["id_local"]
    if hecho["duplicado"]:
        return f"Ese ticket ya habia salido hace unos minutos (id {numero}): «{hecho['titulo']}». No mande otro."
    return (f"Listo: el ticket «{hecho['titulo']}» llego al equipo de soporte de Nebo, prioridad "
            f"{NOMBRE_PRIORIDAD[hecho['prioridad']]} (id {numero}). Dilo en una frase; el id no lo leas en "
            "voz alta salvo que lo pida.")


# --------------------------------------------------------------------------
# Para las instrucciones de Jarvis
# --------------------------------------------------------------------------

def para_prompt(nombre_usuario: str) -> str:
    return f"""

Soporte de Nebo (tickets):
- Si {nombre_usuario} dice que algo de los sistemas de Nebo no funciona o falla (Jarvis, Camila,
  los paneles, el ERP, las cotizaciones, los agentes, el WhatsApp de los bots...) o pide
  «reportalo a soporte», «abre un ticket», «avisale a soporte», usa `crear_ticket_soporte`.
  No es para tareas personales ni pendientes suyos (eso son tareas o recordatorios).
- Arma un titulo claro de una linea y una descripcion con lo que conto: que paso, donde (que
  sistema o pantalla), desde cuando y que esperaba que pasara. Si falta lo esencial, pregunta
  lo justo antes de preparar. No pongas claves ni datos sensibles.
- Prioridad: media por defecto. Alta si le impide trabajar en algo importante. Urgente SOLO si
  dice que algo esta caido o lo bloquea por completo (avisa al equipo en el momento). Baja si es
  una mejora o algo menor.
- Di el titulo y la prioridad y pregunta UNA vez si lo mandas; con el si,
  `confirmar_ticket_soporte` de una. Para ver los que ya mando: `ver_mis_tickets`."""
