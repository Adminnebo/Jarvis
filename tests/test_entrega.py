"""Jarvis pasivo: entrega.py (campanita, telefono y WhatsApp a uno mismo)."""

import pytest

from backend import avisos, avisos_telefono, entrega, integraciones, whatsapp


@pytest.fixture
def sin_hilo(monkeypatch):
    """El WhatsApp sale en un hilo: en las pruebas se manda en el momento."""
    monkeypatch.setattr(entrega, "_despachar", entrega.mandar_pendientes)


def test_canales_por_defecto_y_guardar():
    assert entrega.canales("u1") == {"app": True, "telefono": True, "whatsapp": False}
    assert entrega.guardar_canales("u1", whatsapp=True, telefono=False) == {
        "app": True, "telefono": False, "whatsapp": True}
    assert entrega.canales("u1")["whatsapp"] is True
    assert entrega.canales("u2") == entrega.CANALES_DEFECTO   # cada persona lo suyo


def test_entregar_es_idempotente_y_va_a_la_campanita():
    id1 = entrega.entregar("u1", "al_dia", "Al día", "Tres prioridades", ref="2026-12-16T08:00")
    assert id1 and id1.startswith(entrega.PREFIJO)
    assert entrega.entregar("u1", "al_dia", "Al día", "otra vez", ref="2026-12-16T08:00") is None
    # misma ref en otro tipo u otra persona: si
    assert entrega.entregar("u1", "recordatorio", "R", "x", ref="2026-12-16T08:00")
    assert entrega.entregar("u2", "al_dia", "Al día", "x", ref="2026-12-16T08:00")
    (a,) = [x for x in avisos.listar("u1") if x["tipo"] == "al_dia"]
    assert (a["id"], a["app"], a["remitente"], a["resumen"]) == (id1, "jarvis", "Al día", "Tres prioridades")
    assert len(avisos.listar("u2")) == 1


def test_sin_canal_app_no_va_a_la_campanita_pero_si_al_telefono():
    entrega.guardar_canales("u1", app=False)
    id1 = entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r1")
    assert avisos.listar("u1") == []
    (t,) = avisos_telefono.pendientes("u1")
    assert (t["id"], t["canal"], t["jid"], t["nombre"]) == (id1, "jarvis", "", "Al día")


def test_sin_canal_telefono_no_llega_al_telefono():
    entrega.guardar_canales("u1", telefono=False)
    entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r1")
    assert avisos_telefono.pendientes("u1") == []


def test_visto_en_la_campanita_lo_quita_del_telefono():
    id1 = entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r1")
    assert len(avisos_telefono.pendientes("u1")) == 1
    avisos.marcar_visto("u1", id1)
    assert avisos_telefono.pendientes("u1") == []
    id2 = entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r2")
    assert entrega.marcar_visto("u2", id2) is False   # de otra persona: no
    assert entrega.marcar_visto("u1", id2) is True
    assert avisos.contador("u1") == 0


def test_whatsapp_solo_si_lo_encendio_y_a_su_numero(monkeypatch, sin_hilo):
    enviados = []
    monkeypatch.setattr(whatsapp, "configurado", lambda: True)
    monkeypatch.setattr(whatsapp, "enviar_texto", lambda n, t: enviados.append((n, t)))
    integraciones.guardar_reglas("u1", "", "+1 809 555 1234", True)
    entrega.entregar("u1", "al_dia", "Al día", "sin whatsapp", ref="r1")
    assert enviados == []                       # apagado por defecto
    entrega.guardar_canales("u1", whatsapp=True)
    entrega.entregar("u1", "al_dia", "Al día", "con whatsapp", ref="r2")
    assert len(enviados) == 1 and enviados[0][0] == integraciones.reglas("u1")["whatsapp"]
    assert "con whatsapp" in enviados[0][1]
    entrega.guardar_canales("u2", whatsapp=True)   # sin numero: nada
    entrega.entregar("u2", "al_dia", "Al día", "x", ref="r1")
    assert len(enviados) == 1
    assert entrega.listar("u2")[0]["whatsapp"] == "no_aplica"


def test_whatsapp_que_falla_se_reintenta_y_se_rinde(monkeypatch, sin_hilo):
    monkeypatch.setattr(whatsapp, "configurado", lambda: True)

    def falla(n, t):
        raise RuntimeError("caido")
    monkeypatch.setattr(whatsapp, "enviar_texto", falla)
    integraciones.guardar_reglas("u1", "", "+18095551234", True)
    entrega.guardar_canales("u1", whatsapp=True)
    entrega.entregar("u1", "al_dia", "Al día", "x", ref="r1")
    assert entrega.listar("u1")[0]["whatsapp"] == "pendiente"
    entrega.mandar_pendientes()
    entrega.mandar_pendientes()
    assert entrega.listar("u1")[0]["whatsapp"] == "fallido"


def test_ruta_visto_marca_la_entrega_aunque_no_haya_campanita(monkeypatch):
    from fastapi.testclient import TestClient

    from backend import main

    monkeypatch.setenv("JARVIS_PASSWORD", "clave-de-prueba")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(main.app)
    cliente.post("/acceso", data={"clave": "clave-de-prueba"}, follow_redirects=False)
    uid = "admin"
    entrega.guardar_canales(uid, app=False)
    id1 = entrega.entregar(uid, "al_dia", "Al día", "x", ref="r1")
    assert cliente.post(f"/api/avisos/{id1}/visto").json() == {"ok": True}
    assert entrega.obtener(uid, id1)["visto"] == 1
    assert cliente.post("/api/avisos/jvnoexiste/visto").status_code == 404
