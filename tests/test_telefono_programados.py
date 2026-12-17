"""Lo que el telefono avisa con una alarma local (telefono_programados.py, APK v15 sin
notificacion fija): recordatorios, reuniones y el «Al día», con la misma clave que lo que
entrega despues el servidor."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import (al_dia, avisos, avisos_telefono, calendario, entrega, recordatorios,
                     telefono_programados)
from backend.main import app


@pytest.fixture(autouse=True)
def sin_cache():
    telefono_programados.olvidar_cache()
    yield
    telefono_programados.olvidar_cache()


@pytest.fixture
def sin_calendario(monkeypatch):
    monkeypatch.setattr(calendario, "conectados", lambda u: [])


def _ahora():
    return datetime.now(timezone.utc)


def test_recordatorio_manual_con_la_clave_de_su_entrega(sin_calendario):
    rec = recordatorios.crear("u1", "llamar a Pedro", "en 2 horas")
    (p,) = telefono_programados.programados("u1")
    assert p["clave"] == f"recordatorio:{rec['id']}#1" and p["tipo"] == "recordatorio" and not p["buscar"]
    assert "llamar a Pedro" in p["titulo"]
    assert abs(datetime.fromisoformat(p["cuando"]) - datetime.fromisoformat(rec["avisar"])) < timedelta(seconds=1)
    # cuando el servidor lo entrega, llega por la revision con la misma clave
    recordatorios.revisar_pendientes("u1", ahora=datetime.fromisoformat(rec["avisar"]) + timedelta(seconds=5))
    (t,) = [a for a in avisos_telefono.pendientes("u1") if a.get("tipo") == "recordatorio"]
    assert t["clave"] == p["clave"]
    # y ya no se programa (no esta pendiente)
    assert telefono_programados.programados("u1") == []


def test_cancelado_lejano_o_sin_canal_no_se_programa(sin_calendario):
    a = recordatorios.crear("u1", "uno", "en 2 horas")
    recordatorios.crear("u1", "lejos", "en 5 dias")
    recordatorios.cancelar("u1", a["id"])
    assert telefono_programados.programados("u1") == []
    recordatorios.crear("u1", "dos", "en 2 horas")
    assert len(telefono_programados.programados("u1")) == 1
    entrega.guardar_canales("u1", telefono=False)
    assert telefono_programados.programados("u1") == []


def test_reuniones_de_meet_y_teams_con_la_clave_del_aviso(monkeypatch):
    inicio = (_ahora() + timedelta(hours=2)).replace(second=0, microsecond=0)
    eventos = {
        "outlook": [{"id": "e1", "title": "Revision", "start": inicio.isoformat(), "status": "confirmed"},
                    {"id": "e2", "title": "Todo el dia", "start": inicio.isoformat(), "allDay": True},
                    {"id": "e3", "title": "No voy", "start": inicio.isoformat(),
                     "participants": [{"self": True, "status": "declined"}]}],
        "google": [{"id": "g1", "title": "", "start": inicio.isoformat()}],
    }
    pedidos = []
    monkeypatch.setattr(calendario, "conectados", lambda u: ["outlook", "google"])
    monkeypatch.setattr(calendario, "_eventos", lambda u, prov, i, f, z: pedidos.append(prov) or eventos[prov])
    monkeypatch.setattr(calendario, "minutos_persona", lambda u: 15)
    lista = telefono_programados.programados("u1")
    assert {p["clave"] for p in lista} == {f"outlook:reunion:e1@{inicio.isoformat()}",
                                          f"gmail:reunion:g:g1@{inicio.isoformat()}"}
    p = next(p for p in lista if "e1" in p["clave"])
    assert datetime.fromisoformat(p["cuando"]) == inicio - timedelta(minutes=15)
    assert p["titulo"] == "📅 Revision" and p["texto"].endswith("· Revision")
    telefono_programados.programados("u1")
    assert pedidos == ["outlook", "google"]   # la segunda vez, del cache: no se le pide otra vez al calendario
    # el aviso que crea calendario.py despues trae la misma clave
    avisos.crear("u1", f"reunion:e1@{inicio.isoformat()}", None, "Revision", "", "10:00 · Revision",
                 con_whatsapp=False, tipo="reunion", app="outlook")
    (r,) = avisos_telefono.reuniones_para_el_telefono("u1")
    assert r["clave"] == p["clave"]


def test_un_calendario_caido_no_rompe_lo_demas(monkeypatch):
    def caido(*a):
        raise calendario.ErrorCalendario("caido")

    monkeypatch.setattr(calendario, "conectados", lambda u: ["outlook"])
    monkeypatch.setattr(calendario, "_eventos", caido)
    recordatorios.crear("u1", "sigue", "en 2 horas")
    assert [p["tipo"] for p in telefono_programados.programados("u1")] == ["recordatorio"]


def test_al_dia_a_su_hora_y_sin_texto(sin_calendario, monkeypatch):
    zona = "America/Santo_Domingo"
    local = _ahora().astimezone(__import__("zoneinfo").ZoneInfo(zona)) + timedelta(hours=1)
    hora = f"{local.hour:02d}:00"
    al_dia.guardar_ajustes("u1", activo=True, horas=[hora], dias=[1, 2, 3, 4, 5, 6, 7], zona=zona)
    lista = telefono_programados.programados("u1")
    hoy = [p for p in lista if p["tipo"] == "al_dia"]
    assert hoy and all(p["buscar"] and p["texto"] == "" for p in hoy)
    primero = hoy[0]
    assert primero["clave"].startswith("al_dia:") and primero["clave"].endswith(f"T{hora}")
    cuando = datetime.fromisoformat(primero["cuando"]).astimezone(__import__("zoneinfo").ZoneInfo(zona))
    assert (cuando.hour, cuando.minute) == (int(hora[:2]), telefono_programados.AL_DIA_DESPUES_MIN)
    al_dia.guardar_ajustes("u1", activo=False)
    assert [p for p in telefono_programados.programados("u1") if p["tipo"] == "al_dia"] == []


def test_la_revision_trae_los_programados_si_los_pide(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    monkeypatch.setattr(calendario, "conectados", lambda u: [])
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    recordatorios.crear("admin", "algo", "en 2 horas")
    assert "programados" not in c.get("/api/avisos/telefono/pendientes").json()
    r = c.get("/api/avisos/telefono/pendientes?programados=1").json()
    assert r["avisos"] == [] and [p["tipo"] for p in r["programados"]] == ["recordatorio"]
