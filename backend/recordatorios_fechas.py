"""«Mañana a las 9», «en 20 minutos», «el viernes a las 3 de la tarde» -> fecha y hora.

Lo usan los recordatorios (recordatorios.py): el modelo puede pasar la frase tal cual la
dijo la persona o una fecha AAAA-MM-DD HH:MM, y aqui se interpreta en la zona de la
persona (America/Santo_Domingo si no dijo otra). Sin red ni estado: calculo puro.

Reglas para lo ambiguo:
- Una hora sin «de la tarde»/«pm» (las 3) es la proxima que venga: a las 10 de la manana,
  «a las 9» son las 21:00; «a las 11», las 11:00. Otro dia, de 1 a 6 sin aclarar es de la tarde.
- Un dia sin hora va a la hora de la manana de la persona (por defecto 9:00).
- Una hora que ya paso hoy, sin dia, es manana.
"""

import re
import unicodedata
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
NUMEROS = {
    "un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12, "quince": 15,
    "veinte": 20, "treinta": 30, "cuarenta": 40, "cuarenta y cinco": 45, "noventa": 90,
}
_NUM = r"(\d+(?:[.,]\d+)?|cuarenta y cinco|" + "|".join(sorted((k for k in NUMEROS if k != "cuarenta y cinco"),
                                                              key=len, reverse=True)) + ")"


def _limpio(texto: str) -> str:
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", texto.lower())
                         if unicodedata.category(c) != "Mn")
    sin_tildes = sin_tildes.replace("a.m.", "am").replace("p.m.", "pm").replace("a. m.", "am").replace("p. m.", "pm")
    return re.sub(r"\s+", " ", sin_tildes).strip(" .,;")


def _numero(texto: str) -> float:
    texto = texto.strip()
    if texto in NUMEROS:
        return float(NUMEROS[texto])
    return float(texto.replace(",", "."))


# --------------------------------------------------------------------------
# Relativo: «en 20 minutos», «dentro de una hora y media»
# --------------------------------------------------------------------------

def _relativo(t: str, ahora: datetime) -> datetime | None:
    if re.search(r"\b(?:en|dentro de) (?:un )?cuarto de hora\b", t):
        return ahora + timedelta(minutes=15)
    if re.search(r"\b(?:en|dentro de) media hora\b", t):
        return ahora + timedelta(minutes=30)
    m = re.search(r"\b(?:en|dentro de) " + _NUM + r"( y media)? (minutos?|mins?|horas?|hrs?|h|dias?|semanas?)( y media)?\b", t)
    if not m:
        return None
    cantidad = _numero(m.group(1)) + (0.5 if m.group(2) or m.group(4) else 0)
    unidad = m.group(3)
    if unidad.startswith("min"):
        delta = timedelta(minutes=cantidad)
    elif unidad.startswith(("hora", "hr")) or unidad == "h":
        delta = timedelta(hours=cantidad)
    elif unidad.startswith("dia"):
        delta = timedelta(days=cantidad)
    else:
        delta = timedelta(weeks=cantidad)
    if delta <= timedelta(0):
        return None
    return (ahora + delta).replace(second=0, microsecond=0)


# --------------------------------------------------------------------------
# Absoluto: dia + hora
# --------------------------------------------------------------------------

def _franja(t: str) -> tuple[str | None, str]:
    """'de la tarde', 'pm'... -> ('tarde'|'noche'|'manana'|'madrugada'|None, texto sin la franja)."""
    m = re.search(r"\b(?:de|en|por) la (manana|tarde|noche|madrugada)\b", t)
    if m:
        return m.group(1), t[:m.start()] + " " + t[m.end():]
    m = re.search(r"\b(esta) (manana|tarde|noche)\b", t)
    if m:
        return m.group(2), t[:m.start()] + " hoy " + t[m.end():]
    m = re.search(r"(?<=\d)\s*(am|pm)\b|\b(am|pm)\b", t)
    if m:
        cual = m.group(1) or m.group(2)
        return ("manana" if cual == "am" else "tarde"), t[:m.start()] + " " + t[m.end():]
    return None, t


def _dia(t: str, hoy: date) -> tuple[date | None, bool]:
    """El dia que dice el texto, y si se dijo «proximo»."""
    if re.search(r"\bpasado manana\b", t):
        return hoy + timedelta(days=2), False
    if re.search(r"\bmanana\b", t):
        return hoy + timedelta(days=1), False
    if re.search(r"\bhoy\b", t):
        return hoy, False
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), False
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
    if m:
        anio = int(m.group(3)) if m.group(3) else hoy.year
        anio += 2000 if anio < 100 else 0
        dia = date(anio, int(m.group(2)), int(m.group(1)))
        if not m.group(3) and dia < hoy:
            dia = date(anio + 1, dia.month, dia.day)
        return dia, False
    m = re.search(r"\b(\d{1,2}) de (" + "|".join(MESES) + r")(?: de (\d{4}))?\b", t)
    if m:
        anio = int(m.group(3)) if m.group(3) else hoy.year
        dia = date(anio, MESES.index(m.group(2)) + 1, int(m.group(1)))
        if not m.group(3) and dia < hoy:
            dia = date(anio + 1, dia.month, dia.day)
        return dia, False
    m = re.search(r"\b(?:(proximo|siguiente|este) )?(" + "|".join(DIAS) + r")(?: (?:que viene|proximo))?\b", t)
    if m:
        proximo = m.group(1) in ("proximo", "siguiente") or bool(re.search(m.group(2) + r" (?:que viene|proximo)", t))
        faltan = (DIAS.index(m.group(2)) - hoy.weekday()) % 7
        if proximo and faltan == 0:
            faltan = 7
        return hoy + timedelta(days=faltan), proximo
    m = re.search(r"\bel (\d{1,2})\b(?! ?:)", t)
    if m and 1 <= int(m.group(1)) <= 31:
        n = int(m.group(1))
        mes, anio = hoy.month, hoy.year
        if n < hoy.day:
            mes, anio = (1, anio + 1) if mes == 12 else (mes + 1, anio)
        return date(anio, mes, n), False
    return None, False


