"""La bandeja de Outlook dentro de Jarvis (/apps/correo con ?buzon=outlook).

Devuelve lo mismo que la bandeja de Gmail (apps_correo.py), para que la pantalla
sea una sola. Dos caminos, segun como conecto la persona su Outlook (outlook.via):

- graph (la app propia de Microsoft): la bandeja completa. Carpetas con no
  leidos, conversaciones, leer con HTML e imagenes, adjuntos, responder,
  reenviar, borradores, archivar, eliminar, marcar, mover. Ordenar (y los
  borradores) piden Mail.ReadWrite; sin el, solo leer y enviar.
- zernio (lo de antes): la bandeja de entrada, leer y responder o escribir en
  texto. Sin carpetas, sin ordenar, sin adjuntos ni CC: la pantalla lo muestra
  deshabilitado. Si la app de Microsoft esta configurada en el servidor, pide
  conectar de nuevo con ella; si no, solo dice que con esta conexion no se puede.

Los ids de conversacion son los cortos de integraciones.corto_de_hilo (los de
Graph pasan de 100 caracteres); con "o:" delante son los que entiende correo.py.
Ver docs/superpowers/specs/2026-11-23-apps-correo-design.md.
"""

import base64
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import getaddresses
from urllib.parse import quote

from . import apps_correo, gmail, integraciones, microsoft, outlook, zernio

POR_PAGINA = 50
EN_PARALELO = 8
MAX_INCRUSTADA = 2 * 1024 * 1024
MAX_ADJUNTO = 25 * 1024 * 1024
# Graph recibe los adjuntos dentro del pedido, que no puede pasar de 4 MB (en base64).
MAX_ADJUNTOS_ENVIO = 3 * 1024 * 1024

# Las carpetas fijas: el id que usa la pantalla (el mismo que en Gmail) y su nombre en Graph.
CONOCIDAS = {"INBOX": "inbox", "SENT": "sentitems", "DRAFT": "drafts", "ARCHIVE": "archive",
             "SPAM": "junkemail", "TRASH": "deleteditems"}
NOMBRES = {"INBOX": "Recibidos", "SENT": "Enviados", "DRAFT": "Borradores", "ARCHIVE": "Archivo",
           "SPAM": "Correo no deseado", "TRASH": "Elementos eliminados"}
CAMPOS_LISTA = ("id,conversationId,subject,from,toRecipients,receivedDateTime,bodyPreview,isRead,flag,"
                "hasAttachments,isDraft,parentFolderId")
CAMPOS_LEER = CAMPOS_LISTA + ",ccRecipients,replyTo,sentDateTime,body,internetMessageId"
_ID_CARPETA = re.compile(r"^[A-Za-z0-9_=+/-]{1,400}$")
NO_ORDENA_ZERNIO = "Conecta Outlook de nuevo con Microsoft para ordenar tu bandeja."
# Sin la app de Microsoft en el servidor no hay a donde reconectar: solo se dice que no se puede.
NO_DISPONIBLE_ZERNIO = "Con esta conexión de Outlook solo se puede leer, responder y escribir correos."
NO_ORDENA_GRAPH = "Agrega el permiso de ordenar en Microsoft (Integraciones > Outlook > Agregar permisos)."


class Prohibido(Exception):
    """La accion no se puede con esta conexion: se le dice a la persona por que.
    `reconectar`: si conectar de nuevo con Microsoft lo arregla (la pantalla muestra la franja)."""

    def __init__(self, mensaje: str, reconectar: bool = True):
        super().__init__(mensaje)
        self.reconectar = reconectar


# --------------------------------------------------------------------------
# Comun
# --------------------------------------------------------------------------

