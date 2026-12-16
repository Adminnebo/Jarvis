"""«Mañana a las 9» -> fecha y hora en la zona de la persona (recordatorios_fechas.py)."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend.recordatorios_fechas import interpretar

SD = ZoneInfo("America/Santo_Domingo")
# Miercoles 16 de diciembre de 2026, 10:00 en Santo Domingo (UTC-4, sin horario de verano).
AHORA = datetime(2026, 12, 16, 10, 0, tzinfo=SD)


def _(texto, ahora=AHORA):
    r = interpretar(texto, ahora)
    return r.strftime("%Y-%m-%d %H:%M") if r else None


@pytest.mark.parametrize("texto, esperado", [
    ("en 20 minutos", "2026-12-16 10:20"),
    ("en media hora", "2026-12-16 10:30"),
    ("dentro de una hora y media", "2026-12-16 11:30"),
    ("en 2 horas", "2026-12-16 12:00"),
    ("en 3 dias", "2026-12-19 10:00"),
    ("mañana a las 9", "2026-12-17 09:00"),
    ("Mañana en la mañana", "2026-12-17 09:00"),
    ("mañana a las 3", "2026-12-17 15:00"),          # otro dia, de 1 a 6 sin aclarar: de la tarde
    ("a las 3", "2026-12-16 15:00"),                 # la proxima que venga
    ("a las 9", "2026-12-16 21:00"),                 # las 9 de la manana ya pasaron
    ("a las 11", "2026-12-16 11:00"),
    ("a las 3 de la tarde", "2026-12-16 15:00"),
    ("a las 9 de la noche", "2026-12-16 21:00"),
    ("a las 3:30 pm", "2026-12-16 15:30"),
    ("3pm", "2026-12-16 15:00"),
    ("hoy a las 17:30", "2026-12-16 17:30"),
    ("al mediodía", "2026-12-16 12:00"),
    ("a las dos y media", "2026-12-16 14:30"),
    ("el viernes a las 10", "2026-12-18 10:00"),
    ("el viernes", "2026-12-18 09:00"),
    ("el próximo miércoles a las 8", "2026-12-23 08:00"),
    ("pasado mañana a las 7 de la noche", "2026-12-18 19:00"),
    ("20/12 a las 4", "2026-12-20 16:00"),
    ("el 20 de diciembre a las 10 de la mañana", "2026-12-20 10:00"),
    ("el 5", "2027-01-05 09:00"),                    # el 5 ya paso este mes
    ("esta tarde", "2026-12-16 15:00"),
    ("esta noche", "2026-12-16 20:00"),
    ("2026-12-20 15:00", "2026-12-20 15:00"),
    ("2026-12-20", "2026-12-20 09:00"),
    ("2026-12-20T15:00:00-04:00", "2026-12-20 15:00"),
    ("2026-12-20T19:00:00Z", "2026-12-20 15:00"),    # UTC -> hora de Santo Domingo
])
def test_interpreta(texto, esperado):
    assert _(texto) == esperado


def test_lo_que_no_se_entiende_es_none():
    assert _("blabla") is None
    assert _("") is None
    assert _("en 0 minutos") is None


def test_una_hora_que_ya_paso_sin_dia_es_manana():
    tarde = datetime(2026, 12, 16, 22, 0, tzinfo=SD)
    assert _("a las 8", tarde) == "2026-12-17 08:00"
    assert _("a las 21:00", tarde) == "2026-12-17 21:00"


def test_cruza_el_anio():
    fin = datetime(2026, 12, 31, 23, 50, tzinfo=SD)
    assert _("en 20 minutos", fin) == "2027-01-01 00:10"
    assert _("mañana a las 9", fin) == "2027-01-01 09:00"


def test_la_zona_es_la_de_ahora():
    madrid = datetime(2026, 12, 16, 10, 0, tzinfo=ZoneInfo("Europe/Madrid"))
    r = interpretar("mañana a las 9", madrid)
    assert r.utcoffset().total_seconds() == 3600 and r.hour == 9
