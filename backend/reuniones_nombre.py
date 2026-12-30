"""Cambiarle el nombre a una reunion hablando: «renombra la ultima a X», «ponle X a la de las 2».

Busca cual es entre las de la propia persona y la renombra con reuniones.titular, la misma de
PUT /api/reuniones/{id}/titulo: solo las presenciales que grabo ella. Si no queda claro cual es,
no cambia nada y devuelve las posibles para preguntar.
"""

import re
import unicodedata
from datetime import datetime, timedelta

from . import reuniones
from . import reuniones_datos as rd

NO_HUBO = ("propuesta", "rechazada", "cancelada", "sin_bot")
CERCA = timedelta(minutes=30)   # «la de las 2» puede haber empezado 1:50 o 2:10
MAX_OPCIONES = 5
SOBRAN = {"la", "las", "el", "los", "de", "del", "a", "en", "con", "por", "que", "una", "un", "reunion", "hoy", "ayer",
          "ultima", "reciente", "mas", "hora", "am", "pm", "tarde", "manana", "noche", "grabada", "grabacion", "se", "hizo"}


def _plano(texto: str) -> str:
    sin = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in sin if not unicodedata.combining(c))


def _cuando(r: dict) -> datetime:
    momento = datetime.fromisoformat(r["inicio"])
    return momento.astimezone(reuniones.ZONA) if momento.tzinfo else momento.replace(tzinfo=reuniones.ZONA)


def _decir(r: dict) -> str:
    return f"«{r['titulo']}» ({_cuando(r):%Y-%m-%d %H:%M})"


def _hora(texto: str) -> tuple[int, int, bool] | None:
    """(hora, minuto, exacta): sin am/pm ni formato de 24 h, «las 2» vale para las 2 y las 14."""
    m = re.search(r"\b(\d{1,2}):(\d{2})\s*([ap])?", texto) or re.search(r"\blas?\s+(\d{1,2})()\b\s*([ap]\.?\s?m)?", texto) \
        or re.search(r"\b(\d{1,2})()\s*([ap]\.?\s?m)\b", texto)
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        return None
    hora, minuto, media = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "")[:1]
    if media and hora <= 12:
        return hora % 12 + (12 if media == "p" else 0), minuto, True
    return hora, minuto, hora > 12 or hora == 0


def _a_esa_hora(r: dict, hora: tuple[int, int, bool]) -> bool:
    cuando = _cuando(r)
    horas = {hora[0]} if hora[2] else {hora[0] % 12, hora[0] % 12 + 12}
    return any(abs(cuando - (cuando.replace(hour=h, minute=hora[1], second=0) + timedelta(days=d))) <= CERCA
               for h in horas for d in (-1, 0, 1))


def _buscar(todas: list[dict], cual: str, ahora: datetime) -> list[dict]:
    texto = _plano(cual)
    dia = None
    fecha = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", texto)
    if fecha:
        try:
            dia = datetime.fromisoformat(fecha.group(1)).date()
        except ValueError:
            pass
        texto = texto.replace(fecha.group(1), " ")
    elif re.search(r"\bhoy\b", texto):
        dia = ahora.date()
    elif re.search(r"\bayer\b", texto):
        dia = ahora.date() - timedelta(days=1)
    hora = _hora(texto)
    palabras = [p for p in re.findall(r"[a-z0-9]+", texto) if p not in SOBRAN and not (hora and p.isdigit())]

    quedan = [r for r in todas if (dia is None or _cuando(r).date() == dia) and (hora is None or _a_esa_hora(r, hora))]
    if palabras:
        quedan = [r for r in quedan if all(p in _plano(r["titulo"]) for p in palabras)]
    if hora and dia is None and len(quedan) > 1:   # «la de las 2» es la de hoy, si hoy hubo una
        hoy = [r for r in quedan if _cuando(r).date() == ahora.date()]
        quedan = hoy if len(hoy) == 1 else quedan
    if len(quedan) > 1 and re.search(r"\bultima\b|\breciente\b", texto):
        quedan = quedan[:1]   # vienen de la mas nueva a la mas vieja
    return quedan


def _por_que_no(r: dict) -> str:
    if r.get("tipo") != "presencial":
        return f"{_decir(r)} es una videollamada: su nombre viene del calendario y aqui no se cambia."
    return f"{_decir(r)} la grabo otra persona: solo quien la grabo le cambia el nombre."


def renombrar(usuario_id: str, titulo: str, cual: str = "", ahora: datetime | None = None) -> tuple[str, bool]:
    """(lo que hay que decirle a la persona, si se cambio)."""
    ahora = ahora or datetime.now(reuniones.ZONA)
    titulo = " ".join((titulo or "").split())
    if not titulo:
        return "Falta el nombre nuevo. Pregunta solo eso: que nombre le pone.", False

    todas = [r for r in rd.listar_de(usuario_id) if r["estado"] not in NO_HUBO and _cuando(r) <= ahora]
    suyas = [r for r in todas if reuniones.puede_titular(r, usuario_id)]
    if not suyas:
        return ("No tiene reuniones a las que se les pueda cambiar el nombre: solo las que graba con el telefono; "
                "las videollamadas llevan el del calendario."), False

    cual = (cual or "").strip()
    sirven = _buscar(todas, cual, ahora)
    mias = [r for r in sirven if r in suyas]
    if sirven and not mias:
        return f"{_por_que_no(sirven[0])} La ultima que si se puede renombrar es {_decir(suyas[0])}.", False
    if len(mias) == 1:
        motivo = reuniones.titular(usuario_id, mias[0]["id"], titulo)
        if motivo:
            return "No se pudo cambiar el nombre de esa reunion.", False
        return f"Listo: la reunion {_decir(mias[0])} ahora se llama «{titulo[:200]}».", True

    opciones = "; ".join(_decir(r) for r in (mias or suyas)[:MAX_OPCIONES])
    if mias:
        return f"No se cambio nada: hay varias posibles. Pregunta cual de estas: {opciones}.", False
    return f"No encontre esa reunion y no se cambio nada. Las mas recientes que puede renombrar: {opciones}.", False
