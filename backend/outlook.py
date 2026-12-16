"""Outlook (Microsoft 365 / Outlook.com) de cada persona: el correo y sus avisos.

Dos formas de conexion. La de ahora: la app propia de Jarvis en Microsoft
(microsoft.py, Graph), con el refresh token en integraciones, como Gmail; los
ids de hilo son cortos (integraciones.corto_de_hilo) y los avisos salen de
revisar la bandeja cada pocos minutos. La de antes: por Zernio, con la cuenta en
el mismo perfil que el WhatsApp de la persona. Si la persona tiene token de
Microsoft se usa Graph; si no, Zernio. Correo: buscar, leer, responder y enviar (lo llama correo.py; los ids
que salen de aqui son de hilo y llevan "o:" delante). Avisos: el webhook solo
anota a la persona "por revisar"; el hilo de fondo lista los hilos nuevos desde
el cursor y los clasifica con las reglas de siempre. El calendario esta en
calendario.py.
Ver docs/superpowers/specs/2026-11-18-integraciones-outlook-calendario-design.md.
"""

import hashlib
import html
import os
import re
import threading
import time
from datetime import datetime, timezone

from . import avisos, integraciones, microsoft, zernio

RETORNO = "https://asistente.neboaiconsulting.com/integraciones/outlook/callback"
BARRIDO = 1800         # respaldo del webhook, por persona (Zernio)
BARRIDO_GRAPH = 120    # con la app propia no hay webhook: se mira la bandeja cada 2 minutos
MAX_POR_VUELTA = 20
PERDIDO = {"account_scope_missing", "admin_consent_required", "mailbox_not_available"}


class ErrorOutlook(Exception):
    """Algo que Jarvis le puede decir a la persona tal cual."""


def retorno() -> str:
    return os.getenv("ZERNIO_OUTLOOK_RETORNO", RETORNO).strip()


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _cuando(texto: str | None) -> datetime:
    return datetime.fromisoformat((texto or "1970-01-01T00:00:00+00:00").replace("Z", "+00:00"))


# --------------------------------------------------------------------------
# Cuenta y errores
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# App propia de Microsoft (Graph): el token de cada persona
# --------------------------------------------------------------------------

_tokens: dict[str, tuple[str, float]] = {}   # usuario -> (access token, vence)
_permisos: dict[str, set[str]] = {}          # usuario -> permisos que dio
_candado_token = threading.Lock()


def por_graph(usuario_id: str) -> bool:
    """Si la persona conecto Outlook con la app propia (hay token de Microsoft)."""
    actual = integraciones.conexion(usuario_id, "outlook")
    return bool(actual and actual["estado"] == "conectado" and actual["token"])


def conectado(usuario_id: str) -> bool:
    return por_graph(usuario_id) or bool(integraciones.cuenta_outlook(usuario_id))


def _guardar(usuario_id: str, datos: dict) -> str:
    """Con _candado_token tomado."""
    _tokens[usuario_id] = (datos["access_token"], time.time() + int(datos.get("expires_in") or 3600) - 120)
    if datos.get("scope"):
        _permisos[usuario_id] = microsoft.concedidos(datos["scope"])
    return datos["access_token"]


def olvidar(usuario_id: str) -> None:
    with _candado_token:
        _tokens.pop(usuario_id, None)
        _permisos.pop(usuario_id, None)


def token(usuario_id: str) -> str:
    """El access token de Graph. Renueva si vencio y guarda el refresh token nuevo."""
    with _candado_token:   # una renovacion a la vez: Microsoft rota el refresh token
        guardado = _tokens.get(usuario_id)
        if guardado and guardado[1] > time.time():
            return guardado[0]
        actual = integraciones.conexion(usuario_id, "outlook")
        if not actual or actual["estado"] != "conectado" or not actual["token"]:
            raise ErrorOutlook("No tienes Outlook conectado. Conectalo en Integraciones (menu de arriba) "
                               "y vuelve a pedirmelo.")
        try:
            datos = microsoft.renovar(actual["token"])
        except microsoft.ErrorMicrosoft as error:
            fallo = error
        else:
            if datos.get("refresh_token") and datos["refresh_token"] != actual["token"]:
                integraciones.cambiar_token(usuario_id, "outlook", datos["refresh_token"])
            return _guardar(usuario_id, datos)
    raise _graph_error(usuario_id, fallo) from fallo   # fuera del candado: olvidar() lo toma


