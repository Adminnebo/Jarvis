"""Jarvis maneja la pantalla de los paneles de JH (conversaciones, cotizaciones, cobranzas,
marketing, reactivacion), como ya hace en el ERP (erp.py) y en KPIs (kpis_pantalla.py).

Ed (2026-12-22): en cada panel Jarvis es el completo y ademas maneja el panel donde esta.

Como en el ERP y KPIs, la pagina le cuenta a Jarvis lo que se ve (llega como «pantalla» con
cada pregunta y, en la voz, como dato que reemplaza al anterior) y ejecuta las ordenes que le
manda Jarvis (adjunto {"tipo": "pantalla", "orden": {...}}). Aqui la pagina es generica: el
lector y el que ejecuta viven en web/jarvis-widget.js (el widget que ya carga cada panel), asi
que no hace falta tocar los paneles. Todo corre con la sesion de quien mira: el panel sigue
poniendo los permisos (un boton que la persona no tiene no esta en la pantalla).

Los botones que mandan, borran o cambian algo para otros no se pulsan sin el si de la persona:
quedan preparados y los pulsa `confirmar_en_panel` (una sola pregunta, confirmacion.py). La
pagina tambien los frena si le llegan sin ese si.
"""

import json
import time
import unicodedata
from dataclasses import dataclass

from . import confirmacion, paneles_jh, sitio_pantalla

# Los paneles de JH que se manejan con esto (el ERP, KPIs y la presentacion tienen lo suyo).
PANELES = ("conversaciones", "cotizaciones", "cobranzas", "marketing", "reactivacion")

# accion -> argumentos obligatorios
ACCIONES = {
    "abrir": ("destino",),
    "buscar": ("texto",),
    "filtrar": ("campo", "valor"),
    "pulsar": ("boton",),
    "escribir": ("campo", "texto"),
    "abrir_fila": ("fila",),
}

# Palabras de un boton que manda, borra o cambia algo para otros: piden el si. La misma lista
# esta en web/jarvis-widget.js (DEFINITIVOS), que frena el clic si llega sin confirmar.
DEFINITIVOS = ("enviar", "mandar", "guardar", "borrar", "eliminar", "llamar", "cobrar", "anular",
               "archivar", "publicar", "programar", "bloquear", "desbloquear", "apagar", "encender",
               "pagar", "aprobar", "rechazar", "transferir", "confirmar", "subir", "importar",
               "cerrar sesion", "salir")

HERRAMIENTAS = ("manejar_panel", "confirmar_en_panel")
VIGENCIA_PENDIENTE = 10 * 60
MAX_TEXTO = 200

FUERA = ("Esto solo sirve con un panel de JH abierto (conversaciones, cotizaciones, cobranzas, marketing "
         "o reactivacion). Fuera de ahi, usa tus herramientas de siempre.")


@dataclass
class Pendiente:
    boton: str
    panel: str
    creado: float
    orden: dict | None = None      # en la web de una empresa: la orden entera (sitio_pantalla.py)
    que: str = ""


_pendientes: dict[str, Pendiente] = {}