def _ms(fecha: str | None) -> int:
    if not fecha:
        return 0
    try:
        return int(datetime.fromisoformat(fecha.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0


def _dir(p: dict | None) -> dict:
    datos = (p or {}).get("emailAddress") or {}
    return {"nombre": (datos.get("name") or "").strip(), "correo": (datos.get("address") or "").strip()}


def _lista_de(personas: list | None) -> str:
    salida = []
    for p in personas or []:
        d = _dir(p)
        if d["correo"]:
            salida.append(f"{d['nombre']} <{d['correo']}>" if d["nombre"] and d["nombre"] != d["correo"] else d["correo"])
    return ", ".join(salida)


def _corto(nombre: str, correo: str, propio: str) -> str:
    if correo and correo.lower() == (propio or "").lower():
        return "yo"
    return (nombre or correo.split("@")[0] or "?").strip().strip('"')


def _limpiar_html(contenido: str) -> str:
    return apps_correo.limpiar_html(contenido)


def _remotas(contenido: str) -> bool:
    return bool(re.search(r"""(?i)(src|background)\s*=\s*["']?\s*https?:""", contenido or ""))


def _token(usuario_id: str) -> str:
    return outlook.token(usuario_id)


def ordenar(usuario_id: str) -> bool:
    return outlook.via(usuario_id) == "graph" and outlook.puede_ordenar(usuario_id)


def _no_por_zernio() -> Prohibido:
    """Lo que no se puede por Zernio: con la app de Microsoft se arregla reconectando."""
    if microsoft.configurado():
        return Prohibido(NO_ORDENA_ZERNIO)
    return Prohibido(NO_DISPONIBLE_ZERNIO, reconectar=False)


def _exigir_ordenar(usuario_id: str) -> str:
    if outlook.via(usuario_id) != "graph":
        raise _no_por_zernio()
    if not outlook.puede_ordenar(usuario_id):
        raise Prohibido(NO_ORDENA_GRAPH, reconectar=microsoft.configurado())
    return _token(usuario_id)


# --------------------------------------------------------------------------
# Estado y carpetas
# --------------------------------------------------------------------------

def estado(usuario_id: str) -> dict:
    via = outlook.via(usuario_id)
    if via is None:
        return {"conectado": False}
    if ordenar(usuario_id):
        motivo, reconectar = "", False
    else:
        falta = _no_por_zernio() if via == "zernio" else Prohibido(NO_ORDENA_GRAPH, microsoft.configurado())
        motivo, reconectar = str(falta), falta.reconectar
    # reconectar: si se muestra la franja de arriba (con la app de Microsoft hay a donde ir)
    return {"conectado": True, "cuenta": outlook.direccion(usuario_id), "via": via,
            "modificar": not motivo, "historyId": marca(usuario_id), "motivo": motivo, "reconectar": reconectar}


def carpetas(usuario_id: str) -> list[dict]:
    if outlook.via(usuario_id) == "zernio":
        return [{"id": "INBOX", "nombre": "Recibidos", "propia": False, "no_leidos": 0, "total": 0}]
    token = _token(usuario_id)
    campos = {"$select": "id,displayName,unreadItemCount,totalItemCount"}

    def fija(clave: str):
        try:
            return clave, microsoft._api("GET", f"/me/mailFolders/{CONOCIDAS[clave]}", token, params=campos)
        except microsoft.ErrorMicrosoft as error:
            if error.revocado:
                raise
            return clave, None   # una cuenta sin Archivo, por ejemplo

    with ThreadPoolExecutor(max_workers=EN_PARALELO) as grupo:
        fijas = dict(grupo.map(fija, CONOCIDAS))
    salida, ids_fijos = [], set()
    for clave, datos in fijas.items():
        if not datos:
            continue
        ids_fijos.add(datos.get("id"))
        salida.append({"id": clave, "nombre": NOMBRES[clave], "propia": False,
                       "no_leidos": int(datos.get("unreadItemCount") or 0),
                       "total": int(datos.get("totalItemCount") or 0)})
    propias = []
    for ruta in ("/me/mailFolders", "/me/mailFolders/inbox/childFolders"):
        try:
            lista = microsoft._api("GET", ruta, token, params={**campos, "$top": 100}).get("value") or []
        except microsoft.ErrorMicrosoft as error:
            if error.revocado:
                raise
            lista = []
        for f in lista:
            if f.get("id") in ids_fijos or f.get("id") in {p["id"] for p in propias}:
                continue
            nombre = (f.get("displayName") or "").strip()
            if not nombre or nombre.lower() in {"outbox", "bandeja de salida", "conversation history",
                                                "historial de conversaciones", "sync issues"}:
                continue
            propias.append({"id": f["id"], "nombre": nombre, "propia": True, "color": None,
                            "no_leidos": int(f.get("unreadItemCount") or 0), "total": int(f.get("totalItemCount") or 0)})
    return salida + propias


def _carpeta_valida(carpeta: str) -> str:
    if carpeta in CONOCIDAS:
        return CONOCIDAS[carpeta]
    if not _ID_CARPETA.match(carpeta or ""):
        raise ValueError("Carpeta desconocida.")
    return carpeta


# --------------------------------------------------------------------------
# Lista
# --------------------------------------------------------------------------

def _resumenes(usuario_id: str, mensajes: list[dict], propio: str) -> list[dict]:
    """Un renglon por conversacion (en el orden de los correos, el mas nuevo primero)."""
    grupos: dict[str, list[dict]] = {}
    for m in mensajes:
        grupos.setdefault(m.get("conversationId") or m.get("id"), []).append(m)
    salida = []
    for conversacion, lista in grupos.items():
        ultimo = lista[0]
        remitentes: list[str] = []
        for m in reversed(lista):
            d = _dir(m.get("from"))
            nombre = _corto(d["nombre"], d["correo"], propio)
            if nombre not in remitentes:
                remitentes.append(nombre)
        salida.append({
            "id": integraciones.corto_de_hilo(usuario_id, conversacion),
            "asunto": ultimo.get("subject") or "(sin asunto)",
            "remitentes": remitentes or ["?"],
            "para": [_dir(p)["correo"] for p in ultimo.get("toRecipients") or [] if _dir(p)["correo"]],
            "fragmento": gmail.vista_previa(ultimo.get("bodyPreview")),
            "fecha": _ms(ultimo.get("receivedDateTime")),
            "no_leido": any(not m.get("isRead", True) for m in lista),
            "destacado": any(((m.get("flag") or {}).get("flagStatus") == "flagged") for m in lista),
            "adjuntos": any(m.get("hasAttachments") for m in lista),
            "cantidad": len(lista),
            "etiquetas": [],
            "ultimo_id": ultimo.get("id"),
            "_mensajes": mensajes_para_leidos(lista),   # para correos_leidos.aplicar
        })
    return salida


def mensajes_para_leidos(mensajes: list[dict]) -> list[dict]:
    """Cada correo con lo que dice Outlook (isRead) y su fecha. Los borradores no cuentan."""
    return [{"id": m["id"], "no_leido": not m.get("isRead", True), "fecha": _ms(m.get("receivedDateTime"))}
            for m in mensajes if m.get("id") and not m.get("isDraft")]


def hilos(usuario_id: str, carpeta: str, consulta: str, pagina: str) -> tuple[list[dict], str | None]:
    if outlook.via(usuario_id) == "zernio":
        return _z_hilos(usuario_id, consulta), None
    token = _token(usuario_id)
    propio = outlook.direccion(usuario_id)
    if pagina:
        if not pagina.startswith(microsoft.URL_GRAPH + "/me/"):
            raise ValueError("Pagina invalida.")
        datos = microsoft._api("GET", pagina, token)
    else:
        params: dict = {"$top": POR_PAGINA, "$select": CAMPOS_LISTA}
        limpia = (consulta or "").replace('"', " ").strip()
        if limpia:
            params["$search"] = f'"{limpia}"'   # Graph no deja ordenar junto con $search: ya viene por relevancia
        elif carpeta == "STARRED":
            params["$filter"] = "flag/flagStatus eq 'flagged'"
        else:
            params["$orderby"] = "receivedDateTime desc"
        if carpeta in ("", "STARRED"):   # buscar sin carpeta = en todo el buzon
            ruta = "/me/messages"
        else:
            ruta = f"/me/mailFolders/{quote(_carpeta_valida(carpeta), safe='')}/messages"
        datos = microsoft._api("GET", ruta, token, params=params)
    return _resumenes(usuario_id, datos.get("value") or [], propio), datos.get("@odata.nextLink")


# --------------------------------------------------------------------------
# Leer
# --------------------------------------------------------------------------

def _conversacion(usuario_id: str, hilo_id: str) -> str:
    largo = integraciones.hilo_de_corto(usuario_id, hilo_id)
    if not largo:
        raise LookupError("Ese correo ya no esta en la lista: actualiza la bandeja.")
    return largo


def _mensajes_de(usuario_id: str, token: str, hilo_id: str, campos: str = CAMPOS_LEER) -> list[dict]:
    conversacion = _conversacion(usuario_id, hilo_id)
    filtro = "conversationId eq '{}'".format(conversacion.replace("'", "''"))
    datos = microsoft._api("GET", "/me/messages", token, texto=False,
                           params={"$filter": filtro, "$top": 50, "$select": campos})
    # del mas viejo al mas nuevo; un borrador va al final (abrirlo lo abre para seguir escribiendo)
    return sorted(datos.get("value") or [], key=lambda m: (bool(m.get("isDraft")), m.get("receivedDateTime") or ""))


def _adjuntos(token: str, m: dict) -> tuple[list[dict], dict[str, str]]:
    """(adjuntos para bajar, {cid: data:...} de las imagenes incrustadas)."""
    if not m.get("hasAttachments") and "cid:" not in ((m.get("body") or {}).get("content") or ""):
        return [], {}
    base = f"/me/messages/{quote(m['id'], safe='')}/attachments"
    lista = microsoft._api("GET", base, token, params={"$select": "id,name,contentType,size,isInline"}).get("value") or []
    salida, incrustadas = [], {}
    for a in lista:
        tipo = a.get("contentType") or "application/octet-stream"
        if a.get("isInline") and tipo.startswith("image/") and int(a.get("size") or 0) <= MAX_INCRUSTADA:
            completo = microsoft._api("GET", f"{base}/{quote(a['id'], safe='')}", token)
            cid = (completo.get("contentId") or "").strip("<>")
            if cid and completo.get("contentBytes"):
                incrustadas[cid] = f"data:{tipo};base64,{completo['contentBytes']}"
                continue
        salida.append({"id": a["id"], "mensaje": m["id"], "nombre": a.get("name") or "archivo",
                       "tipo": tipo, "tamano": int(a.get("size") or 0)})
    return salida, incrustadas


def _para_ver(token: str, hilo_id: str, m: dict) -> dict:
    cuerpo = m.get("body") or {}
    contenido = cuerpo.get("content") or ""
    if (cuerpo.get("contentType") or "").lower() == "html":
        contenido = _limpiar_html(contenido)
    else:
        contenido = apps_correo._texto_a_html(contenido)
    adjuntos, incrustadas = _adjuntos(token, m)
    for cid, datos in incrustadas.items():
        contenido = contenido.replace(f"cid:{cid}", datos)
    de = _dir(m.get("from"))
    fecha = m.get("receivedDateTime") or m.get("sentDateTime")
    return {
        "id": m.get("id"), "hilo": hilo_id,
        "de": {"nombre": de["nombre"] or de["correo"], "correo": de["correo"]},
        "para": _lista_de(m.get("toRecipients")), "cc": _lista_de(m.get("ccRecipients")),
        "asunto": m.get("subject") or "", "fecha": _ms(fecha), "fecha_texto": (fecha or "")[:16].replace("T", " "),
        # Para responder en Outlook se usa el id del mensaje de Graph (createReply), no el Message-ID.
        "message_id": m.get("id"), "referencias": "",
        "fragmento": gmail.vista_previa(m.get("bodyPreview")), "no_leido": not m.get("isRead", True),
        "etiquetas": [], "borrador": bool(m.get("isDraft")),
        "html": contenido, "imagenes_remotas": _remotas(contenido), "adjuntos": adjuntos,
    }


def hilo(usuario_id: str, hilo_id: str) -> dict:
    if outlook.via(usuario_id) == "zernio":
        return _z_hilo(usuario_id, hilo_id)
    token = _token(usuario_id)
    mensajes = _mensajes_de(usuario_id, token, hilo_id)
    with ThreadPoolExecutor(max_workers=EN_PARALELO) as grupo:
        vistos = list(grupo.map(lambda m: _para_ver(token, hilo_id, m), mensajes))
    sin_leer = [m["id"] for m in mensajes if not m.get("isRead", True) and not m.get("isDraft")]
    if sin_leer and ordenar(usuario_id):   # abrirlo lo marca leido, como en Outlook
        _en_paralelo(lambda i: microsoft._api("PATCH", f"/me/messages/{quote(i, safe='')}", token,
                                              json={"isRead": True}), sin_leer)
    return {"id": hilo_id, "mensajes": vistos, "cuenta": outlook.direccion(usuario_id)}


def adjunto(usuario_id: str, mensaje_id: str, adjunto_id: str) -> bytes:
    if outlook.via(usuario_id) != "graph":
        raise _no_por_zernio()
    ruta = f"/me/messages/{quote(mensaje_id, safe='')}/attachments/{quote(adjunto_id, safe='')}/$value"
    return microsoft.crudo(ruta, _token(usuario_id), MAX_ADJUNTO)


def borrador_de(usuario_id: str, mensaje_id: str) -> str:
    """En Outlook el borrador es el mismo mensaje (en la carpeta Borradores)."""
    _exigir_ordenar(usuario_id)
    return mensaje_id


# --------------------------------------------------------------------------
# Acciones
# --------------------------------------------------------------------------

def _en_paralelo(funcion, elementos) -> None:
    with ThreadPoolExecutor(max_workers=EN_PARALELO) as grupo:
        list(grupo.map(funcion, elementos))


def _ids_fijos(token: str) -> dict[str, str]:
    """{id de Graph: clave} de las carpetas fijas, para saber donde esta cada correo."""
    salida = {}
    for clave, nombre in CONOCIDAS.items():
        try:
            salida[microsoft._api("GET", f"/me/mailFolders/{nombre}", token, params={"$select": "id"})["id"]] = clave
        except microsoft.ErrorMicrosoft as error:
            if error.revocado:
                raise
    return salida


def accion(usuario_id: str, ids: list[str], que: str, carpeta: str = "") -> None:
    token = _exigir_ordenar(usuario_id)
    if que in ("mover", "quitar_etiqueta"):
        if not carpeta:
            raise ValueError("Falta la carpeta.")
        destino_propio = _carpeta_valida(carpeta)
    fijos = _ids_fijos(token)
    mensajes = []
    for hilo_id in ids[:200]:
        mensajes += _mensajes_de(usuario_id, token, hilo_id, campos="id,isRead,flag,parentFolderId,isDraft")

    def donde(m: dict) -> str:
        return fijos.get(m.get("parentFolderId"), "PROPIA")

    def mover(lista: list[dict], destino: str) -> None:
        _en_paralelo(lambda m: microsoft._api("POST", f"/me/messages/{quote(m['id'], safe='')}/move", token,
                                              json={"destinationId": destino}), lista)

    def cambiar(lista: list[dict], datos: dict) -> None:
        _en_paralelo(lambda m: microsoft._api("PATCH", f"/me/messages/{quote(m['id'], safe='')}", token,
                                              json=datos), lista)

    propios = ("SENT", "DRAFT")
    if que == "archivar":
        mover([m for m in mensajes if donde(m) == "INBOX"], "archive")
    elif que == "eliminar":
        mover([m for m in mensajes if donde(m) != "TRASH"], "deleteditems")
    elif que == "restaurar":
        mover([m for m in mensajes if donde(m) == "TRASH"], "inbox")
    elif que == "spam":
        mover([m for m in mensajes if donde(m) not in (*propios, "TRASH", "SPAM")], "junkemail")
    elif que == "no_spam":
        mover([m for m in mensajes if donde(m) == "SPAM"], "inbox")
    elif que == "a_recibidos":
        mover([m for m in mensajes if donde(m) in ("ARCHIVE", "PROPIA")], "inbox")
    elif que == "mover":
        mover([m for m in mensajes if donde(m) == "INBOX"], destino_propio)
    elif que == "quitar_etiqueta":
        mover([m for m in mensajes if m.get("parentFolderId") == destino_propio], "inbox")
    elif que in ("leido", "no_leido"):
        leido = que == "leido"
        cambiar([m for m in mensajes if bool(m.get("isRead")) != leido and not m.get("isDraft")], {"isRead": leido})
    elif que in ("destacar", "quitar_estrella"):
        estado_ = "flagged" if que == "destacar" else "notFlagged"
        lista = [m for m in mensajes if not m.get("isDraft")]
        if que == "destacar":
            lista = lista[-1:]   # como Outlook: se marca el ultimo correo de la conversacion
        cambiar(lista, {"flag": {"flagStatus": estado_}})
    else:
        raise ValueError(f"Accion desconocida: {que}")


# --------------------------------------------------------------------------
# Redactar, borradores y enviar (Graph)
# --------------------------------------------------------------------------

def _destinos(texto: str) -> list[dict]:
    return [{"emailAddress": {"address": correo, **({"name": nombre} if nombre else {})}}
            for nombre, correo in getaddresses([texto or ""]) if "@" in correo]


def _mensaje(campos: dict) -> dict:
    return {"subject": campos.get("asunto") or "",
            "body": {"contentType": "HTML", "content": campos.get("html") or ""},
            "toRecipients": _destinos(campos.get("para")), "ccRecipients": _destinos(campos.get("cc")),
            "bccRecipients": _destinos(campos.get("cco"))}


def _poner_adjuntos(token: str, mensaje_id: str, adjuntos: list[tuple[str, str, bytes]]) -> None:
    """Los que faltan (por nombre): guardar varias veces el borrador no los duplica."""
    base = f"/me/messages/{quote(mensaje_id, safe='')}/attachments"
    ya = {a.get("name") for a in microsoft._api("GET", base, token, params={"$select": "id,name,isInline"}).get("value") or []
          if not a.get("isInline")}
    for nombre, tipo, datos in adjuntos:
        if nombre in ya:
            continue
        microsoft._api("POST", base, token, json={
            "@odata.type": "#microsoft.graph.fileAttachment", "name": nombre,
            "contentType": tipo or "application/octet-stream", "contentBytes": base64.b64encode(datos).decode()})
        ya.add(nombre)


def adjuntos_originales(usuario_id: str, originales: list[dict]) -> list[tuple[str, str, bytes]]:
    """Los adjuntos de un correo que se reenvia, bajados de Outlook."""
    salida = []
    for o in originales:
        datos = adjunto(usuario_id, str(o.get("mensaje")), str(o.get("id")))
        salida.append((str(o.get("nombre") or "archivo"), str(o.get("tipo") or "application/octet-stream"), datos))
    return salida


def _armar_borrador(token: str, campos: dict, adjuntos: list) -> str:
    """Crea o actualiza el borrador con todo lo de la ventana de redactar. Devuelve su id."""
    if sum(len(d) for _, _, d in adjuntos) > MAX_ADJUNTOS_ENVIO:
        raise Prohibido("Desde Jarvis, Outlook acepta adjuntos de hasta 3 MB en total por ahora.", reconectar=False)
    borrador = campos.get("borrador_id")
    if not borrador:
        if campos.get("responder_message_id"):
            original = quote(campos["responder_message_id"], safe="")
            borrador = microsoft._api("POST", f"/me/messages/{original}/createReply", token, texto=False)["id"]
        else:
            borrador = microsoft._api("POST", "/me/messages", token, json=_mensaje(campos))["id"]
            _poner_adjuntos(token, borrador, adjuntos)
            return borrador
    microsoft._api("PATCH", f"/me/messages/{quote(borrador, safe='')}", token, json=_mensaje(campos))
    _poner_adjuntos(token, borrador, adjuntos)
    return borrador


def guardar_borrador(usuario_id: str, campos: dict, adjuntos: list) -> str:
    return _armar_borrador(_exigir_ordenar(usuario_id), campos, adjuntos)


def descartar_borrador(usuario_id: str, borrador_id: str) -> None:
    token = _exigir_ordenar(usuario_id)
    microsoft._api("DELETE", f"/me/messages/{quote(borrador_id, safe='')}", token)


def enviar(usuario_id: str, campos: dict, adjuntos: list) -> None:
    if outlook.via(usuario_id) == "zernio":
        return _z_enviar(usuario_id, campos, adjuntos)
    token = _token(usuario_id)
    if ordenar(usuario_id):
        borrador = _armar_borrador(token, campos, adjuntos)
        microsoft._api("POST", f"/me/messages/{quote(borrador, safe='')}/send", token)
        return None
    # Sin Mail.ReadWrite no hay borradores: se manda directo (respuesta o nuevo, sin adjuntos).
    if adjuntos:
        raise Prohibido(NO_ORDENA_GRAPH, reconectar=microsoft.configurado())
    para = [d["emailAddress"]["address"] for d in _destinos(campos.get("para"))]
    texto = gmail._sin_html(campos.get("html") or "")
    if campos.get("responder_message_id"):
        microsoft.responder(token, campos["responder_message_id"], para, texto)
    else:
        microsoft.enviar(token, para, campos.get("asunto") or "", texto)
    return None


# --------------------------------------------------------------------------
# Lo nuevo
# --------------------------------------------------------------------------

def marca(usuario_id: str) -> str:
    """Una marca que cambia cuando entra correo o cambian los no leidos de la bandeja."""
    if outlook.via(usuario_id) == "zernio":
        lista = zernio.hilos(integraciones.cuenta_outlook(usuario_id), limite=1)
        return "z:" + (f"{lista[0].get('id')}@{lista[0].get('latestMessageReceivedAt')}" if lista else "")
    token = _token(usuario_id)
    bandeja = microsoft._api("GET", "/me/mailFolders/inbox", token, params={"$select": "unreadItemCount,totalItemCount"})
    ultimo = microsoft._api("GET", "/me/mailFolders/inbox/messages", token,
                            params={"$top": 1, "$orderby": "receivedDateTime desc", "$select": "id"}).get("value") or []
    return f"{(ultimo[0]['id'][-24:] if ultimo else '')}|{bandeja.get('unreadItemCount', 0)}|{bandeja.get('totalItemCount', 0)}"


# --------------------------------------------------------------------------
# Zernio (lo de antes): bandeja de entrada, leer y responder en texto
# --------------------------------------------------------------------------

def _z_cuenta(usuario_id: str) -> str:
    cuenta = integraciones.cuenta_outlook(usuario_id)
    if not cuenta:
        raise outlook.ErrorOutlook("No tienes Outlook conectado: conectalo en Integraciones.")
    return cuenta


def _z_persona(p: dict | None) -> dict:
    return {"nombre": ((p or {}).get("name") or "").strip(), "correo": ((p or {}).get("email") or "").strip()}


def _z_hilos(usuario_id: str, consulta: str) -> list[dict]:
    propio = outlook.direccion(usuario_id)
    lista = zernio.hilos(_z_cuenta(usuario_id), buscar=consulta or "", limite=POR_PAGINA)
    salida = []
    for h in lista:
        otros = [_z_persona(p) for p in h.get("participants") or []
                 if (p.get("email") or "").lower() != propio.lower()]
        salida.append({
            "id": str(h.get("id")), "asunto": h.get("subject") or "(sin asunto)",
            "remitentes": [_corto(o["nombre"], o["correo"], propio) for o in otros[:3]] or ["yo"],
            "para": [], "fragmento": gmail.vista_previa(h.get("snippet")),
            "fecha": _ms(h.get("latestMessageReceivedAt") or h.get("earliestMessageAt")),
            "no_leido": bool(h.get("unreadCount") or h.get("isUnread")), "destacado": False,
            "adjuntos": bool(h.get("hasAttachments")), "cantidad": int(h.get("messageCount") or 1), "etiquetas": [],
            # Zernio no da los ids de cada correo: la marca de Jarvis es del hilo entero
            "_mensajes": [{"id": str(h.get("id")), "no_leido": _z_no_leido(h),
                           "fecha": _ms(h.get("latestMessageReceivedAt") or h.get("earliestMessageAt"))}],
        })
    return salida


def _z_no_leido(h: dict) -> bool | None:
    """Lo que dice Zernio del hilo; None si no lo dice (entonces decide Jarvis)."""
    if "unreadCount" in h:
        return bool(h.get("unreadCount"))
    if "isUnread" in h:
        return bool(h.get("isUnread"))
    return None


def _z_hilo(usuario_id: str, hilo_id: str) -> dict:
    datos = zernio.hilo(hilo_id, _z_cuenta(usuario_id))
    mensajes = []
    for m in datos.get("messages") or []:
        de = _z_persona(m.get("from"))
        contenido = m.get("html") or ""
        contenido = _limpiar_html(contenido) if contenido else apps_correo._texto_a_html(
            (m.get("clean") or {}).get("text") or m.get("text") or "")
        mensajes.append({
            "id": m.get("id"), "hilo": hilo_id, "de": {"nombre": de["nombre"] or de["correo"], "correo": de["correo"]},
            "para": ", ".join(_z_persona(p)["correo"] for p in m.get("to") or []), "cc": "",
            "asunto": m.get("subject") or datos.get("subject") or "", "fecha": _ms(m.get("date")),
            "fecha_texto": (m.get("date") or "")[:16].replace("T", " "),
            "message_id": m.get("id"), "referencias": "",
            "fragmento": gmail.vista_previa((m.get("clean") or {}).get("text") or m.get("text") or "")[:160],
            "no_leido": False, "etiquetas": [], "borrador": False,
            "html": contenido, "imagenes_remotas": _remotas(contenido), "adjuntos": [],
        })
    return {"id": hilo_id, "mensajes": mensajes, "cuenta": outlook.direccion(usuario_id)}


def _z_enviar(usuario_id: str, campos: dict, adjuntos: list) -> None:
    if adjuntos or (campos.get("cc") or "").strip() or (campos.get("cco") or "").strip():
        falta = _no_por_zernio()
        texto = "Con esta conexión de Outlook no se pueden mandar adjuntos ni CC/CCO."
        raise Prohibido(f"{texto} {falta}" if falta.reconectar else texto, reconectar=falta.reconectar)
    para = [d["emailAddress"]["address"] for d in _destinos(campos.get("para"))]
    texto = gmail._sin_html(campos.get("html") or "")
    zernio.enviar_correo(_z_cuenta(usuario_id), para, campos.get("asunto") or "", texto, uuid.uuid4().hex,
                         campos.get("responder_message_id") or None)