def permisos(usuario_id: str) -> set[str]:
    """Los permisos que dio la persona en Microsoft (en minusculas, sin el prefijo de Graph)."""
    with _candado_token:
        conocidos = _permisos.get(usuario_id)
    if conocidos is None:
        olvidar(usuario_id)   # se fuerza una renovacion, que trae los permisos
        token(usuario_id)
        with _candado_token:
            conocidos = _permisos.get(usuario_id, set())
    return set(conocidos)


def partes(usuario_id: str) -> list[dict]:
    """Lo que dio la persona en Microsoft, para la tarjeta (una linea por cosa)."""
    return microsoft.partes(permisos(usuario_id))


def puede_ordenar(usuario_id: str) -> bool:
    """Si dio Mail.ReadWrite: archivar, eliminar, marcar, mover y borradores en la pestaña Correo."""
    return microsoft.ORDENAR in permisos(usuario_id)


def via(usuario_id: str) -> str | None:
    """'graph' (app propia), 'zernio' (lo de antes) o None si no tiene Outlook."""
    if por_graph(usuario_id):
        return "graph"
    return "zernio" if integraciones.cuenta_outlook(usuario_id) else None


def conectar_microsoft(usuario_id: str, codigo: str) -> str:
    """Termina el OAuth de Microsoft: guarda la conexion y devuelve la direccion."""
    datos = microsoft.canjear_codigo(codigo)
    correo = microsoft.yo(datos["access_token"])
    integraciones.guardar_outlook_microsoft(usuario_id, correo, datos["refresh_token"])
    with _candado_token:
        _guardar(usuario_id, datos)
    return correo


def _graph_error(usuario_id: str, error: microsoft.ErrorMicrosoft) -> ErrorOutlook:
    if error.revocado:
        olvidar(usuario_id)
        desconectado(usuario_id, str(error))
        return ErrorOutlook("Microsoft retiro el acceso a tu Outlook: vuelve a conectarlo en Integraciones.")
    return ErrorOutlook(str(error))


def _graph(usuario_id: str, funcion, *args):
    try:
        return funcion(token(usuario_id), *args)
    except microsoft.ErrorMicrosoft as error:
        raise _graph_error(usuario_id, error) from error


def _g_persona(p: dict | None) -> str:
    datos = (p or {}).get("emailAddress") or {}
    return _persona({"name": datos.get("name"), "email": datos.get("address")})


def _g_correo(p: dict | None) -> str:
    return (((p or {}).get("emailAddress") or {}).get("address") or "").lower()


def _g_texto(m: dict) -> str:
    for campo in ("uniqueBody", "body"):
        contenido = ((m.get(campo) or {}).get("content") or "").strip()
        if contenido:
            if (m.get(campo) or {}).get("contentType", "text").lower() == "html":
                return _texto({"html": contenido})
            return contenido
    return (m.get("bodyPreview") or "").strip()


def _g_id(usuario_id: str, m: dict) -> str:
    return "o:" + integraciones.corto_de_hilo(usuario_id, m.get("conversationId") or m.get("id") or "")


def _g_conversacion(usuario_id: str, hilo_id: str) -> str:
    """El id de Graph detras de un id corto (o el mismo, si ya venia largo)."""
    largo = integraciones.hilo_de_corto(usuario_id, hilo_id)
    if largo:
        return largo
    if len(hilo_id) > 20:
        return hilo_id
    raise ErrorOutlook("No encuentro ese correo de Outlook. Buscalo de nuevo y usa el id que salga.")


