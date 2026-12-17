"""Las cotizaciones de Jarvis en el tablero del panel de JH (pipeline_jh.py).

Nada sale a internet: el cliente HTTP es un httpx.MockTransport que guarda lo que le llega.
"""

import json
import threading
import time

import httpx
import pytest

from backend import cotizaciones, herramientas, pipeline_jh, whatsapp
from tests.test_cotizaciones import _preparar, catalogo, servicios  # noqa: F401 - fixtures
from tests.test_cotizaciones_jh import FILA_JH, base_jh, encendido  # noqa: F401 - fixtures
from tests.test_whatsapp import configurado  # noqa: F401 - fixture

URL = "https://portal.test/cotizaciones/api/hooks/opportunities"
CLAVE = "clave-de-pruebas-del-tablero"
REF = "abcdefghijklmnopqrst"
PDF = f"https://{REF}.supabase.co/storage/v1/object/public/Lucas/cotizacion_1000001.pdf"


@pytest.fixture
def panel(monkeypatch):
    """El panel falso. `respuesta` se puede cambiar; `pedidos` guarda lo recibido. Los avisos van
    en un hilo: `esperar()` espera a que terminen todos los que salieron."""
    estado = {"pedidos": [], "hilos": [], "respuesta": lambda pedido: httpx.Response(201, json={"ok": True})}

    def responder(pedido: httpx.Request) -> httpx.Response:
        estado["pedidos"].append(pedido)
        return estado["respuesta"](pedido)

    monkeypatch.setenv("JARVIS_PIPELINE_URL", URL)
    monkeypatch.setenv("JARVIS_PIPELINE_CLAVE", CLAVE)
    monkeypatch.setenv("SUPABASE_PROJECT_REF", REF)
    monkeypatch.setattr(pipeline_jh, "_cliente",
                        lambda: httpx.Client(transport=httpx.MockTransport(responder), timeout=pipeline_jh.TIEMPO))
    original = pipeline_jh._en_segundo_plano

    def en_segundo_plano(datos):
        hilo = original(datos)
        estado["hilos"].append(hilo)
        return hilo

    monkeypatch.setattr(pipeline_jh, "_en_segundo_plano", en_segundo_plano)

    def esperar():
        for hilo in estado["hilos"]:
            hilo.join(5)
        return [json.loads(p.content) for p in estado["pedidos"]]

    estado["esperar"] = esperar
    return estado


# ---------------------------------------------------------------- el aviso

def test_emitida_va_al_panel_sin_enviar_con_todo(panel):
    hilo = pipeline_jh.emitida(1000001, {"nombre": "FERRETERIA ELIAM MAX EIRL", "telefono": "8095551234"}, 236)
    assert isinstance(hilo, threading.Thread)
    [cuerpo] = panel["esperar"]()
    [pedido] = panel["pedidos"]
    assert str(pedido.url) == URL and pedido.method == "POST"
    assert pedido.headers["x-api-key"] == CLAVE
    assert cuerpo == {
        "origen": "jarvis", "etapa": "sin_enviar", "quoteNumber": 1000001, "externalId": "jarvis-1000001",
        "quotePdfUrl": PDF, "title": "FERRETERIA ELIAM MAX EIRL", "phone": "8095551234", "quoteAmount": 236.0,
    }


def test_de_contado_va_sin_telefono(panel):
    pipeline_jh.emitida("1000002", {"nombre": "JUAN PEREZ", "telefono": ""}, 118.5)
    [cuerpo] = panel["esperar"]()
    assert "phone" not in cuerpo
    assert cuerpo["title"] == "JUAN PEREZ" and cuerpo["quoteAmount"] == 118.5


def test_enviada_pasa_a_cotizacion_enviada_por_whatsapp(panel):
    pipeline_jh.enviada("1000001", "18095551234", "FERRETERIA ELIAM MAX EIRL", 236.0)
    [cuerpo] = panel["esperar"]()
    assert cuerpo["etapa"] == "enviada" and cuerpo["channel"] == "whatsapp"
    assert cuerpo["quoteNumber"] == 1000001 and cuerpo["phone"] == "18095551234"


@pytest.mark.parametrize("referencia", ["JV-00002", "3813", "999999", "", None, "1000001-A"])
def test_solo_las_de_la_serie_de_jarvis(panel, referencia):
    assert pipeline_jh.enviada(referencia, "18095551234") is None
    assert pipeline_jh.emitida(referencia, {"nombre": "X"}, 1) is None
    assert panel["esperar"]() == []


@pytest.mark.parametrize("falta", ["JARVIS_PIPELINE_URL", "JARVIS_PIPELINE_CLAVE"])
def test_sin_url_o_sin_clave_no_se_avisa_nada(panel, monkeypatch, falta):
    monkeypatch.delenv(falta)
    assert pipeline_jh.emitida(1000001, {"nombre": "X"}, 1) is None
    assert pipeline_jh.enviada("1000001", "18095551234") is None
    assert panel["esperar"]() == []


