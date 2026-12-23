"""Ir de una ventana del panel a otra (y al «Ecosistema de Nebo», el inicio de todas) sin perder la voz.

- `ir_a_ventana` la hace el widget (web/jarvis-widget.js): usa los enlaces que la persona ya tiene en la pagina, asi
  nunca abre una ventana que su cuenta no ve. El ERP tiene su propia forma (manejar_erp) y la presentacion no se deja.
- Al cambiar de ventana el navegador recarga y la voz en vivo se corta. Quien se va la deja apuntada aqui (voz.js) y la
  ventana que abre la retoma sola. La nota es de esa persona, sirve una vez y vence enseguida.
"""

import time

HERRAMIENTAS = ("ir_a_ventana",)
SIN_ESTO = ("", "erp", "presentacion")
VIDA = 25          # segundos entre salir de una ventana y que la siguiente este lista
_siguen: dict[str, float] = {}


def puede_usar(usuario_id: str) -> bool:
    from . import paneles_jh

    return (paneles_jh.activo(usuario_id) or {}).get("panel", "") not in SIN_ESTO


def ir(usuario_id: str, destino: str):
    from .herramientas import ConAdjuntos   # importa este modulo: aqui adentro para no hacer un ciclo

    destino = " ".join(str(destino or "").split())[:80]
    if not destino:
        return "Falta a que ventana ir."
    if not puede_usar(usuario_id):
        return "Aqui no hay ventanas que cambiar."
    return ConAdjuntos(f"Abriendo «{destino}». La voz sigue sola en esa ventana.",
                       [{"tipo": "ventana", "destino": destino}])


INSTRUCCION = """

Otras ventanas: «ve al Ecosistema», «al inicio», «abre KPIs», «llevame a Cobranzas», «vamos al ERP»: `ir_a_ventana` YA, sin
preguntar. «Ecosistema» es el inicio de todo: desde ahi se llega a las demas. La voz sigue sola en la ventana nueva."""


def instruccion(panel: str) -> str:
    return "" if panel in SIN_ESTO else INSTRUCCION


def dejar_voz(usuario_id: str) -> None:
    _siguen[usuario_id] = time.time()


def tomar_voz(usuario_id: str) -> bool:
    """Si esta persona venia hablando en la ventana que acaba de dejar. Se toma una sola vez."""
    return time.time() - _siguen.pop(usuario_id, 0) < VIDA