def _g_buscar(usuario_id: str, consulta: str, cuantos: int) -> list[dict]:
    salida, vistos = [], set()
    for m in _graph(usuario_id, microsoft.buscar, consulta, cuantos):
        ident = _g_id(usuario_id, m)
        if ident in vistos:   # varios correos del mismo hilo: uno solo, el mas reciente
            continue
        vistos.add(ident)
        salida.append({"id": ident, "fecha": _fecha(m.get("receivedDateTime")), "de": _g_persona(m.get("from")),
                       "asunto": m.get("subject") or "", "fragmento": (m.get("bodyPreview") or "").strip()})
    return salida


def _g_mensajes(usuario_id: str, hilo_id: str) -> list[dict]:
    return _graph(usuario_id, microsoft.conversacion, _g_conversacion(usuario_id, hilo_id))


def cuenta(usuario_id: str) -> str:
    cuenta_id = integraciones.cuenta_outlook(usuario_id)
    if not cuenta_id:
        raise ErrorOutlook("No tienes Outlook conectado. Conectalo en Integraciones (menu de arriba) "
                           "y vuelve a pedirmelo.")
    return cuenta_id


def direccion(usuario_id: str) -> str:
    return (integraciones.conexion(usuario_id, "outlook") or {}).get("cuenta") or ""


def desconectado(usuario_id: str, motivo: str) -> None:
    """Una sola vez: si ya estaba desconectado no se repite el aviso."""
    actual = integraciones.conexion(usuario_id, "outlook")
    if not actual or actual["estado"] != "conectado":
        return
    integraciones.marcar_desconectado(usuario_id, motivo, app="outlook")
    regla = integraciones.reglas(usuario_id)
    avisos.crear(usuario_id, f"desconexion-ol-{int(time.time())}", None, "Outlook", "Reconecta tu Outlook",
                 "Jarvis perdio el acceso a tu Outlook. Vuelve a conectarlo en Integraciones.",
                 con_whatsapp=bool(regla["whatsapp"]), tipo="sistema", app="outlook")


def explicar(usuario_id: str, error: zernio.ErrorZernio) -> ErrorOutlook:
    """Traduce el error de Zernio y, si la cuenta perdio el permiso, la marca desconectada."""
    if error.status == 412 or (error.codigo or "") in PERDIDO:
        desconectado(usuario_id, str(error))
        return ErrorOutlook("Tu Outlook se desconecto o le falta un permiso: reconectalo en Integraciones.")
    if error.status == 429:
        return ErrorOutlook("Outlook no responde por ahora (limite de uso). Intentalo en un momento.")
    return ErrorOutlook(f"Outlook respondio con un error: {error}")


# --------------------------------------------------------------------------
# Correo (lo usa correo.py)
# --------------------------------------------------------------------------

def _persona(p: dict | None) -> str:
    if not p:
        return ""
    nombre, correo = (p.get("name") or "").strip(), p.get("email") or ""
    return f"{nombre} <{correo}>" if nombre else correo


def _fecha(texto: str | None) -> str:
    return (texto or "")[:16].replace("T", " ")


def _texto(m: dict) -> str:
    limpio = (m.get("clean") or {}).get("text")
    if limpio:
        return limpio.strip()
    if m.get("text"):
        return m["text"].strip()
    sin_etiquetas = re.sub(r"<[^>]+>", " ", m.get("html") or "")
    return re.sub(r"\s+", " ", html.unescape(sin_etiquetas)).strip()


def _de_otro(m: dict, propia: str) -> bool:
    return ((m.get("from") or {}).get("email") or "").lower() != propia


def buscar(usuario_id: str, consulta: str, cuantos: int) -> list[dict]:
    if por_graph(usuario_id):
        return _g_buscar(usuario_id, consulta, cuantos)
    cuenta_id = cuenta(usuario_id)
    propia = direccion(usuario_id).lower()
    try:
        lista = zernio.hilos(cuenta_id, buscar=consulta, limite=cuantos)
    except zernio.ErrorZernio as error:
        raise explicar(usuario_id, error) from error
    salida = []
    for h in lista:
        otros = [p for p in h.get("participants") or [] if (p.get("email") or "").lower() != propia]
        salida.append({"id": f"o:{h.get('id')}",
                       "fecha": _fecha(h.get("latestMessageReceivedAt") or h.get("earliestMessageAt")),
                       "de": _persona(otros[0]) if otros else propia,
                       "asunto": h.get("subject") or "", "fragmento": h.get("snippet") or ""})
    return salida


