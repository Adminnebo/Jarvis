"""Las cotizaciones de Jarvis en el tablero de oportunidades del panel de JH.

Cuando Jarvis emite una cotizacion de la serie de JH (1000001 en adelante, ver
cotizaciones_jh.py), le avisa al panel para que aparezca la tarjeta en la etapa
"Cotizacion Jarvis (sin enviar)". Cuando Jarvis se la manda al cliente por
WhatsApp (whatsapp.confirmar), le avisa otra vez y la tarjeta pasa a
"Cotizacion Enviada". Desde ahi se mueve a mano, como cualquier otra. El panel
no le hace seguimiento automatico (ni mensajes ni llamadas) a las de Jarvis.

Es solo un aviso: va en segundo plano, con un tiempo corto, y si el panel no
responde o no lo acepta solo se anota en el log. La cotizacion y el envio
siguen igual pase lo que pase.

Por entorno (si falta cualquiera, no se avisa nada):
- JARVIS_PIPELINE_URL: el webhook del panel,
  https://portaljh.neboaiconsulting.com/cotizaciones/api/hooks/opportunities
- JARVIS_PIPELINE_CLAVE: la clave (PIPELINE_JARVIS_KEY en el panel).
"""

import os
import re
import threading

import httpx

from . import cotizaciones_jh

TIEMPO = 5.0
SIN_ENVIAR, ENVIADA = "sin_enviar", "enviada"


def url() -> str:
    return os.getenv("JARVIS_PIPELINE_URL", "").strip()


def _clave() -> str:
    return os.getenv("JARVIS_PIPELINE_CLAVE", "").strip()


def configurado() -> bool:
    return bool(url() and _clave())


def _cliente() -> httpx.Client:
    """El cliente HTTP. Las pruebas lo cambian por uno con httpx.MockTransport."""
    return httpx.Client(timeout=TIEMPO)


def pdf_publico(nfactura: int) -> str:
    """Donde el panel encuentra el PDF: la copia del bucket publico (como las de Camila)."""
    ref = os.getenv("SUPABASE_PROJECT_REF", "").strip()
    if not ref:
        return ""
    return (f"https://{ref}.supabase.co/storage/v1/object/public/"
            f"{cotizaciones_jh.BUCKET_PANEL}/{cotizaciones_jh.ruta_panel(nfactura)}")


def _numero_de_jarvis(referencia) -> int | None:
    """El numero si es de la serie de Jarvis en JH; None para las JV- y las de Camila."""
    texto = str(referencia or "").strip()
    if not re.fullmatch(r"\d{1,18}", texto):
        return None
    numero = int(texto)
    return numero if cotizaciones_jh.es_de_jarvis(numero) else None


def _motivo(respuesta: httpx.Response) -> str:
    try:
        datos = respuesta.json()
        if isinstance(datos, dict) and datos.get("error"):
            return str(datos["error"])[:200]
    except ValueError:
        pass
    return (respuesta.text or "")[:200]


def _mandar(datos: dict) -> bool:
    """POST al panel. Nunca lanza: si falla, se anota y listo."""
    numero = datos.get("quoteNumber")
    try:
        with _cliente() as http:
            respuesta = http.post(url(), json=datos, headers={"x-api-key": _clave()})
    except Exception as error:  # noqa: BLE001 - el aviso no puede frenar nada
        print(f"  [pipeline_jh] el panel no respondio para la {numero} ({datos.get('etapa')}): "
              f"{type(error).__name__}", flush=True)
        return False
    if respuesta.status_code >= 300:
        print(f"  [pipeline_jh] el panel no acepto la {numero} ({datos.get('etapa')}): "
              f"{respuesta.status_code} {_motivo(respuesta)}", flush=True)
        return False
    return True


def _en_segundo_plano(datos: dict) -> threading.Thread | None:
    hilo = threading.Thread(target=_mandar, args=(datos,), name="pipeline-jh", daemon=True)
    hilo.start()
    return hilo


def _base(numero: int, etapa: str, titulo: str = "", telefono: str = "", total=None) -> dict:
    datos = {"origen": "jarvis", "etapa": etapa, "quoteNumber": numero,
             "externalId": f"jarvis-{numero}"}
    pdf = pdf_publico(numero)
    if pdf:
        datos["quotePdfUrl"] = pdf
    if (titulo or "").strip():
        datos["title"] = titulo.strip()[:200]
    if (telefono or "").strip():
        datos["phone"] = telefono.strip()
    if total is not None:
        try:
            datos["quoteAmount"] = round(float(total), 2)
        except (TypeError, ValueError):
            pass
    return datos


def emitida(nfactura, cliente: dict, total) -> threading.Thread | None:
    """Recien emitida en JH: la tarjeta entra en "sin enviar". Devuelve el hilo
    (o None si no hay nada que avisar)."""
    try:
        numero = _numero_de_jarvis(nfactura)
        if numero is None or not configurado():
            return None
        cliente = cliente or {}
        # Las de contado no traen telefono: van sin contacto.
        datos = _base(numero, SIN_ENVIAR, str(cliente.get("nombre") or ""),
                      str(cliente.get("telefono") or ""), total)
        return _en_segundo_plano(datos)
    except Exception as error:  # noqa: BLE001
        print(f"  [pipeline_jh] no se aviso la emision de {nfactura}: {type(error).__name__}", flush=True)
        return None


def enviada(referencia, telefono: str, titulo: str = "", total=None) -> threading.Thread | None:
    """Jarvis se la mando al cliente por WhatsApp: la tarjeta pasa a "Cotizacion
    Enviada" (si seguia sin enviar; si no existia, se crea ahi)."""
    try:
        numero = _numero_de_jarvis(referencia)
        if numero is None or not configurado():
            return None
        datos = _base(numero, ENVIADA, titulo, telefono, total)
        datos["channel"] = "whatsapp"
        return _en_segundo_plano(datos)
    except Exception as error:  # noqa: BLE001
        print(f"  [pipeline_jh] no se aviso el envio de {referencia}: {type(error).__name__}", flush=True)
        return None
