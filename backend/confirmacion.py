"""Una sola confirmacion para lo que sale o cambia algo (enviar, crear, mover, emitir).

Por que existe: Jarvis se enganchaba preguntando dos veces. Un caso real del chat:
«agregame una tarea para manana...» -> «¿La creo?» -> «si» -> otra vez el resumen y
«¿La creo?» -> «si, creala» -> recien ahi la creaba. Habia dos causas:

1. Cada herramienta de preparar terminaba con «preguntale y llama a confirmar SOLO si
   dice que si», que empujaba a preguntar aunque la persona ya hubiera dado el si.
2. En el chat de texto lo que vuelve al modelo en cada turno es solo el texto de la
   conversacion: las llamadas a herramientas del turno anterior no viajan. Con el
   «si», el modelo no sabia que ya habia preparado la tarea, la preparaba otra vez y
   volvia a preguntar.

Aqui viven las dos piezas del arreglo: la frase comun con que terminan las
herramientas de preparar (`al_preparar`) y la lista de lo que quedo preparado
esperando el si (`para_prompt`), que se suma a las instrucciones de cada turno de texto.

Lo preparado sigue igual que antes: vale 10 minutos y confirmar lo saca antes de
hacerlo, asi que un «si» repetido no manda ni crea dos veces.
"""

import time

# Lo que cuenta como «si» al confirmar. Va en el prompt y en las herramientas.
SI = "«si», «dale», «mandalo», «envialo», «creala», «hazlo», «ok»"


def al_preparar(confirmar: str, preguntar_siempre: str = "") -> str:
    """Como termina el resultado de una herramienta de preparar.

    `confirmar` es la herramienta que lo hace. Con `preguntar_siempre` (el motivo)
    se pregunta una vez aunque ya lo hayan pedido: borrar, un destinatario que
    Jarvis busco por nombre, clientes reales en lote.
    """
    cierre = (f" Con su si ({SI}) llama a {confirmar} en ese mismo turno, sin volver a preparar, "
              "sin repetir el resumen y sin preguntar otra vez.")
    if preguntar_siempre:
        return (f" Aunque ya lo haya pedido, pregunta UNA sola vez antes de hacerlo ({preguntar_siempre}): "
                "di en una frase lo que va a pasar." + cierre)
    return (f" Si la persona ya dio el si para esto (lo pidio de forma explicita y el destino ya quedo "
            f"confirmado, o ya dijo que si), llama a {confirmar} ahora mismo, sin preguntar. Si no, di en "
            "una frase a quien va o que se hace y lo esencial, y pregunta UNA sola vez." + cierre)


# --------------------------------------------------------------------------
# Lo que quedo preparado esperando el si
# --------------------------------------------------------------------------

def _vigente(objeto, vigencia: float, ahora: float) -> bool:
    return objeto is not None and ahora - getattr(objeto, "creado", 0) <= vigencia


def _whatsapp(usuario_id: str, ahora: float):
    from . import whatsapp

    p = whatsapp.pendiente_de(usuario_id)
    if p is None:
        return None
    a_quien = f"{p.nombre} ({whatsapp.legible(p.numero)})" if p.nombre else whatsapp.legible(p.numero)
    return f"un envio por WhatsApp a {a_quien} con {len(p.archivos)} archivo(s)", "confirmar_envio_whatsapp"


def _correo(usuario_id: str, ahora: float):
    from . import correo

    with correo._candado:
        b = correo._borradores.get(usuario_id)
    if not _vigente(b, correo.VIGENCIA, ahora):
        return None
    return f"un correo para {b.para}, asunto «{b.asunto}»", "confirmar_correo"


def _reunion(usuario_id: str, ahora: float):
    from . import calendario

    with calendario._candado:
        r = calendario._borradores.get(usuario_id)
    if not _vigente(r, calendario.VIGENCIA, ahora):
        return None
    return f"la reunion «{r.titulo}» del {r.inicio:%d/%m a las %H:%M}", "confirmar_reunion"


def _evento(usuario_id: str, ahora: float):
    from . import acciones_calendario as ac

    with ac._candado:
        p = ac._pendientes.get(usuario_id)
    if not _vigente(p, ac.VIGENCIA, ahora):
        return None
    que = "mover" if p.tipo == "mover" else "cancelar"
    return f"{que} el evento «{p.titulo}»", "confirmar_cambio_evento"


