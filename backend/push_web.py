"""Notificaciones Web Push: iPhone/iPad (iOS 16.4+, solo la app agregada a inicio) y
cualquier navegador que las soporte (Chrome, Edge, Firefox, Safari de Mac).

El APK de Android no usa esto: alli siguen las notificaciones nativas (avisos_telefono.py).
Aqui llega lo mismo que va al telefono del APK:

- lo que Jarvis entrega con canal telefono (entrega.py: «Al día», recordatorios);
- los avisos importantes de WhatsApp (avisos.crear con app='whatsapp').

Cada navegador que la persona encendio es una fila en push_suscripciones (una por
dispositivo). Si el servicio de push responde 404 o 410, esa suscripcion ya no existe
(desinstalo la app, quito el permiso...) y se borra.

Apagado sin errores mientras no esten las claves VAPID en el entorno:
  JARVIS_VAPID_PUBLICA   clave publica (base64url, 65 bytes sin comprimir)
  JARVIS_VAPID_PRIVADA   clave privada (base64url, 32 bytes)
  JARVIS_VAPID_CONTACTO  opcional: mailto:... o https://... (Apple lo exige; por defecto la web)
Para generarlas: python -m backend.push_web --generar (ver docs/IOS.md).
"""

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import basedatos

CONTACTO_DEFECTO = "https://asistente.neboaiconsulting.com"
TTL = 12 * 3600            # lo que el servicio de push guarda la notificacion si el telefono esta apagado
MAX_POR_PERSONA = 10       # navegadores por persona; al pasarse se borra el mas viejo
MAX_TITULO = 120
MAX_TEXTO = 300

# Solo los servicios de push conocidos: el endpoint lo manda el navegador, y sin esta lista
# cualquiera con sesion podria hacer que el servidor le haga POST a una direccion interna.
SERVICIOS = ("push.apple.com", "fcm.googleapis.com", "android.googleapis.com",
             "push.services.mozilla.com", "notify.windows.com")


class ErrorSuscripcion(ValueError):
    pass


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Configuracion
# --------------------------------------------------------------------------

def clave_publica() -> str:
    return os.getenv("JARVIS_VAPID_PUBLICA", "").strip()


def _clave_privada() -> str:
    return os.getenv("JARVIS_VAPID_PRIVADA", "").strip()


def contacto() -> str:
    return os.getenv("JARVIS_VAPID_CONTACTO", "").strip() or CONTACTO_DEFECTO


def configurado() -> bool:
    return bool(clave_publica() and _clave_privada())


# --------------------------------------------------------------------------
# Suscripciones
# --------------------------------------------------------------------------

def _servicio_conocido(endpoint: str) -> bool:
    try:
        url = urlparse(endpoint)
    except ValueError:
        return False
    host = (url.hostname or "").lower()
    return url.scheme == "https" and any(host == s or host.endswith("." + s) for s in SERVICIOS)


def suscribir(usuario_id: str, datos: dict, agente: str = "") -> dict:
    """Guarda (o actualiza) la suscripcion de un navegador. datos = PushSubscription.toJSON()."""
    if not isinstance(datos, dict):
        raise ErrorSuscripcion("Suscripción inválida.")
    endpoint = str(datos.get("endpoint") or "").strip()
    claves = datos.get("keys") if isinstance(datos.get("keys"), dict) else {}
    p256dh, auth = str(claves.get("p256dh") or "").strip(), str(claves.get("auth") or "").strip()
    if not endpoint or len(endpoint) > 1000 or not _servicio_conocido(endpoint):
        raise ErrorSuscripcion("Ese servicio de notificaciones no está permitido.")
    if not p256dh or not auth or len(p256dh) > 200 or len(auth) > 100:
        raise ErrorSuscripcion("Faltan las claves de la suscripción.")
    ahora = _ahora()
    with basedatos.conexion() as con:
        # El mismo navegador con otra cuenta: la suscripcion pasa a la cuenta nueva.
        con.execute(
            "INSERT INTO push_suscripciones (id, usuario_id, endpoint, p256dh, auth, agente, creado, ultimo_uso) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL) ON CONFLICT (endpoint) DO UPDATE SET usuario_id = excluded.usuario_id, "
            "p256dh = excluded.p256dh, auth = excluded.auth, agente = excluded.agente, fallos = 0",
            (uuid.uuid4().hex[:12], usuario_id, endpoint, p256dh, auth, (agente or "")[:200], ahora))
        sobran = con.execute(
            "SELECT id FROM push_suscripciones WHERE usuario_id = ? ORDER BY creado DESC LIMIT -1 OFFSET ?",
            (usuario_id, MAX_POR_PERSONA)).fetchall()
        for f in sobran:
            con.execute("DELETE FROM push_suscripciones WHERE id = ?", (f["id"],))
    return {"ok": True}


def borrar(usuario_id: str, endpoint: str) -> bool:
    with basedatos.conexion() as con:
        return con.execute("DELETE FROM push_suscripciones WHERE usuario_id = ? AND endpoint = ?",
                           (usuario_id, endpoint)).rowcount > 0


