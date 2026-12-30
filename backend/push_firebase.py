"""La señal de «hay algo nuevo» al APK de Android por Firebase Cloud Messaging (APK v16+).

Sin esto, con la app cerrada el telefono revisa cada 15 min (avisos_telefono.py) y un aviso
importante podia tardar eso. La señal NO lleva contenido: ni nombres ni texto ni de que es. El
telefono la recibe, pide su lista a Jarvis con su sesion y muestra lo nuevo, igual que en la
revision de siempre. Asi Google nunca ve un aviso, y un token viejo o ajeno no enseña nada.

El token de cada aparato llega con su estado (POST /api/avisos/telefono/estado) y solo si tiene
los avisos encendidos. Un aparato es de quien tiene la sesion: si entra otra persona, pasa a ella.

Apagado sin errores mientras no esten las dos variables (cada asistente con su propio proyecto
de Firebase; las dos en base64 porque son archivos JSON):
  JARVIS_FIREBASE_CUENTA  la clave de la cuenta de servicio (secreta: permite mandar)
  JARVIS_FIREBASE_APP     el google-services.json de la app de Android (no es secreto, pero va aqui
                          y no en el repositorio; el telefono lo recibe del servidor)
"""

import base64
import json
import os
import threading
import time
from datetime import datetime, timezone

import httpx

from . import basedatos

ALCANCE = "https://www.googleapis.com/auth/firebase.messaging"
TTL = 12 * 3600          # si el telefono esta apagado, Google guarda la ultima señal este rato
MAX_TOKEN = 4096
_candado = threading.Lock()
_acceso: tuple[str, float] = ("", 0.0)   # (token de Google, hasta cuando sirve)


def _json_de(variable: str) -> dict | None:
    crudo = os.getenv(variable, "").strip()
    if not crudo:
        return None
    try:
        datos = json.loads(base64.b64decode(crudo, validate=True))
    except ValueError:
        print(f"  AVISO: {variable} no es un JSON en base64. Se ignora.")
        return None
    return datos if isinstance(datos, dict) else None


def _cuenta() -> dict | None:
    c = _json_de("JARVIS_FIREBASE_CUENTA")
    return c if c and all(c.get(k) for k in ("project_id", "client_email", "private_key", "token_uri")) else None


def configurado() -> bool:
    return bool(os.getenv("JARVIS_FIREBASE_CUENTA", "").strip() and os.getenv("JARVIS_FIREBASE_APP", "").strip())


def para_la_app() -> dict | None:
    """Los datos publicos con los que el APK se registra en Firebase. None = sin Firebase."""
    if not configurado():
        return None
    datos = _json_de("JARVIS_FIREBASE_APP") or {}
    try:
        cliente = datos["client"][0]
        return {"proyecto": datos["project_info"]["project_id"], "remitente": datos["project_info"]["project_number"],
                "app": cliente["client_info"]["mobilesdk_app_id"], "clave": cliente["api_key"][0]["current_key"]}
    except (KeyError, IndexError, TypeError):
        print("  AVISO: JARVIS_FIREBASE_APP no parece un google-services.json. Se ignora.")
        return None


# --------------------------------------------------------------------------
# Los aparatos
# --------------------------------------------------------------------------