def _hilo(usuario_id: str, hilo_id: str) -> dict:
    cuenta_id = cuenta(usuario_id)
    try:
        return zernio.hilo(hilo_id, cuenta_id)
    except zernio.ErrorZernio as error:
        raise explicar(usuario_id, error) from error


def leer(usuario_id: str, hilo_id: str) -> list[dict]:
    if por_graph(usuario_id):
        return [{"id": m.get("id", ""), "de": _g_persona(m.get("from")),
                 "para": ", ".join(_g_persona(p) for p in m.get("toRecipients") or []),
                 "fecha": _fecha(m.get("receivedDateTime")), "asunto": m.get("subject") or "",
                 "texto": _g_texto(m)} for m in _g_mensajes(usuario_id, hilo_id)]
    datos = _hilo(usuario_id, hilo_id)
    return [{"id": m.get("id", ""), "de": _persona(m.get("from")),
             "para": ", ".join(_persona(p) for p in m.get("to") or []),
             "fecha": _fecha(m.get("date")), "asunto": m.get("subject") or datos.get("subject") or "",
             "texto": _texto(m)} for m in datos.get("messages") or []]


def a_quien_responder(usuario_id: str, hilo_id: str) -> dict:
    """El ultimo mensaje del hilo que no mando la persona: {mensaje_id, para, asunto}."""
    propia = direccion(usuario_id).lower()
    if por_graph(usuario_id):
        return _g_a_quien_responder(usuario_id, hilo_id, propia)
    datos = _hilo(usuario_id, hilo_id)
    mensajes = datos.get("messages") or []
    ajenos = [m for m in mensajes if _de_otro(m, propia)]
    if ajenos:
        ultimo = ajenos[-1]
        destino = ((ultimo.get("replyTo") or [None])[0] or ultimo.get("from") or {}).get("email", "")
    elif mensajes:
        ultimo = mensajes[-1]
        destino = ((ultimo.get("to") or [{}])[0]).get("email", "")
    else:
        raise ErrorOutlook("Ese hilo de Outlook esta vacio.")
    base = ultimo.get("subject") or datos.get("subject") or ""
    return {"mensaje_id": ultimo.get("id", ""), "para": destino,
            "asunto": base if base.lower().startswith("re:") else f"Re: {base}"}


def _g_a_quien_responder(usuario_id: str, hilo_id: str, propia: str) -> dict:
    mensajes = _g_mensajes(usuario_id, hilo_id)
    ajenos = [m for m in mensajes if _g_correo(m.get("from")) != propia]
    if ajenos:
        ultimo = ajenos[-1]
        destino = _g_correo((ultimo.get("replyTo") or [None])[0] or ultimo.get("from"))
    elif mensajes:
        ultimo = mensajes[-1]
        destino = _g_correo((ultimo.get("toRecipients") or [None])[0])
    else:
        raise ErrorOutlook("Ese hilo de Outlook esta vacio.")
    base = ultimo.get("subject") or ""
    return {"mensaje_id": ultimo.get("id", ""), "para": destino,
            "asunto": base if base.lower().startswith(("re:", "rv:")) else f"Re: {base}"}


def enviar(usuario_id: str, para: list[str], asunto: str, texto: str, clave: str,
           responder_a: str | None = None) -> None:
    if por_graph(usuario_id):
        if responder_a:
            _graph(usuario_id, microsoft.responder, responder_a, para, texto)
        else:
            _graph(usuario_id, microsoft.enviar, para, asunto, texto)
        return
    cuenta_id = cuenta(usuario_id)
    try:
        zernio.enviar_correo(cuenta_id, para, asunto, texto, clave, responder_a)
    except zernio.ErrorZernio as error:
        raise explicar(usuario_id, error) from error


