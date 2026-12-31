"""Un WhatsApp «conectado» al que no le llegan los mensajes (whatsapp_salud.py)."""

import pytest

from backend import avisos, integraciones, whatsapp_chats, whatsapp_salud
from tests.test_whatsapp_evolution import conectado, evo  # noqa: F401 - fixtures

MIN = 60
CICLO = 50 * MIN   # cada cuanto se cae y vuelve la conexion


@pytest.fixture
def reloj(monkeypatch):
    class Reloj:
        t = 1_800_000_000.0

        def time(self):
            return self.t
    r = Reloj()
    monkeypatch.setattr(whatsapp_salud.time, "time", r.time)
    return r


def abrir(evo, instancia="jarvis-u1"):  # noqa: F811
    return whatsapp_chats.recibir_evolution({"event": "connection.update", "instance": instancia,
                                             "data": {"state": "open", "wuid": "18095551234@s.whatsapp.net"}}, evo["clave"])


def llega(evo, reloj, hace, n=1):  # noqa: F811
    """n mensajes de un grupo (no crean avisos de por si) mandados hace `hace` segundos."""
    for i in range(n):
        whatsapp_chats.recibir_evolution({"event": "messages.upsert", "instance": "jarvis-u1", "data": {
            "key": {"remoteJid": "123@g.us", "fromMe": False, "id": f"m{reloj.t}-{i}"},
            "message": {"conversation": "hola"}, "messageTimestamp": int(reloj.t - hace)}}, evo["clave"])


def avisados():
    return [a for a in avisos.listar("u1") if a["asunto"] == "Vuelve a vincular tu WhatsApp"]


def vueltas(evo, reloj, n):  # noqa: F811
    for _ in range(n):
        reloj.t += CICLO
        abrir(evo)


def test_pegada_avisa_una_sola_vez(conectado, reloj):  # noqa: F811
    abrir(conectado)
    reloj.t += 10 * MIN
    llega(conectado, reloj, 0)
    vueltas(conectado, reloj, 4)
    llega(conectado, reloj, 2 * CICLO + 10 * MIN, n=5)
    (a,) = avisados()
    assert (a["tipo"], a["app"]) == ("sistema", "whatsapp")
    vueltas(conectado, reloj, 1)
    llega(conectado, reloj, 3 * CICLO, n=5)
    assert len(avisados()) == 1
    assert whatsapp_salud.resumen("u1")["pegada"] is True
    assert integraciones.conexion("u1", "whatsapp")["estado"] == "conectado"


def test_una_noche_callada_no_avisa_pero_se_dice_desde_cuando(conectado, reloj):  # noqa: F811
    abrir(conectado)
    reloj.t += 10 * MIN
    llega(conectado, reloj, 0)
    assert whatsapp_salud.resumen("u1") is None
    vueltas(conectado, reloj, 11)
    llega_a = whatsapp_salud.resumen("u1")
    assert avisados() == [] and llega_a["pegada"] is False and llega_a["desde"].startswith("2027-01-15T08:10")
    llega(conectado, reloj, 0)
    assert whatsapp_salud.resumen("u1") is None


def test_un_corte_normal_suelta_lo_pendiente_al_volver_y_no_avisa(conectado, reloj):  # noqa: F811
    abrir(conectado)
    reloj.t += 6 * 3600   # el servidor estuvo apagado; lo de ese rato llega con la primera conexion
    abrir(conectado)
    llega(conectado, reloj, 3 * 3600, n=20)
    assert avisados() == []


def test_uno_o_dos_reenvios_tardios_en_una_conexion_sana_no_avisan(conectado, reloj):  # noqa: F811
    abrir(conectado)
    vueltas(conectado, reloj, 4)
    for _ in range(4):
        reloj.t += 6 * MIN
        llega(conectado, reloj, 3 * CICLO, n=2)
        llega(conectado, reloj, 0)
    assert avisados() == []


def test_al_volver_a_vincular_empieza_de_cero_y_el_historial_no_cuenta(conectado, reloj):  # noqa: F811
    abrir(conectado)
    vueltas(conectado, reloj, 4)
    llega(conectado, reloj, 2 * CICLO + 10 * MIN, n=3)
    assert whatsapp_salud.resumen("u1")["pegada"] is True
    whatsapp_chats.recibir_evolution({"event": "connection.update", "instance": "jarvis-u1",
                                      "data": {"state": "close", "statusReason": 401}}, conectado["clave"])
    assert whatsapp_salud.resumen("u1") is None
    reloj.t += MIN
    abrir(conectado)
    llega(conectado, reloj, 5 * 3600, n=50)
    reloj.t += 6 * MIN
    llega(conectado, reloj, 5 * 3600, n=50)
    assert whatsapp_salud.resumen("u1") is None and len(avisados()) == 1


def test_lo_que_entra_justo_al_reconectar_no_la_da_por_sana(conectado, reloj):  # noqa: F811
    abrir(conectado)
    vueltas(conectado, reloj, 4)
    llega(conectado, reloj, 2 * CICLO + 10 * MIN, n=3)
    llega(conectado, reloj, 30)
    assert whatsapp_salud.resumen("u1")["pegada"] is True
    reloj.t += 10 * MIN
    llega(conectado, reloj, 0)
    assert whatsapp_salud.resumen("u1") is None


def test_integraciones_lo_trae(conectado, reloj):  # noqa: F811
    abrir(conectado)
    vueltas(conectado, reloj, 4)
    llega(conectado, reloj, 2 * CICLO + 10 * MIN, n=3)
    (w,) = [a for a in integraciones.catalogo("u1") if a["app"] == "whatsapp"]
    assert w["estado"] == "conectado" and w["salud"]["pegada"] is True


@pytest.mark.parametrize("momento", [None, "", "ayer", {"low": 1}])
def test_un_momento_raro_no_rompe_nada(conectado, reloj, momento):  # noqa: F811
    abrir(conectado)
    whatsapp_salud.mensaje("u1", momento)
    assert avisados() == []
