"""Ir de una ventana del panel a otra (y al «Ecosistema de Nebo», el inicio de todas) sin perder la voz ni el hilo.

- `ir_a_ventana` la hace el widget (web/jarvis-widget.js): usa los enlaces que la persona ya tiene en la pagina, asi
  nunca abre una ventana que su cuenta no ve. Si no hay enlace directo pasa por el Ecosistema, que vive en el ERP: el
  destino queda apuntado aqui (el rumbo) y el ERP toca el cuadro al llegar. El ERP tiene su propia forma (manejar_erp,
  accion herramienta) y la presentacion no se deja.
- Al cambiar de ventana el navegador recarga y la voz en vivo se corta. Quien se va la deja apuntada aqui con lo ultimo
  que se hablo (voz.js) y la ventana que abre la retoma sola. La nota es de esa persona, sirve una vez y vence enseguida.
- La sesion nueva sabe de que ventana viene, que se hacia alla y, si pidieron algo mas («ve a KPIs y filtra marzo»), lo
  recibe al llegar (`luego`). Todo en memoria: un reinicio lo olvida.
"""

import re
import time

HERRAMIENTAS = ("ir_a_ventana",)
SIN_ESTO = ("", "erp", "presentacion", "presentacion_cliente")
VIDA = 25          # segundos entre salir de una ventana y que la siguiente este lista
VIENE = 600        # cuanto se recuerda de que ventana se vino
MAX_TURNOS, MAX_TEXTO, MAX_LUEGO = 8, 600, 300
_siguen: dict[str, dict] = {}    # usuario -> {cuando, de, turnos}: venia hablando
_rumbo: dict[str, dict] = {}     # usuario -> {cuando, de, destino, luego}: a donde pidio ir y que falta hacer alla
_viene: dict[str, dict] = {}     # usuario -> {cuando, de, a}: la ultima mudanza

QUE_HACE = {
    "conversaciones": "leer y contestar los chats de WhatsApp y redes",
    "cotizaciones": "cotizaciones del bot, embudo y seguimiento",
    "cobranzas": "cartera, llamadas y promesas de pago",
    "marketing": "crear imagenes y videos, y publicar",
    "reactivacion": "clientes que dejaron de comprar",
    "kpis": "graficos de ventas y metas, con filtros",
    "erp": "facturas, cotizaciones, punto de venta, clientes y productos",
    "sitio": "la pagina web: ver productos y armar la cotizacion",
    "sitio_jh": "la pagina web: ver productos y armar la cotizacion",
}
_SENAS = {"kpis": r"\bkpis?\b|power ?bi", "conversaciones": r"conversacion|\bchats?\b", "cobranzas": r"cobranza",
          "cotizaciones": r"cotizacion", "marketing": r"marketing", "reactivacion": r"reactiva"}


def puede_usar(usuario_id: str) -> bool:
    from . import paneles_jh

    return (paneles_jh.activo(usuario_id) or {}).get("panel", "") not in SIN_ESTO


def _corto(texto, tope: int) -> str:
    return " ".join(str(texto or "").split())[:tope]


def _nombre(panel: str) -> str:
    from . import paneles_jh

    return (paneles_jh.PANELES.get(panel) or {}).get("nombre", "").split(" (")[0]


def _es_inicio(destino: str) -> bool:
    """El Ecosistema o el ERP mismo: al llegar al ERP ya se llego."""
    return bool(re.search(r"ecosistema|\binicio\b|\bhome\b|^(el |al )?(nebo )?erp$", destino.lower()))


def _panel_de(destino: str) -> str:
    texto = destino.lower().replace("ó", "o")
    return next((p for p, sena in _SENAS.items() if re.search(sena, texto)), "")


# --- A donde va ---------------------------------------------------------------

def poner_rumbo(usuario_id: str, destino: str, luego: str = "", de: str = "") -> None:
    _rumbo[usuario_id] = {"cuando": time.time(), "de": de, "destino": destino, "luego": _corto(luego, MAX_LUEGO)}


def olvidar_rumbo(usuario_id: str) -> None:
    """Sigue trabajando en la misma ventana: lo que faltaba hacer ya lo esta haciendo aqui."""
    _rumbo.pop(usuario_id, None)


def ir(usuario_id: str, destino: str, luego: str = ""):
    from . import paneles_jh
    from .herramientas import ConAdjuntos   # importa este modulo: aqui adentro para no hacer un ciclo

    destino = _corto(destino, 80)
    if not destino:
        return "Falta a que ventana ir."
    if not puede_usar(usuario_id):
        return "Aqui no hay ventanas que cambiar."
    poner_rumbo(usuario_id, destino, luego, (paneles_jh.activo(usuario_id) or {}).get("panel", ""))
    return ConAdjuntos(f"Abriendo «{destino}». Di solo «Vamos a {destino}» y nada mas: la voz sigue sola en esa ventana, y "
                       "lo que falte se hace alla.",
                       [{"tipo": "ventana", "destino": destino}])


# --- La voz y lo hablado pasan de una a otra ------------------------------------