# --------------------------------------------------------------------------
# Avisos de correo nuevo
# --------------------------------------------------------------------------

_por_revisar: set[str] = set()
_ultimo_barrido: dict[str, float] = {}
_candado = threading.Lock()


def recibir(evento: dict) -> str:
    """Evento del webhook de Zernio de una cuenta de Outlook. No lee el mensaje
    (su forma no esta documentada para correo): anota a la persona para revisar."""
    cuenta_id = (evento.get("account") or {}).get("accountId")
    usuario_id = integraciones.usuario_de_outlook(cuenta_id) if cuenta_id else None
    if usuario_id is None:
        return "cuenta ajena"
    tipo = evento.get("event") or ""
    if tipo == "account.disconnected":
        desconectado(usuario_id, "Microsoft o Zernio cortaron la conexion.")
        return "desconectado"
    if tipo != "message.received":
        return "sin accion"
    with _candado:
        _por_revisar.add(usuario_id)
    return "por revisar"


def _procesar(usuario, usuario_id: str, cuenta_id: str, propia: str, h: dict, ref: str, regla: dict) -> bool:
    """True si el hilo quedo resuelto (avisado o descartado)."""
    try:
        datos = zernio.hilo(h.get("id"), cuenta_id)
    except zernio.ErrorZernio as error:
        if error.status == 404:   # lo borraron antes de que lo miraramos
            avisos._resolver(usuario_id, ref)
            return True
        explicar(usuario_id, error)
        return False
    recibidos = [m for m in datos.get("messages") or [] if _de_otro(m, propia)]
    if not recibidos:
        avisos._resolver(usuario_id, ref)
        return True
    m = recibidos[-1]
    correo = {"de": _persona(m.get("from")), "asunto": m.get("subject") or h.get("subject") or "",
              "texto": _texto(m)}
    return _avisar(usuario, usuario_id, correo, f"o:{h.get('id')}", ref, regla)


def _avisar(usuario, usuario_id: str, correo: dict, hilo: str, ref: str, regla: dict) -> bool:
    """Clasifica con las reglas de la persona y avisa si es importante. True si quedo resuelto."""
    intentos = avisos._sumar_intento(usuario_id, ref)
    try:
        veredicto = avisos.clasificar(regla["reglas"], correo, usuario, etiqueta="avisos-outlook")
    except Exception:  # noqa: BLE001 - la IA caida no debe perder el correo
        if intentos < avisos.MAX_INTENTOS:
            return False
        veredicto = {"importante": True, "resumen": correo["asunto"] or "(sin asunto)"}
    if veredicto["importante"]:
        avisos.crear(usuario_id, ref, hilo, correo["de"], correo["asunto"],
                     veredicto["resumen"] or correo["asunto"], con_whatsapp=bool(regla["whatsapp"]),
                     app="outlook")
    avisos._resolver(usuario_id, ref)
    return True