def _tarea(usuario_id: str, ahora: float):
    from . import google_tareas as gt

    with gt._candado:
        p = gt._pendientes.get(usuario_id)
    if not _vigente(p, gt.VIGENCIA, ahora):
        return None
    que = "crear la tarea" if p.tipo == "crear" else "marcar como hecha la tarea"
    return f"{que} «{p.datos.get('titulo', '')}»", "confirmar_tarea"


def _panel(usuario_id: str, ahora: float):
    from . import acciones_panel as ap

    with ap._candado:
        p = ap._pendientes.get(usuario_id)
    if not _vigente(p, ap.VIGENCIA, ahora):
        return None
    return f"poner en la cola de llamadas de Camila a {p.resumen}", "confirmar_accion_panel"


def _respuesta_chat(usuario_id: str, ahora: float):
    from . import whatsapp_chats as wc

    with wc._candado:
        b = wc._borradores.get(usuario_id)
    if not _vigente(b, wc.VIGENCIA, ahora):
        return None
    return f"una respuesta por WhatsApp a {b.destinatario}", "confirmar_respuesta_chat"


def _mensaje_programado(usuario_id: str, ahora: float):
    from . import mensajes_programados as mp

    b = mp.pendiente_de(usuario_id, ahora)
    if b is None:
        return None
    return (f"un mensaje programado por WhatsApp a {b.destinatario} para {mp.legible(usuario_id, b.enviar)}",
            "confirmar_mensaje_programado")


def _master_plan(usuario_id: str, ahora: float):
    from . import envio_plan

    with envio_plan._candado:
        dato = envio_plan._pendientes.get(usuario_id)
    if not dato or ahora - dato[1] > envio_plan.VIGENCIA_PENDIENTE:
        return None
    return "el envio del master plan en PDF", "confirmar_envio_master_plan"


def _ticket(usuario_id: str, ahora: float):
    from . import tickets

    p = tickets.pendiente_de(usuario_id, ahora)
    if p is None:
        return None
    return f"el ticket de soporte «{p.titulo}»", "confirmar_ticket_soporte"


def _emision_erp(usuario_id: str, ahora: float):
    from . import erp

    p = erp.pendiente_de(usuario_id, ahora)
    if p is None:
        return None
    return f"en el ERP: {p.resumen}", "confirmar_en_erp"


def _boton_panel(usuario_id: str, ahora: float):
    from . import panel_pantalla

    p = panel_pantalla.pendiente_de(usuario_id, ahora)
    if p is None:
        return None
    return p.que or f"pulsar «{p.boton}» en el panel de JH", "confirmar_en_panel"


_REVISAR = (_whatsapp, _correo, _reunion, _evento, _tarea, _panel, _respuesta_chat, _mensaje_programado,
            _master_plan, _ticket, _emision_erp, _boton_panel)


def pendientes(usuario_id: str, ahora: float | None = None) -> list[tuple[str, str]]:
    """(que es, herramienta que lo hace) de cada cosa preparada sin confirmar."""
    ahora = time.time() if ahora is None else ahora
    encontrados = []
    for revisar in _REVISAR:
        try:
            dato = revisar(usuario_id, ahora)
        except Exception:  # noqa: BLE001 - un modulo sin configurar no tumba el turno
            dato = None
        if dato:
            encontrados.append(dato)
    return encontrados


def para_prompt(usuario_id: str, nombre: str = "la persona", ahora: float | None = None) -> str:
    """El bloque para las instrucciones del turno. Vacio si no hay nada preparado."""
    lista = pendientes(usuario_id, ahora) if usuario_id else []
    if not lista:
        return ""
    lineas = "\n".join(f"- {que}: lo hace `{herramienta}`." for que, herramienta in lista)
    return (
        f"\n\nPreparado y esperando el si de {nombre} (ya lo preparaste y se lo dijiste en tu "
        f"mensaje anterior; sigue en pie unos minutos):\n{lineas}\n"
        f"- Si el mensaje de {nombre} es un si a eso ({SI}), llama ya a esa herramienta, en este "
        "mismo turno: no lo prepares de nuevo, no repitas el resumen y no vuelvas a preguntar.\n"
        "- Si cambia algo (otro numero, otra hora, otro texto), preparalo otra vez. Si habla de "
        "otra cosa o su si responde a otra pregunta, no hagas nada con esto."
    )