def _normal(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFD", str(texto or ""))
    sin_tildes = "".join(c for c in sin_tildes if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.lower().split())


def es_definitivo(boton: str) -> bool:
    texto = _normal(boton)
    return any(palabra in texto for palabra in DEFINITIVOS)


def panel_actual(usuario: str) -> str:
    """El panel generico de JH desde el que habla, o "" si no esta en uno."""
    actual = paneles_jh.activo(usuario)
    panel = (actual or {}).get("panel", "")
    return panel if panel in PANELES else ""


def puede_usar(usuario_id: str, herramienta: str) -> bool:
    """Solo se ofrecen con un panel de JH abierto: en la app, el reloj o el ERP no hay pantalla que manejar."""
    return bool(panel_actual(usuario_id)) or sitio_pantalla.en_la_pantalla(usuario_id)


def _orden(orden: dict, texto: str):
    from .herramientas import ConAdjuntos   # importa este modulo: aqui adentro para no hacer un ciclo

    return ConAdjuntos(texto, [{"tipo": "pantalla", "orden": orden}])


HECHO = ("Hecho en el panel. Lo que paso de verdad (si lo encontro, si hay varios, si hubo un error) llega con "
         "la pantalla nueva, en «Ultima orden»: miralo antes de decir que quedo.")


def manejar(usuario: str, accion: str, argumentos_json: str | dict = "{}"):
    if sitio_pantalla.en_la_pantalla(usuario):
        return sitio_pantalla.manejar(usuario, accion, argumentos_json)
    panel = panel_actual(usuario)
    if not panel:
        return FUERA
    accion = (accion or "").strip().lower()
    if accion not in ACCIONES:
        return "Esa accion no existe. Las que hay: " + ", ".join(ACCIONES) + "."
    try:
        # El modelo a veces los manda ya como objeto, no como texto JSON.
        argumentos = argumentos_json if isinstance(argumentos_json, dict) else json.loads(argumentos_json or "{}")
    except (json.JSONDecodeError, TypeError):
        return 'Los argumentos deben ser JSON, ej. {"boton": "Nuevo chat"} o {"fila": 3}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    faltan = [c for c in ACCIONES[accion] if str(argumentos.get(c, "")).strip() == ""]
    if faltan:
        return f"Falta {', '.join(faltan)} para {accion}."
    orden = {"accion": accion, **{c: str(argumentos[c]).strip()[:MAX_TEXTO] for c in ACCIONES[accion]}}
    if accion == "abrir" and orden["destino"].startswith(("http:", "https:", "//", "javascript:")):
        return "El destino es una pestana, seccion o enlace que se ve en la pantalla, o una ruta que empieza con «/»."
    if accion == "pulsar" and es_definitivo(orden["boton"]):
        _pendientes[usuario] = Pendiente(orden["boton"], panel, time.time())
        return (f"Listo para pulsar «{orden['boton']}» en el panel (di en una frase que va a pasar: a quien o "
                "que se ve afectado)." + confirmacion.al_preparar("confirmar_en_panel"))
    return _orden(orden, HECHO)


def pendiente_de(usuario: str, ahora: float | None = None) -> Pendiente | None:
    ahora = time.time() if ahora is None else ahora
    p = _pendientes.get(usuario)
    return p if p and ahora - p.creado <= VIGENCIA_PENDIENTE else None


def confirmar(usuario: str):
    p = pendiente_de(usuario)
    _pendientes.pop(usuario, None)       # antes de hacerlo: un «si» repetido no lo pulsa dos veces
    if p is None:
        return "No hay ningun boton del panel preparado (o ya pasaron 10 minutos). Preparalo otra vez."
    if (panel_actual(usuario) or sitio_pantalla.panel_actual(usuario)) != p.panel:
        return "Ya no estas en el panel donde se preparo: vuelve a abrirlo y lo preparo otra vez."
    if p.orden:
        return _orden({**p.orden, "confirmado": True}, sitio_pantalla.HECHO)
    return _orden({"accion": "pulsar", "boton": p.boton, "confirmado": True}, HECHO)


def instruccion(panel: str) -> str:
    """Como manejar la pantalla de este panel: se suma a la instruccion del panel."""
    if panel not in PANELES:
        return ""
    return (
        "\n\nLa pantalla de este panel: lo que se ve llega como «pantalla» (pestanas, botones, campos, filas "
        "numeradas de las listas, ventana abierta, avisos). Contesta con eso cuando alcance; para datos que no "
        "estan a la vista, consultar_panel. La manejas con `manejar_panel`:\n"
        "- abrir {destino}: una pestana, seccion o enlace por su nombre tal como sale en la pantalla.\n"
        "- buscar {texto}: escribe en el buscador de la pantalla.\n"
        "- filtrar {campo, valor}: elige una opcion de un filtro (o pulsa la pestana o chip con ese nombre).\n"
        "- abrir_fila {fila}: abre una fila o chat de la lista por su numero en la pantalla o por su texto.\n"
        "- escribir {campo, texto}: llena un campo por su etiqueta (ej. el mensaje del chat).\n"
        "- pulsar {boton}: un boton por su nombre en la pantalla. Los que mandan, borran o cambian algo para "
        "otros (enviar, guardar, eliminar, llamar, bloquear, apagar...) quedan preparados y se pulsan con "
        "`confirmar_en_panel` despues del si (una sola pregunta).\n"
        "Antes de cada orden no digas nada; despues, solo el resultado. Lo que paso de verdad llega en «Ultima "
        "orden» de la pantalla nueva: creele a eso y, si algo no salio, dilo y pregunta; no repitas la misma "
        "orden esperando otro resultado."
    )
