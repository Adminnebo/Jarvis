"""Envios por el numero de Camila (el panel de JH) para quien no tiene su WhatsApp vinculado."""

import json

import httpx
import pytest

from backend import envio_camila, herramientas, pipeline_jh, whatsapp
from tests.test_whatsapp import configurado  # noqa: F401 - el fixture de siempre

URL = "https://whatsapp.test/api/envio-jarvis"


@pytest.fixture
def panel(monkeypatch):
    """El panel de mentira: guarda lo que le piden y responde lo que diga `responder`."""
    monkeypatch.setenv("JARVIS_ENVIO_PANEL_URL", URL)
    monkeypatch.setenv("JARVIS_ENVIO_PANEL_CLAVE", "clave-envio")
    estado = {"pedidos": [], "responder": None}

    def manejar(peticion: httpx.Request) -> httpx.Response:
        cuerpo = json.loads(peticion.content)
        estado["pedidos"].append({"url": str(peticion.url), "clave": peticion.headers.get("x-api-key"), **cuerpo})
        if estado["responder"]:
            return estado["responder"](cuerpo)
        return httpx.Response(200, json={"ok": True, "resultados": [
            {"ok": True, "wamid": f"wamid.{i}", "error": None} for i, _ in enumerate(cuerpo["archivos"])]})

    monkeypatch.setattr(envio_camila, "_cliente",
                        lambda: httpx.Client(transport=httpx.MockTransport(manejar)))
    return estado


@pytest.fixture
def sin_vincular(configurado, monkeypatch):  # noqa: F811
    from backend import whatsapp_chats

    monkeypatch.setattr(whatsapp_chats, "_instancia", lambda uid: None)
    avisos = []
    monkeypatch.setattr(pipeline_jh, "enviada", lambda *a: avisos.append(a))
    return {"evolution": configurado, "pipeline": avisos}


def _preparar(usuario="carlos", **argumentos):
    return herramientas.ejecutar("preparar_envio_whatsapp", json.dumps(argumentos), usuario)


def _confirmar(usuario="carlos"):
    return herramientas.ejecutar("confirmar_envio_whatsapp", "{}", usuario)


# --- el modulo -------------------------------------------------------------

def test_sin_configurar_no_esta_disponible(entorno_limpio):
    assert not envio_camila.configurado()
    with pytest.raises(envio_camila.ErrorPanel):
        envio_camila.enviar("18095551234", [{"tipo": "image", "link": "https://x"}], "Carlos")


def test_manda_con_la_clave_y_devuelve_cada_resultado(entorno_limpio, panel):
    archivos = [{"tipo": "document", "link": "https://a.pdf"}, {"tipo": "image", "link": "https://b.jpg"}]
    salida = envio_camila.enviar("18095551234", archivos, "Carlos Garcia")
    assert salida == [{"ok": True, "wamid": "wamid.0", "error": None, "via": None},
                      {"ok": True, "wamid": "wamid.1", "error": None, "via": None}]
    assert panel["pedidos"] == [{"url": URL, "clave": "clave-envio", "to": "18095551234",
                                 "vendedor": "Carlos Garcia", "archivos": archivos}]


def test_ventana_cerrada_se_distingue(entorno_limpio, panel):
    panel["responder"] = lambda c: httpx.Response(409, json={"error": "ventana_cerrada", "mensaje": "El cliente nunca le ha escrito a Camila."})
    with pytest.raises(envio_camila.VentanaCerrada, match="nunca le ha escrito"):
        envio_camila.enviar("18095551234", [{"tipo": "image", "link": "https://x"}], "Carlos")


@pytest.mark.parametrize("respuesta", [
    lambda c: httpx.Response(500, json={"error": "Error interno del servidor"}),
    lambda c: httpx.Response(401, json={"error": "API key inválida"}),
    lambda c: httpx.Response(200, text="no es json"),
    lambda c: httpx.Response(200, json={"ok": True, "resultados": []}),   # no cuadra con lo pedido
])
def test_lo_que_falla_en_el_panel_es_error_de_panel(entorno_limpio, panel, respuesta):
    panel["responder"] = respuesta
    with pytest.raises(envio_camila.ErrorPanel):
        envio_camila.enviar("18095551234", [{"tipo": "image", "link": "https://x"}], "Carlos")


def test_panel_caido_o_lento(entorno_limpio, monkeypatch):
    monkeypatch.setenv("JARVIS_ENVIO_PANEL_URL", URL)
    monkeypatch.setenv("JARVIS_ENVIO_PANEL_CLAVE", "c")

    def lento(peticion):
        raise httpx.ReadTimeout("lento", request=peticion)

    monkeypatch.setattr(envio_camila, "_cliente", lambda: httpx.Client(transport=httpx.MockTransport(lento)))
    with pytest.raises(envio_camila.ErrorPanel, match="a tiempo"):
        envio_camila.enviar("18095551234", [{"tipo": "image", "link": "https://x"}], "Carlos")


def test_traduce_el_cuerpo_de_evolution():
    assert envio_camila.archivo_de({"mediatype": "document", "media": "https://f/a.pdf",
                                    "fileName": "PRUEBA - JV-00002.pdf", "caption": "JH · Cotización JV-00002"}) == {
        "tipo": "document", "link": "https://f/a.pdf", "filename": "PRUEBA - JV-00002.pdf",
        "caption": "JH · Cotización JV-00002"}
    assert envio_camila.archivo_de({"mediatype": "image", "media": "https://f/b.png"})["tipo"] == "image"


