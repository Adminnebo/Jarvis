"""El visor de fotos y PDF de la app (web/visor.js), manejado hablando o escribiendo.

La herramienta no hace nada en el servidor: manda una `orden` que va solo a la pantalla que la pidio
(por el flujo del chat o en la respuesta de /api/herramienta) y web/visor-ordenes.js la cumple. Solo
se ofrece a quien dice que tiene el visor (`visor` en /api/chat, `visor=1` en /api/voz/sdp): el widget
de los paneles, el Jarvis rapido y el reloj no lo mandan, y no la ven.

En la voz, lo que paso de verdad lo contesta la pagina. En el chat escrito no hay vuelta, asi que la
pagina dice de entrada como esta: `nada`, `hay` (una foto o PDF en el chat) o `abierto`.
"""

import contextlib
import contextvars

from .herramientas import ConAdjuntos, herramienta

NOMBRE = "ver_en_grande"
NADA, HAY, ABIERTO = "nada", "hay", "abierto"
ESTADOS = (NADA, HAY, ABIERTO)
SE_VEN = ("imagen", "ficha", "cotizacion")   # los adjuntos que el visor sabe abrir

INSTRUCCION = """Fotos y PDF en pantalla: los abres, acercas, alejas y cierras tu con `ver_en_grande`. Nunca digas
que no puedes ni mandes a usar el zoom o el visor del telefono. Si piden ponerla aqui, verla otra
vez o no la ven, usa accion "mostrar"; no contestes que ya esta. Es solo para lo que ya esta en el chat:
la foto o ficha de un producto que no se ha mandado se manda primero, como siempre."""

HECHO = {
    "abrir": "Abierta en grande. Dilo en una frase corta.",
    "acercar": "Acercada. Dilo en una frase corta.",
    "alejar": "Alejada. Dilo en una frase corta.",
    "cerrar": "Cerrada. Dilo en una frase corta.",
    "mostrar": "Puesta otra vez al final del chat. Dilo en una frase corta.",
}

_estado: contextvars.ContextVar = contextvars.ContextVar("visor_estado", default="")


@contextlib.contextmanager
def con_estado(estado: str):
    marca = _estado.set(estado)
    try:
        yield
    finally:
        _estado.reset(marca)


def despues_de(estado: str, adjuntos: list[dict]) -> str:
    """Como queda la pantalla tras lo que mando una herramienta: una foto recien enviada ya se puede abrir."""
    if not estado:   # esa pantalla no tiene visor
        return ""
    for adjunto in adjuntos:
        orden = adjunto.get("orden")
        if not orden and adjunto.get("tipo") in SE_VEN and estado == NADA:
            estado = HAY
        elif adjunto.get("tipo") == "visor" and orden:
            if orden["accion"] in ("abrir", "acercar"):
                estado = ABIERTO
            elif orden["accion"] == "cerrar":
                estado = HAY
    return estado


@herramienta(
    "Maneja en la pantalla la foto o el PDF (ficha, cotizacion) que esta abierto, o el ultimo del chat: verlo "
    "en grande o a pantalla completa, darle zoom, alejarlo, cerrarlo o volver a ponerlo en el chat. Usala para "
    "«muestramela en grande», «ampliala», «dale zoom», «acercala mas», «alejala», «cierrala», «pon la foto aqui».",
    accion="'abrir' (en grande, pantalla completa), 'acercar' (zoom), 'alejar', 'cerrar' o 'mostrar' (ponerla de "
           "nuevo en el chat)",
)
def ver_en_grande(accion: str):
    accion = (accion or "").strip().lower()
    if accion not in HECHO:
        return "Error: 'accion' es abrir, acercar, alejar, cerrar o mostrar."
    estado = _estado.get()
    if estado == NADA:
        return "En el chat no hay ninguna foto ni PDF. Dilo asi, corto."
    if estado == HAY and accion in ("alejar", "cerrar"):
        return "No hay ninguna foto ni PDF abierto ahora mismo. Dilo asi, corto."
    return ConAdjuntos(HECHO[accion], [{"tipo": "visor", "orden": {"accion": accion}}])