def guardar_token(usuario_id: str, aparato: str, token) -> None:
    """El token que dijo ese aparato; vacio (avisos apagados) lo borra. APK viejo (None): nada."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN:
        return
    token = token.strip()
    with basedatos.conexion() as con:
        # Un aparato avisa solo a quien tiene la sesion ahora.
        con.execute("DELETE FROM telefono_push WHERE aparato = ? OR token = ?", (aparato, token))
        if token:
            con.execute("INSERT INTO telefono_push (aparato, usuario_id, token, guardado) VALUES (?, ?, ?, ?)",
                        (aparato, usuario_id, token, datetime.now(timezone.utc).isoformat(timespec="seconds")))


def _tokens(usuario_id: str) -> list[str]:
    with basedatos.conexion() as con:
        return [f["token"] for f in con.execute("SELECT token FROM telefono_push WHERE usuario_id = ?", (usuario_id,))]


# --------------------------------------------------------------------------
# Mandar
# --------------------------------------------------------------------------

def _b64(datos: bytes) -> bytes:
    return base64.urlsafe_b64encode(datos).rstrip(b"=")


def _token_de_google(cuenta: dict) -> str:
    """El permiso de Google para mandar (dura 1 h; se reusa)."""
    global _acceso
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    with _candado:
        ahora = time.time()
        if _acceso[0] and ahora < _acceso[1]:
            return _acceso[0]
        cuerpo = {"iss": cuenta["client_email"], "scope": ALCANCE, "aud": cuenta["token_uri"],
                  "iat": int(ahora), "exp": int(ahora) + 3600}
        firmar = _b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + _b64(json.dumps(cuerpo).encode())
        llave = serialization.load_pem_private_key(cuenta["private_key"].encode(), password=None)
        firma = _b64(llave.sign(firmar, padding.PKCS1v15(), hashes.SHA256()))
        r = httpx.post(cuenta["token_uri"], timeout=15, data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": (firmar + b"." + firma).decode()})
        r.raise_for_status()
        datos = r.json()
        _acceso = (datos["access_token"], ahora + max(60, int(datos.get("expires_in", 3600)) - 300))
        return _acceso[0]


def _ya_no_existe(respuesta) -> bool:
    """Google dice que ese token ya no sirve (desinstalo la app o el token cambio)."""
    if respuesta.status_code == 404:
        return True
    if respuesta.status_code not in (400, 403):
        return False
    try:
        detalles = respuesta.json()["error"].get("details") or []
    except (ValueError, KeyError, AttributeError):
        return False
    return any(d.get("errorCode") in ("UNREGISTERED", "SENDER_ID_MISMATCH") for d in detalles if isinstance(d, dict))


def mandar(usuario_id: str, nuevo: bool = True) -> int:
    """La señal a cada telefono de la persona. nuevo: hay algo que mostrar (despierta el telefono);
    False: algo se leyo y hay que quitarlo de la barra (sin prisa). Devuelve a cuantos salio."""
    cuenta = _cuenta() if configurado() else None
    tokens = _tokens(usuario_id) if cuenta else []
    if not tokens:
        return 0
    acceso = _token_de_google(cuenta)
    enviados = 0
    for token in tokens:
        mensaje = {"message": {"token": token, "data": {"que": "avisos"},
                               "android": {"priority": "HIGH" if nuevo else "NORMAL", "ttl": f"{TTL}s",
                                           "collapse_key": "avisos"}}}
        try:
            r = httpx.post(f"https://fcm.googleapis.com/v1/projects/{cuenta['project_id']}/messages:send",
                           headers={"Authorization": f"Bearer {acceso}"}, json=mensaje, timeout=15)
        except httpx.HTTPError as error:
            print(f"  AVISO: fallo la señal al telefono ({type(error).__name__})")
            continue
        if r.status_code == 200:
            enviados += 1
        elif _ya_no_existe(r):
            with basedatos.conexion() as con:
                con.execute("DELETE FROM telefono_push WHERE token = ?", (token,))
        else:
            print(f"  AVISO: fallo la señal al telefono ({r.status_code})")
    return enviados


def _mandar_seguro(usuario_id: str, nuevo: bool) -> None:
    try:
        mandar(usuario_id, nuevo)
    except Exception as error:  # noqa: BLE001 - sin señal, el telefono revisa solo cada 15 min
        print(f"  AVISO: fallo la señal al telefono: {type(error).__name__}")


def senal(usuario_id: str, nuevo: bool = True) -> None:
    """Lo que llaman avisos.py y entrega.py: en otro hilo, quien entrega no espera a Google."""
    if usuario_id and configurado() and _tokens(usuario_id):
        threading.Thread(target=_mandar_seguro, args=(usuario_id, nuevo), name="push-firebase", daemon=True).start()