# --- desde whatsapp.py -----------------------------------------------------

def test_con_su_whatsapp_vinculado_sigue_saliendo_del_suyo(configurado, panel):  # noqa: F811
    texto = _preparar(numero="8095551234", codigos="306714")
    assert "Sale del WhatsApp de la persona" in texto and "Camila" not in texto
    _confirmar()
    assert configurado and panel["pedidos"] == []


def test_sin_vincular_sale_por_camila_y_queda_en_el_panel(sin_vincular, panel):
    texto = _preparar(numero="8095551234", codigos="306714", tipo="ficha", cotizacion="JV-00002")
    assert "numero de Camila (+1 809-242-3585)" in texto and "24" in texto
    respuesta = _confirmar()
    assert "desde el numero de Camila" in respuesta and "panel de JH" in respuesta
    assert sin_vincular["evolution"] == []              # nada por Evolution
    (pedido,) = panel["pedidos"]
    assert pedido["to"] == "18095551234"
    assert [a["tipo"] for a in pedido["archivos"]] == ["document", "document"]
    assert pedido["archivos"][1]["link"].startswith("https://firmado/JV-00002.pdf")
    assert pedido["archivos"][1]["filename"] == "PRUEBA - JV-00002.pdf"
    assert len(sin_vincular["pipeline"]) == 1 and sin_vincular["pipeline"][0][0] == "JV-00002"


def test_ventana_cerrada_lo_dice_y_no_sale_nada(sin_vincular, panel):
    panel["responder"] = lambda c: httpx.Response(409, json={
        "error": "ventana_cerrada",
        "mensaje": "El cliente le escribió a Camila por última vez hace más de 24 horas; WhatsApp no deja mandarle archivos por ese número hasta que vuelva a escribir."})
    _preparar(numero="8095551234", cotizacion="JV-00002")
    respuesta = _confirmar()
    assert respuesta.startswith("No salio nada")
    assert "más de 24 horas" in respuesta and "Integraciones" in respuesta and "+1 809-242-3585" in respuesta
    assert sin_vincular["pipeline"] == [] and sin_vincular["evolution"] == []
    # Si el cliente escribe en estos minutos, basta con reintentar.
    panel["responder"] = None
    assert "desde el numero de Camila" in _confirmar()


def test_si_el_panel_falla_queda_preparado(sin_vincular, panel):
    panel["responder"] = lambda c: httpx.Response(500, json={"error": "x"})
    _preparar(numero="8095551234", codigos="306714")
    assert "No se pudo enviar" in _confirmar()
    assert "carlos" in whatsapp._pendientes


def test_si_meta_rechaza_uno_se_dice_cual(sin_vincular, panel):
    panel["responder"] = lambda c: httpx.Response(200, json={"ok": True, "resultados": [
        {"ok": True, "wamid": "w1", "error": None}, {"ok": False, "wamid": None, "error": "Media download error"}]})
    _preparar(numero="8095551234", codigos="306714", tipo="ambas")
    respuesta = _confirmar()
    assert "Enviado por WhatsApp" in respuesta and "No se pudo enviar: ficha tecnica de 306714" in respuesta


def test_sin_vincular_y_sin_panel_configurado_pide_conectarlo(sin_vincular):
    texto = _preparar(numero="8095551234", codigos="306714")
    assert "No tienes tu WhatsApp conectado en Jarvis" in texto
    assert whatsapp._pendientes == {}


def test_cada_archivo_lleva_los_datos_de_su_plantilla(sin_vincular, panel):
    _preparar(numero="8095551234", codigos="306714", tipo="ambas", nombres="Breaker 1P 20A",
              cotizacion="JV-00002")
    _confirmar()
    (pedido,) = panel["pedidos"]
    por_tipo = {a["tipo"] + (":" + a["plantilla"]["tipo"] if "plantilla" in a else ""): a for a in pedido["archivos"]}
    assert set(por_tipo) == {"image", "document:ficha", "document:cotizacion"}   # la foto no lleva plantilla
    assert por_tipo["document:cotizacion"]["plantilla"] == {"tipo": "cotizacion", "cliente": "PRUEBA", "numero": "JV-00002"}
    assert por_tipo["document:ficha"]["plantilla"]["producto"] == "Breaker 1P 20A"


def test_con_la_ventana_cerrada_sale_con_plantilla_y_lo_dice(sin_vincular, panel):
    panel["responder"] = lambda c: httpx.Response(200, json={"ok": True, "resultados": [
        {"ok": True, "wamid": "w1", "error": None, "via": "plantilla"}]})
    _preparar(numero="8095551234", cotizacion="JV-00002")
    respuesta = _confirmar()
    assert "Enviado por WhatsApp" in respuesta and "plantilla" in respuesta and "24 horas" in respuesta
    assert len(sin_vincular["pipeline"]) == 1


def test_la_foto_sin_ventana_no_sale_y_se_explica(sin_vincular, panel):
    panel["responder"] = lambda c: httpx.Response(200, json={"ok": True, "resultados": [
        {"ok": False, "wamid": None, "error": "ventana_cerrada", "via": None},
        {"ok": True, "wamid": "w2", "error": None, "via": "plantilla"}]})
    _preparar(numero="8095551234", codigos="306714", tipo="ambas")
    respuesta = _confirmar()
    assert "No salio imagen de 306714" in respuesta and "fotos no tienen plantilla" in respuesta
    assert "ficha tecnica de 306714" in respuesta and "No se pudo enviar" not in respuesta