def dejar_voz(usuario_id: str, de: str = "", turnos: list[dict] | None = None) -> None:
    """La ventana que se va. Avisa dos veces (al empezar a irse y al salir): lo ya anotado no se repite."""
    from . import continuidad

    antes = _siguen.get(usuario_id) or {}
    if time.time() - antes.get("cuando", 0) > VIDA:
        antes = {}
    turnos = [{"quien": str(t.get("quien", "")), "texto": _corto(t.get("texto"), MAX_TEXTO)} for t in (turnos or [])[-MAX_TURNOS:]]
    for turno in turnos:
        if turno not in antes.get("turnos", []):
            continuidad.anotar_turno(usuario_id, turno["quien"], turno["texto"], "ventana")
    if time.time() - _rumbo.get(usuario_id, {}).get("cuando", 0) < VIDA:
        _rumbo[usuario_id]["cuando"] = time.time()     # se espero a que terminara de hablar: cuenta desde que se va
    _siguen[usuario_id] = {"cuando": time.time(), "de": de if de in QUE_HACE else antes.get("de", ""),
                           "turnos": turnos or antes.get("turnos", [])}


def tomar_voz(usuario_id: str, a: str = "", lleva: bool = False) -> dict:
    """La ventana que abre. `sigue`: venia hablando. `luego`: lo que falta hacer aqui. `destino`: esta es solo de paso (el
    Ecosistema) y hay que tocar ese cuadro; la voz espera a la ventana final. Cada cosa se entrega una sola vez.
    `lleva`: la pagina sabe tocar el cuadro."""
    ahora = time.time()
    voz = _siguen.pop(usuario_id, None) or {}
    rumbo = _rumbo.pop(usuario_id, None) or {}
    if ahora - voz.get("cuando", 0) >= VIDA:
        voz = {}
    if ahora - rumbo.get("cuando", 0) >= VIDA:
        rumbo = {}
    destino = rumbo.get("destino", "")
    if a == "erp" and destino and not _es_inicio(destino):
        # Queda para la ventana final; si el cuadro no esta, el ERP vuelve a preguntar y sigue el aqui.
        _rumbo[usuario_id] = {**rumbo, "destino": "", "cuando": ahora}
        if lleva:
            if voz:
                _siguen[usuario_id] = {**voz, "cuando": ahora}
            return {"sigue": False, "destino": destino}
        _rumbo.pop(usuario_id)
    luego = rumbo.get("luego", "")
    if luego and destino and _panel_de(destino) not in ("", a):
        luego = ""          # termino en otra ventana: eso ya no toca
    de = voz.get("de") or rumbo.get("de", "")
    if voz or rumbo:
        _viene[usuario_id] = {"cuando": ahora, "de": de if de != a else "", "a": a}
    dato: dict = {"sigue": bool(voz)}
    if luego:
        dato["luego"] = f"Ya estamos en la otra ventana. Sigue con lo que te pedí: {luego}"
    return dato


def de_donde_viene(usuario_id: str, ahora: float | None = None) -> str:
    """Para las instrucciones de la voz que se acaba de retomar."""
    from . import paneles_jh

    viene = _viene.get(usuario_id) or {}
    aqui = (paneles_jh.activo(usuario_id) or {}).get("panel", "")
    if (not viene or viene["a"] != aqui or viene["de"] not in QUE_HACE
            or (ahora or time.time()) - viene["cuando"] > VIENE):
        return ""
    return (f"\n\nAcaba de pasar de la ventana {_nombre(viene['de'])} (alla: {QUE_HACE[viene['de']]}) a esta, "
            f"{_nombre(aqui)}. Es la MISMA conversacion, sin pausa: "
            "sigue de corrido, sin saludar ni presentarte. «Eso», «ese "
            "cliente» o «lo de antes» es lo ultimo que se hablo alla. La pantalla de alla ya no la ves ni la manejas: "
            "si pide algo de esa ventana, vuelve a ella.")


# --- Lo que Jarvis sabe de las ventanas -------------------------------------------

_MAPA = "\n".join(f"- {n}: {QUE_HACE[p]}." for p, n in (
    ("conversaciones", "Conversaciones"), ("cotizaciones", "Cotizaciones"), ("cobranzas", "Cobranzas"),
    ("reactivacion", "Reactivacion"), ("marketing", "Marketing"), ("kpis", "KPIs"), ("erp", "ERP")))
_REGLA = """Si piden manejar algo que aqui no se puede y en otra ventana si («filtra marzo en los KPIs» estando en Cobranzas), no
digas que no se puede: {como}, con lo que falta en `luego`. Si solo quieren un dato y lo puedes consultar desde
aqui, contestalo aqui, sin mover a la persona."""

INSTRUCCION = """

Otras ventanas: «ve al Ecosistema», «al inicio», «abre KPIs», «llevame a Cobranzas», «vamos al ERP»: `ir_a_ventana` YA, sin
preguntar. «Ecosistema» es el inicio de todo. Si no hay enlace directo pasa sola por el Ecosistema, toca el cuadro y
llega. La voz y lo que hablaron siguen en la ventana nueva. «Ve a KPIs y dime las ventas»: lo segundo va en `luego`."""
INSTRUCCION_ERP = """

Otras ventanas del Ecosistema (las que su empresa tenga) se abren con la accion herramienta; la voz y lo que hablaron siguen
alla. «Ve a KPIs y dime las ventas»: {"nombre": "KPIs", "luego": "dime las ventas"}."""


def instruccion(panel: str) -> str:
    if panel == "erp":
        return f"{INSTRUCCION_ERP}\nQue se hace en cada una:\n{_MAPA}\n{_REGLA.format(como='ve alla con herramienta')}"
    if panel in SIN_ESTO:
        return ""
    if panel == "sitio":        # la web de cualquier empresa: no se sabe que ventanas tiene
        return INSTRUCCION
    return f"{INSTRUCCION}\nQue se hace en cada una:\n{_MAPA}\n{_REGLA.format(como='ve alla con `ir_a_ventana`')}"
