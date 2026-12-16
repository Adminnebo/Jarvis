"""Pasar el leido / no leido de Jarvis tambien a Gmail y Outlook (pedido de Ed, 2026-12-16).

Solo cuando la cuenta dio el permiso de ordenar: Gmail con gmail.modify (quita o pone la
etiqueta UNREAD) y Outlook con la app de Microsoft y Mail.ReadWrite (isRead). Sin ese
permiso, o con Outlook por Zernio, la marca queda solo en Jarvis (correos_leidos.py),
como antes. Nunca falla por esto: si Gmail u Outlook no responden, la marca de Jarvis
queda y se devuelve cuantos no se pudieron pasar.

- hilos(): unos pocos hilos (marcar uno, el chat, la voz). Es el mismo camino que ya usaba
  la pestaña al marcar un hilo: gmail.modificar_hilos y apps_correo_outlook.accion.
- mensajes(): muchos correos de una vez («Marcar todo como leido» y su Deshacer), con
  batchModify de Gmail y $batch de Graph, hasta MAX_SINCRONIZAR por vez.
"""

from . import apps_correo, apps_correo_outlook, gmail, integraciones, microsoft, outlook

MAX_SINCRONIZAR = 500


def _resultado(sincronizados: int = 0, fallidos: int = 0, sin_permiso: bool = False, quedan: int = 0,
               ids: list[str] | None = None) -> dict:
    return {"sincronizados": sincronizados, "fallidos": fallidos, "sin_permiso": sin_permiso,
            "quedan": quedan, "ids": ids or []}


def _token_gmail(usuario_id: str) -> str | None:
    """El token si la persona tiene Gmail conectado con el permiso de ordenar; si no, None."""
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        return None
    try:
        if not gmail.puede_modificar(conexion["token"]):
            return None
        return gmail.token_de_acceso(conexion["token"])
    except gmail.ErrorGmail:
        return None


def puede(usuario_id: str, buzon: str) -> bool:
    """Si esa cuenta deja cambiar el leido en el proveedor."""
    if buzon == "gmail":
        return _token_gmail(usuario_id) is not None
    try:
        return apps_correo_outlook.ordenar(usuario_id)   # Graph con Mail.ReadWrite; Zernio, no
    except Exception:  # noqa: BLE001
        return False


def _aviso(que: str, error: Exception) -> None:
    print(f"  correos_proveedor: {que} ({type(error).__name__}).")   # sin datos del correo ni tokens


def hilos(usuario_id: str, buzon: str, ids: list[str], leido: bool) -> dict:
    """Pasa leido / no leido de unos hilos al proveedor, uno por uno, como la pestaña."""
    ids = list(dict.fromkeys(str(h) for h in ids if h))
    if not ids:
        return _resultado()
    accion = "leido" if leido else "no_leido"
    if buzon == "gmail":
        token = _token_gmail(usuario_id)
        if token is None:
            return _resultado(sin_permiso=True)
        agregar, quitar = apps_correo.etiquetas_de_accion(accion)
        hacer = lambda h: gmail.modificar_hilos(token, [h], agregar=agregar, quitar=quitar)  # noqa: E731
    else:
        if not puede(usuario_id, buzon):
            return _resultado(sin_permiso=True)
        hacer = lambda h: apps_correo_outlook.accion(usuario_id, [h], accion)  # noqa: E731
    hechos, fallidos = [], 0
    for hilo in ids:
        try:
            hacer(hilo)
            hechos.append(hilo)
        except Exception as error:  # noqa: BLE001 - la marca de Jarvis ya quedo
            fallidos += 1
            _aviso(f"no se pudo pasar a {buzon}", error)
    return _resultado(len(hechos), fallidos, ids=hechos)


def mensajes(usuario_id: str, buzon: str, ids: list[str], leido: bool) -> dict:
    """Pasa leido / no leido de muchos correos (ids de correo, no de hilo) de una vez.
    `quedan`: los que pasaron de MAX_SINCRONIZAR y no se mandaron. `ids`: los que si."""
    ids = list(dict.fromkeys(str(m) for m in ids if m))
    quedan = max(0, len(ids) - MAX_SINCRONIZAR)
    ids = ids[:MAX_SINCRONIZAR]
    if not ids:
        return _resultado()
    if buzon == "gmail":
        token = _token_gmail(usuario_id)
        if token is None:
            return _resultado(sin_permiso=True, quedan=quedan)
        try:
            gmail.modificar_mensajes(token, ids, agregar=[] if leido else ["UNREAD"], quitar=["UNREAD"] if leido else [])
        except Exception as error:  # noqa: BLE001
            _aviso("Gmail no acepto el cambio en lote", error)
            return _resultado(fallidos=len(ids), quedan=quedan)
        return _resultado(len(ids), quedan=quedan, ids=ids)
    if not puede(usuario_id, buzon):
        return _resultado(sin_permiso=True, quedan=quedan)
    try:
        fallidos = set(microsoft.leidos_en_lote(outlook.token(usuario_id), ids, leido))
    except Exception as error:  # noqa: BLE001
        _aviso("Outlook no acepto el cambio en lote", error)
        return _resultado(fallidos=len(ids), quedan=quedan)
    hechos = [m for m in ids if m not in fallidos]
    return _resultado(len(hechos), len(fallidos), quedan=quedan, ids=hechos)