def revisar(usuario_id: str) -> None:
    """Hilos con correo nuevo desde el cursor, del mas viejo al mas nuevo. El
    cursor avanza hasta el ultimo resuelto: si la IA falla, se retoma desde ahi."""
    from . import dispositivos

    conexion = integraciones.conexion(usuario_id, "outlook")
    graph = por_graph(usuario_id)
    cuenta_id = integraciones.cuenta_outlook(usuario_id)
    if not conexion or not (graph or cuenta_id):
        return
    usuario = dispositivos.usuario_para(usuario_id)
    if usuario is None:
        return   # ya no tiene acceso a Jarvis: no se lee su correo
    regla = integraciones.reglas(usuario_id)
    if not regla["activo"] or not regla["reglas"].strip():
        integraciones.mover_cursor(usuario_id, _ahora(), app="outlook")
        return
    desde = conexion["cursor"] or _ahora()
    if graph:
        _g_revisar(usuario, usuario_id, (conexion["cuenta"] or "").lower(), desde, regla)
        return
    try:
        lista = zernio.hilos(cuenta_id, despues=desde, limite=MAX_POR_VUELTA + 1, ascendente=True)
    except zernio.ErrorZernio as error:
        explicar(usuario_id, error)
        return   # 429/5xx: se intenta en la proxima vuelta
    propia = (conexion["cuenta"] or "").lower()
    nuevos = sorted((h for h in lista if _cuando(h.get("latestMessageReceivedAt")) > _cuando(desde)),
                    key=lambda h: _cuando(h.get("latestMessageReceivedAt")))
    cursor = desde
    for h in nuevos[:MAX_POR_VUELTA]:
        recibido = h.get("latestMessageReceivedAt") or ""
        ref = f"ol:{h.get('id')}:{recibido}"
        if not avisos._resuelto(usuario_id, ref) and not _procesar(usuario, usuario_id, cuenta_id, propia,
                                                                     h, ref, regla):
            break
        cursor = recibido
    if cursor != desde:
        integraciones.mover_cursor(usuario_id, cursor, app="outlook")


def _g_revisar(usuario, usuario_id: str, propia: str, desde: str, regla: dict) -> None:
    """Lo que entro a la bandeja desde el cursor. Se pide desde el mismo segundo
    (ge) y lo ya resuelto se salta por su ref: no se pierde un correo que llego
    en el mismo segundo que el ultimo revisado."""
    inicio = _cuando(desde).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        lista = microsoft.nuevos(token(usuario_id), inicio, MAX_POR_VUELTA)
    except ErrorOutlook:
        return
    except microsoft.ErrorMicrosoft as error:
        _graph_error(usuario_id, error)
        return   # 429/5xx: se intenta en la proxima vuelta
    cursor = desde
    for m in lista:
        recibido = m.get("receivedDateTime") or ""
        ref = "olg:" + hashlib.sha256((m.get("id") or "").encode()).hexdigest()[:24]
        if _g_correo(m.get("from")) != propia and not avisos._resuelto(usuario_id, ref):
            correo = {"de": _g_persona(m.get("from")), "asunto": m.get("subject") or "", "texto": _g_texto(m)}
            if not _avisar(usuario, usuario_id, correo, _g_id(usuario_id, m), ref, regla):
                break
        cursor = recibido or cursor
    if cursor != desde:
        integraciones.mover_cursor(usuario_id, cursor, app="outlook")


def una_vuelta() -> None:
    ahora = time.time()
    with _candado:
        anotados = set(_por_revisar)
        _por_revisar.clear()
    for conexion in integraciones.conectados("outlook"):
        usuario_id = conexion["usuario_id"]
        cada_cuanto = BARRIDO_GRAPH if conexion["token"] else BARRIDO
        if usuario_id not in anotados and ahora - _ultimo_barrido.get(usuario_id, 0) < cada_cuanto:
            continue
        _ultimo_barrido[usuario_id] = ahora
        try:
            revisar(usuario_id)
        except Exception as error:  # noqa: BLE001 - un buzon roto no frena a los demas
            print(f"  AVISO: fallo la revision de Outlook de {usuario_id}: {error}")
    try:
        avisos.mandar_pendientes()
    except Exception as error:  # noqa: BLE001
        print(f"  AVISO: fallo el envio de avisos de Outlook: {error}")


def cada() -> int:
    try:
        return max(10, int(os.getenv("JARVIS_OUTLOOK_CADA", "30")))
    except ValueError:
        return 30


def arrancar() -> None:
    if not (microsoft.configurado() or zernio.configurado()):
        print("  Outlook: falta la app de Microsoft (MICROSOFT_JARVIS_CLIENT_ID) y Zernio; "
              "Integraciones > Outlook apagado.")
        return

    def vigilar() -> None:
        while True:
            una_vuelta()
            time.sleep(cada())

    threading.Thread(target=vigilar, name="avisos-outlook", daemon=True).start()
