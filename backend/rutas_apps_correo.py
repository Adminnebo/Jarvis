"""Rutas de la bandeja de correo (/apps/correo). Todas con la sesion de la persona y
siempre sobre SU correo: su Gmail (integraciones, app 'gmail'; apps_correo.py) o,
con ?buzon=outlook, su Outlook (apps_correo_outlook.py), con las mismas respuestas.

Leido / no leido: lo que la persona marca en Jarvis (correos_leidos.py) gana sobre lo
que diga el proveedor y funciona con cualquier permiso; si ademas hay permiso de
ordenar, abrir, marcar un hilo o «Marcar todo» lo cambia tambien en Gmail/Outlook
(correos_proveedor.py). Si el proveedor falla, la marca de Jarvis queda igual."""

import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from . import (apps_correo, apps_correo_outlook, avisos_telefono, correos_leidos, correos_proveedor, correos_sin_leer, gmail,
               integraciones, microsoft, outlook, zernio)

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_ADJUNTOS = 25 * 1024 * 1024   # el limite de Gmail para un correo

router = APIRouter()


def _error(status: int, mensaje: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje, **extra})


class _Fallo(Exception):
    def __init__(self, respuesta: JSONResponse):
        self.respuesta = respuesta


def _gmail(peticion: Request, modificar: bool = False) -> tuple[str, dict]:
    """(token de acceso, conexion) de quien pide, o _Fallo con la respuesta de error."""
    usuario_id = peticion.state.usuario.id
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        raise _Fallo(_error(409, "No tienes Gmail conectado.", conectar=True))
    try:
        token = gmail.token_de_acceso(conexion["token"])
        if modificar and not gmail.puede_modificar(conexion["token"]):
            raise _Fallo(_error(403, "Reconecta tu Gmail para archivar, eliminar y mover correos.", reconectar=True))
    except gmail.ErrorGmail as error:
        if error.revocado:
            integraciones.marcar_desconectado(usuario_id, str(error))
            raise _Fallo(_error(409, "Google retiro el acceso: vuelve a conectar tu Gmail.", conectar=True)) from error
        raise _Fallo(_error(502, str(error))) from error
    return token, conexion


