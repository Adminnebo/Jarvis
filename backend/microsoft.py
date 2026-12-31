"""Microsoft (Outlook.com / Microsoft 365) con la app propia de Jarvis: OAuth y Microsoft Graph.

Igual que gmail.py con Google: la persona entra con su cuenta de Microsoft, da
los permisos y Jarvis guarda el refresh token (cifrado, en integraciones, app
'outlook'). Por ahora solo el correo; calendario, OneDrive, To Do y contactos se
agregan despues sumando permisos a PERMISOS y a PARTES.

Microsoft cambia el refresh token en cada renovacion: quien llama a renovar()
guarda el nuevo (outlook.py). Este modulo no toca la base: solo habla con Microsoft.

La app se registra en entra.microsoft.com > Registros de aplicaciones: cuentas de
cualquier organizacion y personales, redireccion Web a RETORNO, permisos
delegados de Graph de PERMISOS. Su id y su secreto van en MICROSOFT_JARVIS_CLIENT_ID
y MICROSOFT_JARVIS_CLIENT_SECRET; sin ellos, la tarjeta de Outlook sigue por Zernio.
"""

import os
from urllib.parse import quote, urlencode

import httpx

URL_AUTORIZAR = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
URL_TOKEN = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
URL_GRAPH = "https://graph.microsoft.com/v1.0"
LEER = "mail.read"
ENVIAR = "mail.send"
ORDENAR = "mail.readwrite"   # archivar, eliminar, marcar, mover y borradores (pestaña Correo)
PERMISOS = ("openid", "email", "offline_access", "User.Read", "Mail.Read", "Mail.ReadWrite", "Mail.Send")
# Lo que se muestra en la tarjeta: (clave, nombre, permisos que hacen falta).
PARTES = (("correo", "Correo: leer, enviar y ordenar", (LEER, ENVIAR, ORDENAR)),)
RETORNO = "https://asistente.neboaiconsulting.com/integraciones/microsoft/callback"
CAMPOS = "id,conversationId,subject,from,toRecipients,ccRecipients,replyTo,receivedDateTime,bodyPreview,isDraft"
# El cuerpo en texto (no HTML); uniqueBody es solo lo nuevo de cada correo, sin la cita.
TEXTO = {"Prefer": 'outlook.body-content-type="text"'}

_cliente = httpx.Client(timeout=30)


class ErrorMicrosoft(Exception):
    """Algo que se le puede decir a la persona. `revocado`: hay que reconectar."""

    def __init__(self, mensaje: str, revocado: bool = False, status: int = 0):
        super().__init__(mensaje)
        self.revocado = revocado
        self.status = status


def _http() -> httpx.Client:
    return _cliente   # las pruebas lo reemplazan por uno con MockTransport


def _id() -> str:
    return os.getenv("MICROSOFT_JARVIS_CLIENT_ID", "").strip()


def _secreto() -> str:
    return os.getenv("MICROSOFT_JARVIS_CLIENT_SECRET", "").strip()


def configurado() -> bool:
    return bool(_id() and _secreto())


def retorno() -> str:
    return os.getenv("MICROSOFT_JARVIS_RETORNO", RETORNO).strip()


# --------------------------------------------------------------------------
# OAuth
# --------------------------------------------------------------------------

def url_de_autorizacion(estado: str) -> str:
    return URL_AUTORIZAR + "?" + urlencode({
        "client_id": _id(), "redirect_uri": retorno(), "response_type": "code",
        "response_mode": "query", "scope": " ".join(PERMISOS), "state": estado,
        "prompt": "select_account",
    })


def concedidos(scope: str | None) -> set[str]:
    """Los permisos de la respuesta, sin el prefijo de Graph y en minusculas."""
    return {p.rsplit("/", 1)[-1].lower() for p in str(scope or "").split()}


def partes(dados: set[str]) -> list[dict]:
    return [{"clave": clave, "nombre": nombre, "concedido": all(p in dados for p in necesarios)}
            for clave, nombre, necesarios in PARTES]