def listar(usuario_id: str) -> list[dict]:
    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute(
            "SELECT * FROM push_suscripciones WHERE usuario_id = ? ORDER BY creado", (usuario_id,))]


def suscrito(usuario_id: str, endpoint: str) -> bool:
    with basedatos.conexion() as con:
        return con.execute("SELECT 1 FROM push_suscripciones WHERE usuario_id = ? AND endpoint = ?",
                           (usuario_id, endpoint)).fetchone() is not None


# --------------------------------------------------------------------------
# Mandar
# --------------------------------------------------------------------------

def _enviar(suscripcion: dict, cuerpo: str, urgente: bool) -> None:
    """Un push. Lanza pywebpush.WebPushException si el servicio lo rechaza. Se cambia en las pruebas."""
    from pywebpush import webpush

    webpush(subscription_info=suscripcion, data=cuerpo, vapid_private_key=_clave_privada(),
            vapid_claims={"sub": contacto()}, ttl=TTL,
            headers={"Urgency": "high" if urgente else "normal"}, timeout=10)


def _estado_http(error: Exception) -> int | None:
    respuesta = getattr(error, "response", None)
    return getattr(respuesta, "status_code", None)


def mandar(usuario_id: str, carga: dict, urgente: bool = False) -> int:
    """Manda la carga a todos los navegadores de la persona. Devuelve a cuantos salio.

    carga: {"id", "titulo", "texto", "url", "tag"}; la lee web/sw.js."""
    if not configurado():
        return 0
    subs = listar(usuario_id)
    if not subs:
        return 0
    carga = {**carga, "titulo": str(carga.get("titulo") or "Jarvis")[:MAX_TITULO],
             "texto": str(carga.get("texto") or "")[:MAX_TEXTO]}
    cuerpo = json.dumps(carga, ensure_ascii=False)
    enviados = 0
    for s in subs:
        info = {"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}}
        try:
            _enviar(info, cuerpo, urgente)
        except Exception as error:  # noqa: BLE001 - un navegador caido no frena a los demas
            estado = _estado_http(error)
            with basedatos.conexion() as con:
                if estado in (404, 410):   # ya no existe: se borra
                    con.execute("DELETE FROM push_suscripciones WHERE id = ?", (s["id"],))
                else:
                    con.execute("UPDATE push_suscripciones SET fallos = fallos + 1 WHERE id = ?", (s["id"],))
            if estado not in (404, 410):
                print(f"  AVISO: fallo un Web Push ({estado or type(error).__name__})")
            continue
        enviados += 1
        with basedatos.conexion() as con:
            con.execute("UPDATE push_suscripciones SET ultimo_uso = ?, fallos = 0 WHERE id = ?", (_ahora(), s["id"]))
    return enviados


def _despachar(usuario_id: str, carga: dict, urgente: bool) -> None:
    """En otro hilo: quien entrega no espera a Apple ni a Google."""
    threading.Thread(target=_mandar_seguro, args=(usuario_id, carga, urgente),
                     name="push-web", daemon=True).start()


def _mandar_seguro(usuario_id: str, carga: dict, urgente: bool) -> None:
    try:
        mandar(usuario_id, carga, urgente)
    except Exception as error:  # noqa: BLE001 - el push nunca tumba una entrega
        print(f"  AVISO: fallo el envio de Web Push: {error}")


def avisar(usuario_id: str, carga: dict, urgente: bool = False) -> None:
    """Lo que llaman entrega.py y avisos.py. No hace nada sin claves o sin suscripciones."""
    if not configurado() or not usuario_id:
        return
    with basedatos.conexion() as con:
        hay = con.execute("SELECT 1 FROM push_suscripciones WHERE usuario_id = ? LIMIT 1",
                          (usuario_id,)).fetchone()
    if hay:
        _despachar(usuario_id, carga, urgente)


# --------------------------------------------------------------------------
# Generar las claves (en el servidor, una sola vez)
# --------------------------------------------------------------------------

def generar_claves() -> tuple[str, str]:
    """(publica, privada) en base64url sin relleno, el formato que piden el navegador y pywebpush."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    privada = ec.generate_private_key(ec.SECP256R1())
    numero = privada.private_numbers().private_value.to_bytes(32, "big")
    publica = privada.public_key().public_bytes(serialization.Encoding.X962,
                                                serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    return b64(publica), b64(numero)


if __name__ == "__main__":
    import sys

    if "--generar" not in sys.argv:
        print("Uso: python -m backend.push_web --generar   (imprime las lineas para el .env del servidor)")
        raise SystemExit(1)
    pub, priv = generar_claves()
    print(f"JARVIS_VAPID_PUBLICA={pub}")
    print(f"JARVIS_VAPID_PRIVADA={priv}")
    print("JARVIS_VAPID_CONTACTO=mailto:CAMBIA-ESTO@tu-dominio")