def _con_gmail(funcion):
    """Convierte _Fallo y ErrorGmail en respuestas, para no repetirlo en cada ruta."""
    import functools
    import inspect

    if inspect.iscoroutinefunction(funcion):
        @functools.wraps(funcion)
        async def envuelta(*args, **kwargs):
            try:
                return await funcion(*args, **kwargs)
            except _Fallo as fallo:
                return fallo.respuesta
            except gmail.ErrorGmail as error:
                return _error(409 if error.revocado else 502, str(error), conectar=error.revocado)
        return envuelta

    @functools.wraps(funcion)
    def envuelta_sync(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        except _Fallo as fallo:
            return fallo.respuesta
        except gmail.ErrorGmail as error:
            return _error(409 if error.revocado else 502, str(error), conectar=error.revocado)
    return envuelta_sync


def _outlook(funcion):
    """Con ?buzon=outlook la ruta va a apps_correo_outlook: sus errores, en respuestas."""
    import functools
    import inspect

    def traducir(error: Exception, kwargs: dict) -> JSONResponse:
        if kwargs.get("buzon") != "outlook" and not isinstance(error, _Fallo):
            raise error   # en Gmail todo sigue como antes
        if isinstance(error, _Fallo):
            return error.respuesta
        usuario_id = kwargs["peticion"].state.usuario.id
        if isinstance(error, apps_correo_outlook.Prohibido):
            return _error(403, str(error), reconectar=error.reconectar)
        if isinstance(error, microsoft.ErrorMicrosoft):
            if error.revocado:   # lo marca desconectado, como cuando lo usa el chat
                return _error(409, str(outlook._graph_error(usuario_id, error)), conectar=True)
            return _error(error.status if error.status in (404, 413, 429) else 502, str(error))
        if isinstance(error, zernio.ErrorZernio):
            error = outlook.explicar(usuario_id, error)
        if isinstance(error, outlook.ErrorOutlook):
            conectar = "Integraciones" in str(error)
            return _error(409 if conectar else 502, str(error), conectar=conectar)
        if isinstance(error, LookupError):
            return _error(404, str(error))
        if isinstance(error, ValueError):
            return _error(400, str(error))
        raise error

    errores = (_Fallo, apps_correo_outlook.Prohibido, microsoft.ErrorMicrosoft, outlook.ErrorOutlook,
               zernio.ErrorZernio, LookupError, ValueError)
    if inspect.iscoroutinefunction(funcion):
        @functools.wraps(funcion)
        async def envuelta(*args, **kwargs):
            try:
                return await funcion(*args, **kwargs)
            except errores as error:
                return traducir(error, kwargs)
        return envuelta

    @functools.wraps(funcion)
    def envuelta_sync(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        except errores as error:
            return traducir(error, kwargs)
    return envuelta_sync


def _es_outlook(buzon: str) -> bool:
    return buzon == "outlook"


def _buzones(usuario_id: str) -> list[dict]:
    """Los correos que la persona tiene conectados, para el selector de la pestaña."""
    salida = []
    gm = integraciones.conexion(usuario_id)
    if gm and gm["estado"] == "conectado" and gm["token"]:
        salida.append({"id": "gmail", "nombre": "Gmail", "cuenta": gm["cuenta"]})
    via = outlook.via(usuario_id)
    if via:
        salida.append({"id": "outlook", "nombre": "Outlook", "cuenta": outlook.direccion(usuario_id), "via": via})
    return salida


@router.get("/apps/correo")
def pagina():
    return FileResponse(WEB / "apps-correo.html")


@router.get("/api/apps/correo/estado")
@_outlook
@_con_gmail
def estado(peticion: Request, buzon: str = ""):
    """El buzon pedido (o el primero que tenga) y la lista de los que tiene, para el selector."""
    usuario_id = peticion.state.usuario.id
    buzones = _buzones(usuario_id)
    ids = [b["id"] for b in buzones]
    elegido = buzon if buzon in ids else (ids[0] if ids else "gmail")
    comun = {"buzones": buzones, "buzon": elegido, "microsoft": microsoft.configurado(),
             "outlook_disponible": microsoft.configurado() or zernio.configurado(),
             "marcas": correos_leidos.version(usuario_id)}
    if elegido == "outlook":
        return {**apps_correo_outlook.estado(usuario_id), **comun}
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado":
        return {"conectado": False, "configurado": gmail.configurado(), **comun}
    token, conexion = _gmail(peticion)
    return {"conectado": True, "cuenta": conexion["cuenta"], "modificar": gmail.puede_modificar(conexion["token"]),
            "historyId": gmail.perfil(token)["historyId"], "via": "gmail", **comun}


@router.get("/api/apps/correo/contactos")
def contactos_para_el_correo(peticion: Request, q: str = ""):
    """Sugerencias para el Para/CC/CCO desde sus contactos de Google. Sin permiso o sin la
    API, lista vacia y el motivo: el redactor sigue funcionando igual."""
    from . import google_contactos

    if len(q.strip()) < 2:
        return {"contactos": []}
    try:
        return {"contactos": google_contactos.para_el_correo(peticion.state.usuario.id, q[:80])}
    except google_contactos.ErrorContactos as error:
        return {"contactos": [], "motivo": str(error)}


@router.get("/api/apps/correo/etiquetas")
@_outlook
@_con_gmail
def etiquetas(peticion: Request, buzon: str = ""):
    if _es_outlook(buzon):
        return {"etiquetas": apps_correo_outlook.carpetas(peticion.state.usuario.id)}
    token, _ = _gmail(peticion)
    return {"etiquetas": gmail.etiquetas(token)}


@router.get("/api/apps/correo/hilos")
@_outlook
@_con_gmail
def hilos(peticion: Request, etiqueta: str = "INBOX", q: str = "", pagina: str = "", buzon: str = "",
          no_leidos: int = 0):
    """La lista de una carpeta, con el leido/no leido de Jarvis. no_leidos=1: solo los sin leer."""
    usuario_id = peticion.state.usuario.id
    if _es_outlook(buzon):
        if no_leidos:
            lista, siguiente = correos_sin_leer.lista(usuario_id, "outlook", etiqueta, q, pagina)
        else:
            lista, siguiente = apps_correo_outlook.hilos(usuario_id, etiqueta, q, pagina)
            correos_leidos.aplicar(usuario_id, "outlook", lista)
        return {"hilos": lista, "siguiente": siguiente}
    token, conexion = _gmail(peticion)
    if no_leidos:
        lista, siguiente = correos_sin_leer.lista(usuario_id, "gmail", etiqueta, q, pagina, token=token)
        return {"hilos": lista, "siguiente": siguiente}
    ids, siguiente = gmail.hilos(token, etiqueta, q, pagina or None)
    lista = correos_leidos.aplicar(usuario_id, "gmail", apps_correo.hilos_para_lista(token, ids, conexion["cuenta"]))
    return {"hilos": lista, "siguiente": siguiente}


@router.get("/api/apps/correo/hilos/{hilo_id}")
@_outlook
@_con_gmail
def hilo(hilo_id: str, peticion: Request, buzon: str = ""):
    """Abrirlo lo marca leido en Jarvis (y en Gmail/Outlook si hay permiso de ordenar, como
    antes). Cada correo trae su no_leido de antes de abrirlo: los sin leer salen abiertos."""
    usuario_id = peticion.state.usuario.id
    if _es_outlook(buzon):
        datos = apps_correo_outlook.hilo(usuario_id, hilo_id)
        if outlook.via(usuario_id) == "zernio":   # Zernio: la marca es del hilo entero
            correos_leidos.marcar(usuario_id, "outlook", hilo_id, [], True)
            avisos_telefono.vistos_del_hilo(usuario_id, "outlook", hilo_id)
            return datos
        _leer_en_jarvis(usuario_id, "outlook", hilo_id, datos["mensajes"],
                        [{"id": m["id"], "no_leido": m.get("no_leido"), "fecha": m.get("fecha") or 0}
                         for m in datos["mensajes"] if m.get("id") and not m.get("borrador")])
        return datos
    token, conexion = _gmail(peticion)
    datos = gmail.hilo_completo(token, hilo_id)
    mensajes = [apps_correo.mensaje_para_ver(token, m) for m in datos.get("messages", [])]
    _leer_en_jarvis(usuario_id, "gmail", hilo_id, mensajes, apps_correo.mensajes_para_leidos(datos.get("messages", [])))
    sin_leer = any("UNREAD" in (m.get("labelIds") or []) for m in datos.get("messages", []))
    if sin_leer and gmail.puede_modificar(conexion["token"]):
        gmail.modificar_hilos(token, [hilo_id], quitar=["UNREAD"])   # abrirlo lo marca leido, como en Gmail
    return {"id": hilo_id, "mensajes": mensajes, "cuenta": conexion["cuenta"]}


def _leer_en_jarvis(usuario_id: str, buzon: str, hilo_id: str, vistos: list[dict], mensajes: list[dict]) -> None:
    """Pone en cada correo que se ve su no_leido de Jarvis (antes de abrirlo) y lo marca leido."""
    estados = correos_leidos.estado_de_mensajes(usuario_id, buzon, hilo_id, mensajes)
    for m in vistos:
        if m.get("id") in estados:
            m["no_leido"] = estados[m["id"]]
    correos_leidos.marcar(usuario_id, buzon, hilo_id, [m["id"] for m in mensajes], True)
    avisos_telefono.vistos_del_hilo(usuario_id, buzon, hilo_id)


# Lo que se puede mostrar dentro de Jarvis; lo demas se baja (un HTML adjunto no se abre aqui).
VER_EN_LINEA = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "application/pdf")


@router.get("/api/apps/correo/adjunto/{mensaje_id}/{adjunto_id}")
@_outlook
@_con_gmail
def adjunto(mensaje_id: str, adjunto_id: str, peticion: Request, nombre: str = "archivo",
            tipo: str = "application/octet-stream", ver: int = 0, buzon: str = ""):
    if _es_outlook(buzon):
        datos = apps_correo_outlook.adjunto(peticion.state.usuario.id, mensaje_id, adjunto_id)
    else:
        token, _ = _gmail(peticion)
        datos = gmail.adjunto(token, mensaje_id, adjunto_id)
    nombre_seguro = quote(nombre.replace("\r", " ").replace("\n", " "), safe="")
    tipo_limpio = tipo.split(";")[0].strip().lower() or "application/octet-stream"
    if _es_outlook(buzon) and tipo_limpio not in VER_EN_LINEA:
        ver = 0
    disposicion = "inline" if ver else "attachment"
    return Response(datos, media_type=tipo_limpio, headers={
        "Content-Disposition": f"{disposicion}; filename*=UTF-8''{nombre_seguro}",
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


class Accion(BaseModel):
    ids: list[str]
    accion: str
    etiqueta: str = ""


@router.post("/api/apps/correo/acciones")
@_outlook
@_con_gmail
def acciones(peticion: Request, datos: Accion, buzon: str = ""):
    usuario_id = peticion.state.usuario.id
    if datos.accion in ("leido", "no_leido"):
        return _marcar(peticion, datos, buzon)
    if _es_outlook(buzon):
        apps_correo_outlook.accion(usuario_id, datos.ids, datos.accion, datos.etiqueta)
        if datos.accion in SACAN_DE_RECIBIDOS:
            correos_leidos.olvidar_sin_leer(usuario_id, "outlook", datos.ids)
        return {"ok": True}
    token, _ = _gmail(peticion, modificar=True)
    ids = datos.ids[:200]
    if datos.accion == "eliminar":
        gmail.papelera(token, ids)
    elif datos.accion == "restaurar":
        gmail.restaurar(token, ids)
    else:
        try:
            agregar, quitar = apps_correo.etiquetas_de_accion(datos.accion, datos.etiqueta)
        except ValueError as error:
            return _error(400, str(error))
        gmail.modificar_hilos(token, ids, agregar=agregar, quitar=quitar)
    if datos.accion in SACAN_DE_RECIBIDOS:
        correos_leidos.olvidar_sin_leer(usuario_id, "gmail", ids)
    return {"ok": True}


# Lo que saca un hilo de Recibidos: su «no leido» de Jarvis ya no tiene que contarse.
SACAN_DE_RECIBIDOS = ("archivar", "eliminar", "spam", "mover")


def _marcar(peticion: Request, datos: Accion, buzon: str) -> dict:
    """Leido / no leido: siempre en Jarvis (con cualquier permiso). Con permiso de ordenar,
    tambien en Gmail/Outlook. `solo_jarvis`: si quedo solo en Jarvis; `no_sincronizados`:
    los hilos que Gmail/Outlook no aceptaron (en Jarvis quedaron igual)."""
    usuario_id = peticion.state.usuario.id
    leido = datos.accion == "leido"
    ids = datos.ids[:200]
    if _es_outlook(buzon):
        correos_sin_leer.marcar_hilos(usuario_id, "outlook", ids, leido)
    else:
        token, _ = _gmail(peticion)
        correos_sin_leer.marcar_hilos(usuario_id, "gmail", ids, leido, token=token)
    proveedor = correos_proveedor.hilos(usuario_id, "outlook" if _es_outlook(buzon) else "gmail", ids, leido)
    return {"ok": True, "solo_jarvis": proveedor["sin_permiso"], "no_sincronizados": proveedor["fallidos"]}


class LeerTodo(BaseModel):
    etiqueta: str = "INBOX"
    q: str = ""
    visibles: list[str] = []


@router.post("/api/apps/correo/leer-todo")
@_outlook
@_con_gmail
def leer_todo(peticion: Request, datos: LeerTodo, buzon: str = ""):
    """«Marcar todo como leido» de la carpeta (o pestaña) que se ve: en Jarvis y, con permiso
    de ordenar, en Gmail/Outlook. `clave` sirve para Deshacer."""
    usuario_id = peticion.state.usuario.id
    if _es_outlook(buzon):
        hecho = correos_sin_leer.leer_todo(usuario_id, "outlook", datos.etiqueta, datos.q, datos.visibles)
    else:
        token, _ = _gmail(peticion)
        hecho = correos_sin_leer.leer_todo(usuario_id, "gmail", datos.etiqueta, datos.q, datos.visibles, token=token)
    return {"ok": True, "cuantos": len(hecho["hilos"]), "hilos": hecho["hilos"][:200], "clave": hecho["clave"],
            "proveedor": hecho["proveedor"], "quedan": hecho["quedan"]}


class Deshacer(BaseModel):
    clave: str


@router.post("/api/apps/correo/leer-todo/deshacer")
def deshacer_leer_todo(peticion: Request, datos: Deshacer):
    """Deshace «Marcar todo como leido»: en Jarvis y en Gmail/Outlook. Solo quien lo hizo."""
    try:
        hecho = correos_sin_leer.deshacer_leer_todo(peticion.state.usuario.id, datos.clave)
    except LookupError as error:
        return _error(410, str(error))
    return {"ok": True, **hecho}


@router.get("/api/apps/correo/no-leidos")
def no_leidos(peticion: Request):
    """Cuantas conversaciones sin leer hay en Recibidos de cada buzon (con lo de Jarvis)."""
    return {"buzones": correos_sin_leer.contar_todos(peticion.state.usuario.id)}


async def _correo_del_formulario(peticion: Request, token: str, cuenta: str) -> tuple[bytes, dict]:
    """Arma el MIME con lo que manda la ventana de redactar. Lanza _Fallo si los adjuntos pasan el limite."""
    formulario = await peticion.form()
    campo = lambda nombre: str(formulario.get(nombre) or "")  # noqa: E731
    adjuntos, total = [], 0
    for subido in formulario.getlist("adjuntos"):
        if isinstance(subido, UploadFile):
            datos = await subido.read()
            total += len(datos)
            adjuntos.append((subido.filename or "archivo", subido.content_type or "application/octet-stream", datos))
    try:
        originales = json.loads(campo("adjuntos_originales") or "[]")
    except ValueError:
        originales = []
    for original in originales if isinstance(originales, list) else []:
        datos = gmail.adjunto(token, str(original.get("mensaje")), str(original.get("id")))
        total += len(datos)
        adjuntos.append((str(original.get("nombre") or "archivo"), str(original.get("tipo") or "application/octet-stream"), datos))
    if total > MAX_ADJUNTOS:
        raise _Fallo(_error(413, "Los adjuntos pasan de 25 MB: Gmail no los acepta."))
    responder = None
    if campo("responder_message_id"):
        responder = {"message_id": campo("responder_message_id"), "referencias": campo("responder_referencias")}
    crudo = apps_correo.armar_mime(de=cuenta, para=campo("para"), cc=campo("cc"), cco=campo("cco"),
                                   asunto=campo("asunto"), html=campo("html"), adjuntos=adjuntos, responder=responder)
    return crudo, {"hilo": campo("hilo") or None, "borrador_id": campo("borrador_id") or None,
                   "hay_destino": any(campo(c).strip() for c in ("para", "cc", "cco"))}


async def _formulario_outlook(peticion: Request) -> tuple[dict, list]:
    """Los campos de la ventana de redactar y los adjuntos (los nuevos y los del correo reenviado)."""
    formulario = await peticion.form()
    campos = {c: str(formulario.get(c) or "") for c in (
        "para", "cc", "cco", "asunto", "html", "hilo", "borrador_id", "responder_message_id")}
    adjuntos, total = [], 0
    for subido in formulario.getlist("adjuntos"):
        if isinstance(subido, UploadFile):
            datos = await subido.read()
            total += len(datos)
            adjuntos.append((subido.filename or "archivo", subido.content_type or "application/octet-stream", datos))
    try:
        originales = json.loads(str(formulario.get("adjuntos_originales") or "[]"))
    except ValueError:
        originales = []
    if isinstance(originales, list) and originales:
        adjuntos += apps_correo_outlook.adjuntos_originales(peticion.state.usuario.id, originales)
    if sum(len(d) for _, _, d in adjuntos) > MAX_ADJUNTOS:
        raise _Fallo(_error(413, "Los adjuntos pasan de 25 MB."))
    return campos, adjuntos


@router.put("/api/apps/correo/borrador")
@_outlook
@_con_gmail
async def guardar_borrador(peticion: Request, buzon: str = ""):
    if _es_outlook(buzon):
        campos, adjuntos = await _formulario_outlook(peticion)
        borrador = apps_correo_outlook.guardar_borrador(peticion.state.usuario.id, campos, adjuntos)
        return {"id": borrador, "mensaje": borrador}
    token, conexion = _gmail(peticion, modificar=True)
    crudo, datos = await _correo_del_formulario(peticion, token, conexion["cuenta"])
    guardado = gmail.guardar_borrador(token, crudo, datos["borrador_id"], datos["hilo"])
    return {"id": guardado.get("id"), "mensaje": (guardado.get("message") or {}).get("id")}


@router.delete("/api/apps/correo/borrador/{borrador_id}")
@_outlook
@_con_gmail
def descartar_borrador(borrador_id: str, peticion: Request, buzon: str = ""):
    if _es_outlook(buzon):
        apps_correo_outlook.descartar_borrador(peticion.state.usuario.id, borrador_id)
        return {"ok": True}
    token, _ = _gmail(peticion, modificar=True)
    gmail.borrar_borrador(token, borrador_id)
    return {"ok": True}


@router.post("/api/apps/correo/enviar")
@_outlook
@_con_gmail
async def enviar(peticion: Request, buzon: str = ""):
    if _es_outlook(buzon):
        campos, adjuntos = await _formulario_outlook(peticion)
        if not any(campos[c].strip() for c in ("para", "cc", "cco")):
            return _error(400, "Falta a quién enviarlo.")
        apps_correo_outlook.enviar(peticion.state.usuario.id, campos, adjuntos)
        return {"ok": True}
    token, conexion = _gmail(peticion)
    crudo, datos = await _correo_del_formulario(peticion, token, conexion["cuenta"])
    if not datos["hay_destino"]:
        return _error(400, "Falta a quién enviarlo.")
    if datos["borrador_id"] and gmail.puede_modificar(conexion["token"]):
        gmail.guardar_borrador(token, crudo, datos["borrador_id"], datos["hilo"])
        enviado = gmail.enviar_borrador(token, datos["borrador_id"])   # asi no queda el borrador suelto
    else:
        enviado = gmail.enviar_mime(token, crudo, datos["hilo"])
    return {"ok": True, "id": enviado.get("id")}


@router.get("/api/apps/correo/cambios")
@_outlook
@_con_gmail
def cambios(peticion: Request, desde: str, buzon: str = "", marcas: str = ""):
    """Si hay algo nuevo. `marcas`: la version de leido/no leido de Jarvis que tiene la
    pantalla; si cambio (se marco en otro aparato o desde el chat), tambien hay."""
    usuario_id = peticion.state.usuario.id
    version = correos_leidos.version(usuario_id)
    otra = bool(marcas) and marcas != version
    if _es_outlook(buzon):
        ahora = apps_correo_outlook.marca(usuario_id)
        return {"historyId": ahora, "hay": ahora != desde or otra, "marcas": version}
    token, _ = _gmail(peticion)
    try:
        datos = gmail.cambios(token, desde)
    except gmail.ErrorGmail as error:
        if error.status != 404:
            raise
        return {"historyId": gmail.perfil(token)["historyId"], "hay": True, "marcas": version}   # demasiado viejo: recargar todo
    return {"historyId": datos["historyId"], "hay": bool(datos["hilos"]) or otra, "marcas": version}


@router.get("/api/apps/correo/borrador-de/{mensaje_id}")
@_outlook
@_con_gmail
def borrador_de(mensaje_id: str, peticion: Request, buzon: str = ""):
    if _es_outlook(buzon):
        return {"id": apps_correo_outlook.borrador_de(peticion.state.usuario.id, mensaje_id)}
    token, _ = _gmail(peticion)
    borrador_id = gmail.borrador_de_mensaje(token, mensaje_id)
    return {"id": borrador_id} if borrador_id else _error(404, "Ese borrador ya no existe.")