def test_si_el_panel_falla_solo_se_anota(panel, capsys):
    panel["respuesta"] = lambda pedido: httpx.Response(409, json={"error": "Esa cotización ya está en el tablero y no es de Jarvis"})
    pipeline_jh.emitida(1000001, {"nombre": "X"}, 1)
    panel["esperar"]()

    def cae(pedido):
        raise httpx.ConnectTimeout("lento")

    panel["respuesta"] = cae
    pipeline_jh.enviada("1000001", "18095551234")
    panel["esperar"]()
    salida = capsys.readouterr().out
    assert "[pipeline_jh] el panel no acepto la 1000001 (sin_enviar): 409 Esa cotización ya está" in salida
    assert "[pipeline_jh] el panel no respondio para la 1000001 (enviada): ConnectTimeout" in salida
    assert CLAVE not in salida


def test_no_frena_a_quien_llama(panel):
    def lento(pedido):
        time.sleep(1.0)
        return httpx.Response(201, json={"ok": True})

    panel["respuesta"] = lento
    antes = time.monotonic()
    pipeline_jh.emitida(1000001, {"nombre": "X"}, 1)
    assert time.monotonic() - antes < 0.5
    assert len(panel["esperar"]()) == 1


# ---------------------------------------------------------------- desde la emision y el envio

def test_emitir_en_jh_crea_la_tarjeta(encendido, panel):
    _preparar(cliente="6177", productos=json.dumps([{"codigo": "3790", "cantidad": 2}]))
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"] == "1000001"
    [cuerpo] = panel["esperar"]()
    assert cuerpo["etapa"] == "sin_enviar" and cuerpo["quoteNumber"] == 1000001
    assert cuerpo["title"] == "FERRETERIA ELIAM MAX EIRL" and cuerpo["quoteAmount"] == 236.0
    assert cuerpo["quotePdfUrl"] == PDF


def test_si_el_panel_falla_la_cotizacion_sale_igual(encendido, panel):
    panel["respuesta"] = lambda pedido: httpx.Response(500, json={"error": "Error interno del servidor"})
    _preparar(cliente="6177", productos=json.dumps([{"codigo": "3790", "cantidad": 2}]))
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    panel["esperar"]()
    assert adjuntos[0]["numero"] == "1000001" and "1000001" in texto


def test_emitir_con_el_interruptor_apagado_no_avisa(servicios, panel):
    _preparar(cliente="6177", productos=json.dumps([{"codigo": "3790", "cantidad": 2}]))
    texto, adjuntos = herramientas.ejecutar_completo("emitir_cotizacion", "{}", "admin")
    assert adjuntos[0]["numero"].startswith("JV-")
    assert panel["esperar"]() == []


def _con_fila(monkeypatch):
    monkeypatch.setattr(cotizaciones, "_filas_emitidas",
                        lambda params: [dict(FILA_JH)] if params.get("nfactura_jh") == "eq.1000003" else [])


def test_mandarla_por_whatsapp_la_mueve_a_enviada(configurado, panel, monkeypatch):
    _con_fila(monkeypatch)
    herramientas.ejecutar("preparar_envio_whatsapp", json.dumps({"numero": "809 555 1234", "cotizacion": "1000003"}), "admin")
    texto = herramientas.ejecutar("confirmar_envio_whatsapp", "{}", "admin")
    assert "Enviado por WhatsApp" in texto
    [cuerpo] = panel["esperar"]()
    assert cuerpo == {
        "origen": "jarvis", "etapa": "enviada", "quoteNumber": 1000003, "externalId": "jarvis-1000003",
        "quotePdfUrl": PDF.replace("1000001", "1000003"), "title": "FERRETERIA ELIAM MAX EIRL",
        "phone": "18095551234", "quoteAmount": 236.0, "channel": "whatsapp",
    }


def test_si_no_salio_por_whatsapp_no_se_mueve(configurado, panel, monkeypatch):
    _con_fila(monkeypatch)

    def falla(cuerpo, instancia):
        raise RuntimeError("Evolution caido")

    monkeypatch.setattr(whatsapp, "_enviar_media", falla)
    herramientas.ejecutar("preparar_envio_whatsapp", json.dumps({"numero": "809 555 1234", "cotizacion": "1000003"}), "admin")
    texto = herramientas.ejecutar("confirmar_envio_whatsapp", "{}", "admin")
    assert "No se pudo enviar" in texto
    assert panel["esperar"]() == []


def test_mandar_fotos_o_una_jv_no_avisa(configurado, panel):
    herramientas.ejecutar("preparar_envio_whatsapp", json.dumps({"numero": "809 555 1234", "codigos": "306714",
                                                                 "nombres": "Caja", "cotizacion": "JV-00002"}), "admin")
    assert "Enviado por WhatsApp" in herramientas.ejecutar("confirmar_envio_whatsapp", "{}", "admin")
    assert panel["esperar"]() == []


def test_si_el_panel_falla_el_envio_sale_igual(configurado, panel, monkeypatch):
    _con_fila(monkeypatch)

    def cae(pedido):
        raise httpx.ConnectError("sin red")

    panel["respuesta"] = cae
    herramientas.ejecutar("preparar_envio_whatsapp", json.dumps({"numero": "809 555 1234", "cotizacion": "1000003"}), "admin")
    texto = herramientas.ejecutar("confirmar_envio_whatsapp", "{}", "admin")
    panel["esperar"]()
    assert "Enviado por WhatsApp" in texto and "1000003" in texto
