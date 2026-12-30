"""Renombrar una reunion hablando (backend/reuniones_nombre.py)."""
from datetime import datetime, timedelta

import pytest

from backend import herramientas, reuniones, reuniones_nombre
from backend import reuniones_datos as rd

AHORA = datetime(2026, 3, 11, 18, 0, tzinfo=reuniones.ZONA)


def _crear(clave, titulo, cuando, dueno="u1", tipo="presencial", estado="lista", otros=()):
    r = rd.crear_o_obtener(clave, "", titulo, cuando.isoformat(), (cuando + timedelta(hours=1)).isoformat())
    for quien in (dueno, *otros):
        rd.interesar(r["id"], quien, True)
    rd.actualizar(r["id"], tipo=tipo, estado=estado)
    return r["id"]


@pytest.fixture
def agenda():
    hoy = AHORA.replace(hour=0)
    return {
        "ayer2": _crear("a", "Reunión presencial de las 14:10", hoy - timedelta(hours=9, minutes=50)),
        "manana": _crear("b", "Inventario de la sucursal", hoy + timedelta(hours=9)),
        "hoy2": _crear("c", "Reunión presencial de las 13:55", hoy + timedelta(hours=13, minutes=55)),
        "tarde": _crear("d", "Repaso con Ana", hoy + timedelta(hours=16)),
    }


def _titulo(id_):
    return rd.obtener(id_)["titulo"]


@pytest.mark.parametrize("cual, clave", [
    ("ultima", "tarde"), ("la última reunión que se hizo", "tarde"),
    ("14:00", "hoy2"), ("la de las 2", "hoy2"), ("2 pm", "hoy2"), ("la de ayer a las 2", "ayer2"),
    ("2026-03-10", "ayer2"), ("2026-03-11 09:00", "manana"), ("inventario", "manana"), ("la de Ana", "tarde"),
])
def test_encuentra_cual(agenda, cual, clave):
    texto, cambio = reuniones_nombre.renombrar("u1", "  Plan   nuevo ", cual, AHORA)
    assert cambio and "«Plan nuevo»" in texto
    assert [k for k, v in agenda.items() if _titulo(v) == "Plan nuevo"] == [clave]


@pytest.mark.parametrize("cual, dice", [
    ("", "Pregunta cual"), ("reunion presencial", "Pregunta cual"), ("hoy", "Pregunta cual"),
    ("presupuesto", "No encontre"), ("2 am", "No encontre"), ("2026-99-99 presupuesto", "No encontre"),
])
def test_si_no_esta_claro_no_cambia_nada(agenda, cual, dice):
    antes = [_titulo(v) for v in agenda.values()]
    texto, cambio = reuniones_nombre.renombrar("u1", "Plan", cual, AHORA)
    assert not cambio and dice in texto and "«Repaso con Ana» (2026-03-11 16:00)" in texto or "Pregunta cual" in texto
    assert antes == [_titulo(v) for v in agenda.values()]


def test_sin_nombre_pregunta_solo_eso(agenda):
    texto, cambio = reuniones_nombre.renombrar("u1", "  ", "ultima", AHORA)
    assert not cambio and texto.startswith("Falta el nombre nuevo")


def test_meet_y_ajenas_no_se_cambian(agenda):
    meet = _crear("m", "Llamada semanal", AHORA - timedelta(minutes=50), tipo="meet")
    texto, cambio = reuniones_nombre.renombrar("u1", "Otra", "ultima", AHORA)
    assert not cambio and "viene del calendario" in texto and "Repaso con Ana" in texto
    ajena = _crear("x", "Entrevista", AHORA - timedelta(minutes=20), dueno="u2", otros=("u1",))
    texto, cambio = reuniones_nombre.renombrar("u1", "Otra", "entrevista", AHORA)
    assert not cambio and "la grabo otra persona" in texto
    assert (_titulo(meet), _titulo(ajena)) == ("Llamada semanal", "Entrevista")
    # Quien no esta en ninguna no se entera de las de los demas.
    texto, cambio = reuniones_nombre.renombrar("u3", "Otra", "entrevista", AHORA)
    assert not cambio and "Entrevista" not in texto


def test_con_una_sola_no_pregunta_y_no_cuenta_las_que_no_han_sido():
    id_ = _crear("s", "Reunión presencial de las 10:00", AHORA - timedelta(hours=8))
    _crear("f", "La de mañana", AHORA + timedelta(hours=20), tipo="meet", estado="agendada")
    assert reuniones_nombre.renombrar("u1", "Cierre", "", AHORA)[1] and _titulo(id_) == "Cierre"


def test_la_herramienta(monkeypatch):
    monkeypatch.setattr(herramientas, "_reuniones_disponible", lambda: True)
    id_ = _crear("h", "Reunión presencial", datetime.now(reuniones.ZONA) - timedelta(hours=1))
    texto = herramientas.ejecutar("renombrar_reunion", '{"titulo": "Cierre", "cual": "ultima"}', "u1")
    assert texto.startswith("Listo") and _titulo(id_) == "Cierre"