def _pedir_token(datos: dict, al_fallar: str) -> dict:
    r = _http().post(URL_TOKEN, data={"client_id": _id(), "client_secret": _secreto(),
                                      "scope": " ".join(PERMISOS), **datos})
    if r.status_code == 400 and "invalid_grant" in r.text:
        raise ErrorMicrosoft("Microsoft retiro el acceso a este Outlook.", revocado=True, status=400)
    if r.status_code >= 400:
        raise ErrorMicrosoft(f"{al_fallar} (HTTP {r.status_code}).", status=r.status_code)
    return r.json()


def canjear_codigo(codigo: str) -> dict:
    """El codigo de la vuelta de Microsoft -> {access_token, refresh_token, scope, expires_in}."""
    datos = _pedir_token({"code": codigo, "redirect_uri": retorno(), "grant_type": "authorization_code"},
                         "Microsoft no acepto la conexion. Intenta de nuevo")
    if not {LEER, ENVIAR} <= concedidos(datos.get("scope")):
        raise ErrorMicrosoft("Hacen falta los permisos de leer y enviar correo. Vuelve a conectar "
                             "y acepta todo lo que pide Microsoft.")
    if not datos.get("refresh_token"):
        raise ErrorMicrosoft("Microsoft no dio un permiso permanente. Vuelve a conectar.")
    return datos


def renovar(refresh: str) -> dict:
    """{access_token, refresh_token (nuevo: hay que guardarlo), scope, expires_in}."""
    return _pedir_token({"refresh_token": refresh, "grant_type": "refresh_token"},
                        "Microsoft no renovo el acceso")


# --------------------------------------------------------------------------
# Graph: correo
# --------------------------------------------------------------------------

def _pedir(metodo: str, ruta: str, token: str, texto: bool = True, **kwargs) -> httpx.Response:
    """`ruta` relativa a Graph, o una direccion completa de Graph (los @odata.nextLink)."""
    url = ruta if ruta.startswith(URL_GRAPH + "/") else URL_GRAPH + ruta
    cabeceras = {"authorization": f"Bearer {token}", **(TEXTO if texto else {}), **kwargs.pop("headers", {})}
    r = _http().request(metodo, url, headers=cabeceras, **kwargs)
    _revisar(r)
    return r


def _api(metodo: str, ruta: str, token: str, texto: bool = True, **kwargs) -> dict:
    """La respuesta en JSON. `texto=False`: el cuerpo de los correos en HTML (la bandeja)."""
    r = _pedir(metodo, ruta, token, texto, **kwargs)
    return r.json() if r.content else {}


def crudo(ruta: str, token: str, maximo: int) -> bytes:
    """Los bytes de un adjunto ($value), sin pasar de `maximo`."""
    with _http().stream("GET", URL_GRAPH + ruta, headers={"authorization": f"Bearer {token}"}) as r:
        if r.status_code >= 400:
            r.read()
            _revisar(r)
        datos = bytearray()
        for trozo in r.iter_bytes():
            datos += trozo
            if len(datos) > maximo:
                raise ErrorMicrosoft("El adjunto es demasiado grande para verlo aqui.", status=413)
        return bytes(datos)


def _revisar(r: httpx.Response) -> None:
    if r.status_code == 401:
        raise ErrorMicrosoft("Microsoft no acepto el acceso a Outlook.", revocado=True, status=401)
    if r.status_code == 429:
        raise ErrorMicrosoft("Outlook no responde por ahora (limite de uso). Intentalo en un momento.",
                             status=429)
    if r.status_code >= 400:
        try:
            detalle = (r.json().get("error") or {}).get("message", "")
        except ValueError:
            detalle = r.text[:200]
        raise ErrorMicrosoft(f"Outlook respondio {r.status_code}: {detalle}", status=r.status_code)


LOTE = 20   # el maximo de pedidos que acepta un $batch de Graph