_HORA_PALABRA = r"(una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)"


def _hora(t: str, franja: str | None) -> tuple[int, int] | None:
    if re.search(r"\bmediodia\b", t):
        return 12, 0
    if re.search(r"\bmedianoche\b", t):
        return 23, 59
    m = (re.search(r"\b(\d{1,2}):(\d{2})\b", t)
         or re.search(r"\ba las? (\d{1,2})(?:h| ?horas?)?(?: (y media|y cuarto|menos cuarto))?\b", t)
         or re.search(r"\ba las? " + _HORA_PALABRA + r"(?: (y media|y cuarto|menos cuarto))?\b", t)
         or (re.search(r"\b(\d{1,2})(?: (y media|y cuarto))?\s*$", t) if franja else None))
    if not m:
        return None
    hora = int(m.group(1)) if m.group(1).isdigit() else NUMEROS[m.group(1)]
    extra = m.group(2) if m.lastindex and m.lastindex >= 2 else None
    if extra and extra.isdigit():
        minuto = int(extra)
    elif extra == "y media":
        minuto = 30
    elif extra == "y cuarto":
        minuto = 15
    elif extra == "menos cuarto":
        hora, minuto = hora - 1, 45
    else:
        minuto = 0
    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return None
    return hora, minuto


def _con_franja(hora: int, franja: str | None) -> int:
    if franja in ("tarde", "noche") and 1 <= hora <= 11:
        return hora + 12
    if franja in ("manana", "madrugada") and hora == 12:
        return 0
    return hora


def interpretar(texto: str, ahora: datetime, hora_defecto: tuple[int, int] = (9, 0)) -> datetime | None:
    """La frase -> datetime con la zona de `ahora`, o None si no se entiende.

    `ahora` tiene que venir con zona (la de la persona)."""
    if not texto or not texto.strip():
        return None
    zona = ahora.tzinfo
    crudo = texto.strip().replace("T", " ") if re.match(r"^\d{4}-\d{2}-\d{2}T", texto.strip()) else texto.strip()

    # AAAA-MM-DD [HH:MM[:SS]] [zona]: lo que mas manda el modelo.
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?: (\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?))?\s*(Z|[+-]\d{2}:?\d{2})?", crudo)
    if m:
        try:
            if m.group(2):
                fecha = datetime.fromisoformat(f"{m.group(1)} {m.group(2).zfill(5) if len(m.group(2)) == 4 else m.group(2)}"
                                               + (m.group(3).replace("Z", "+00:00") if m.group(3) else ""))
            else:
                d = date.fromisoformat(m.group(1))
                fecha = datetime.combine(d, time(*hora_defecto))
        except ValueError:
            return None
        return (fecha if fecha.tzinfo else fecha.replace(tzinfo=zona)).astimezone(zona).replace(second=0, microsecond=0)

    t = _limpio(texto)
    relativo = _relativo(t, ahora)
    if relativo is not None:
        return relativo

    franja, sin_franja = _franja(t)
    try:
        dia, proximo = _dia(sin_franja, ahora.date())
    except ValueError:
        return None
    hm = _hora(sin_franja, franja)
    if hm is None and dia is None and franja is None:
        return None
    if hm is None:
        hm = {"tarde": (15, 0), "noche": (20, 0), "madrugada": (6, 0)}.get(franja, hora_defecto)
        franja = None
    hora, minuto = hm
    explicita = franja is not None or hora == 0 or hora >= 13 or ":" in sin_franja and hora >= 12

    def armar(d: date, h: int) -> datetime:
        return datetime.combine(d, time(h, minuto), tzinfo=zona)

    hora = _con_franja(hora, franja)
    if dia is None:
        candidatos = [hora] if explicita or hora == 12 else [hora, hora + 12]
        for h in candidatos:
            if armar(ahora.date(), h) > ahora:
                return armar(ahora.date(), h)
        return armar(ahora.date() + timedelta(days=1), candidatos[0])
    if dia == ahora.date():
        candidatos = [hora] if explicita or hora == 12 else [hora, hora + 12]
        for h in candidatos:
            if armar(dia, h) > ahora:
                return armar(dia, h)
        if not proximo and re.search(r"\b(" + "|".join(DIAS) + r")\b", sin_franja):
            return armar(dia + timedelta(days=7), candidatos[0])   # «el miercoles» dicho un miercoles tarde
        return armar(dia, candidatos[0])   # hoy pero ya paso: quien llama decide
    if not explicita and 1 <= hora <= 6:
        hora += 12
    return armar(dia, hora)


def zona(nombre: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(nombre or "America/Santo_Domingo")
    except Exception:  # noqa: BLE001 - una zona mal guardada no tumba el recordatorio
        return ZoneInfo("America/Santo_Domingo")
