"""Mandar por el numero de Camila, a traves del panel de JH.

Decision de Ed (2026-12-18): las cotizaciones, fichas y fotos salen del WhatsApp
de quien las manda si lo tiene vinculado en Jarvis (whatsapp.py); si no, salen por
el numero de Camila. Ese numero es la API oficial de Meta y lo maneja el panel de JH,
asi que Jarvis le pide al panel que lo mande (POST /api/envio-jarvis) y el envio
queda en el chat del cliente en el panel, firmado "<vendedor> · Jarvis".

Meta solo deja mandar un archivo suelto si el cliente le escribio a Camila en las
ultimas 24 horas. Fuera de esa ventana el panel manda las cotizaciones y fichas con su
plantilla aprobada (cotizacion_adjunta, ficha_tecnica_adjunta; Jarvis le pasa los datos
en "plantilla" de cada archivo) y se las cobra a JH. Las fotos no tienen plantilla: si
nada pudo salir, 409 ventana_cerrada, y Jarvis lo dice.

Por entorno (si falta cualquiera, quien no tiene su WhatsApp vinculado no puede mandar):
- JARVIS_ENVIO_PANEL_URL: https://portaljh.neboaiconsulting.com/api/envio-jarvis
- JARVIS_ENVIO_PANEL_CLAVE: la clave (JARVIS_ENVIO_KEY en el panel).
- JARVIS_ENVIO_CAMILA_NUMERO: el numero que se le dice a la persona (opcional).
"""

import os

import httpx

# El panel baja cada archivo, lo manda a Meta y espera unos segundos el estado.
TIEMPO = 90.0
NUMERO_CAMILA = "+1 809-242-3585"


class VentanaCerrada(Exception):
    """El cliente no le escribio a Camila en las ultimas 24 horas: no salio nada."""


class ErrorPanel(Exception):
    """El panel no pudo mandar (caido, clave, configuracion)."""


def url() -> str:
    return os.getenv("JARVIS_ENVIO_PANEL_URL", "").strip()


def _clave() -> str:
    return os.getenv("JARVIS_ENVIO_PANEL_CLAVE", "").strip()


def configurado() -> bool:
    return bool(url() and _clave())


def numero() -> str:
    return os.getenv("JARVIS_ENVIO_CAMILA_NUMERO", "").strip() or NUMERO_CAMILA


def _cliente() -> httpx.Client:
    """El cliente HTTP. Las pruebas lo cambian por uno con httpx.MockTransport."""
    return httpx.Client(timeout=TIEMPO)


def archivo_de(cuerpo: dict) -> dict:
    """El cuerpo de Evolution (whatsapp._cuerpo) en la forma que pide el panel."""
    return {
        "tipo": "image" if cuerpo.get("mediatype") == "image" else "document",
        "link": cuerpo.get("media") or "",
        "filename": cuerpo.get("fileName") or "",
        "caption": cuerpo.get("caption") or "",
    }


def enviar(destino: str, archivos: list[dict], vendedor: str) -> list[dict]:
    """Manda los archivos por el numero de Camila. Devuelve [{ok, wamid, error, via}] en el
    mismo orden. VentanaCerrada si el cliente no escribio en 24 h; ErrorPanel si falla."""
    if not configurado():
        raise ErrorPanel("el envio por el numero de Camila no esta configurado")
    try:
        with _cliente() as http:
            respuesta = http.post(url(), headers={"x-api-key": _clave()},
                                  json={"to": destino, "vendedor": vendedor, "archivos": archivos})
    except httpx.TimeoutException:
        raise ErrorPanel("el panel de JH no respondio a tiempo") from None
    except httpx.RequestError:
        raise ErrorPanel("no se pudo contactar el panel de JH") from None
    try:
        datos = respuesta.json()
    except ValueError:
        datos = {}
    if respuesta.status_code == 409 and datos.get("error") == "ventana_cerrada":
        raise VentanaCerrada(str(datos.get("mensaje") or "el cliente no le ha escrito a Camila en las ultimas 24 horas"))
    if respuesta.status_code >= 400:
        print(f"  AVISO: el panel rechazo el envio por Camila ({respuesta.status_code}): "
              f"{str(datos.get('error') or '')[:200]}")
        raise ErrorPanel("el panel de JH no pudo mandarlo")
    resultados = datos.get("resultados") if isinstance(datos, dict) else None
    if not isinstance(resultados, list) or len(resultados) != len(archivos):
        raise ErrorPanel("el panel de JH respondio algo inesperado")
    return [{"ok": bool(r.get("ok")), "wamid": r.get("wamid"), "error": r.get("error"), "via": r.get("via")}
            for r in resultados]