def leidos_en_lote(token: str, ids: list[str], leido: bool) -> list[str]:
    """Marca isRead en muchos correos con $batch (de a LOTE, cuatro lotes a la vez).
    Devuelve los ids que no se pudieron cambiar (un lote caido cuenta entero)."""
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import quote

    ids = list(ids)
    trozos = [ids[i:i + LOTE] for i in range(0, len(ids), LOTE)]

    def uno(trozo: list[str]) -> list[str]:
        pedidos = [{"id": str(n), "method": "PATCH", "url": f"/me/messages/{quote(m, safe='')}",
                    "headers": {"Content-Type": "application/json"}, "body": {"isRead": leido}}
                   for n, m in enumerate(trozo)]
        try:
            datos = _api("POST", "/$batch", token, json={"requests": pedidos})
        except ErrorMicrosoft as error:
            if error.revocado:
                raise
            return list(trozo)
        estados = {str(r.get("id")): int(r.get("status") or 0) for r in datos.get("responses") or []}
        return [m for n, m in enumerate(trozo) if not 200 <= estados.get(str(n), 0) < 300]

    with ThreadPoolExecutor(max_workers=4) as grupo:
        return [m for fallidos in grupo.map(uno, trozos) for m in fallidos]


def yo(token: str) -> str:
    """La direccion de la cuenta (mail; en algunas cuentas solo viene el userPrincipalName)."""
    datos = _api("GET", "/me", token, params={"$select": "mail,userPrincipalName"})
    return (datos.get("mail") or datos.get("userPrincipalName") or "").strip()


def buscar(token: str, consulta: str, cuantos: int) -> list[dict]:
    """Los correos que coinciden (los mas recientes primero). Sin consulta, la bandeja."""
    limpia = (consulta or "").replace('"', " ").strip()
    if limpia:
        params = {"$search": f'"{limpia}"', "$top": cuantos, "$select": CAMPOS}
        return _api("GET", "/me/messages", token, params=params).get("value") or []
    params = {"$orderby": "receivedDateTime desc", "$top": cuantos, "$select": CAMPOS}
    return _api("GET", "/me/mailFolders/inbox/messages", token, params=params).get("value") or []


def conversacion(token: str, conversacion_id: str) -> list[dict]:
    """Los correos de un hilo, del mas viejo al mas nuevo, con su texto."""
    filtro = "conversationId eq '{}'".format(conversacion_id.replace("'", "''"))
    params = {"$filter": filtro, "$top": 50, "$select": CAMPOS + ",uniqueBody,body"}
    mensajes = _api("GET", "/me/messages", token, params=params).get("value") or []
    return sorted(mensajes, key=lambda m: m.get("receivedDateTime") or "")


def nuevos(token: str, desde: str, cuantos: int) -> list[dict]:
    """Lo que entro a la bandeja desde `desde` (ISO, UTC), del mas viejo al mas nuevo."""
    params = {"$filter": f"receivedDateTime ge {desde}", "$orderby": "receivedDateTime asc",
              "$top": cuantos, "$select": CAMPOS + ",uniqueBody,isRead"}
    return _api("GET", "/me/mailFolders/inbox/messages", token, params=params).get("value") or []


def _destinos(para: list[str]) -> list[dict]:
    return [{"emailAddress": {"address": d}} for d in para]


def enviar(token: str, para: list[str], asunto: str, texto: str) -> None:
    _api("POST", "/me/sendMail", token, json={"saveToSentItems": True, "message": {
        "subject": asunto, "body": {"contentType": "Text", "content": texto},
        "toRecipients": _destinos(para)}})


def responder(token: str, mensaje_id: str, para: list[str], texto: str) -> None:
    """Responde dentro del hilo (Outlook pone el "RE:" y la cita del original)."""
    _api("POST", f"/me/messages/{quote(mensaje_id, safe='')}/reply", token,
         json={"comment": texto, "message": {"toRecipients": _destinos(para)}})
