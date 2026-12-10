"""La voz en vivo de los lentes directo en Jarvis (voz_lentes.py), sin su puente."""

import asyncio
import base64
import json
from array import array

import pytest
from starlette.websockets import WebSocketDisconnect

from backend import cerebro, cuentas, dispositivos, herramientas, voz_lentes

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200


# --- Piezas puras ---

def test_remuestrear_estira_2_a_3_sin_saltos():
    entrada = array("h", [0, 300, 600, 900]).tobytes()
    salida = array("h")
    salida.frombytes(voz_lentes.remuestrear_16_a_24(entrada))
    assert list(salida) == [0, 200, 400, 600, 800, 900]
    assert voz_lentes.remuestrear_16_a_24(b"") == b""
    assert voz_lentes.remuestrear_16_a_24(b"\x01") == b""          # media muestra: nada
    plano = array("h", [1234] * 320).tobytes()                     # 20 ms a 16 kHz
    estirado = array("h")
    estirado.frombytes(voz_lentes.remuestrear_16_a_24(plano))
    assert len(estirado) == 480 and set(estirado) == {1234}


def _cfg():
    return {
        "type": "realtime", "model": "gpt-realtime-2.1", "instructions": "Eres Jarvis.",
        "audio": {"input": {"transcription": {"model": "gpt-live-transcribe", "language": "es"},
                            "noise_reduction": {"type": "far_field"},
                            "turn_detection": {"type": "server_vad", "silence_duration_ms": 700}},
                  "output": {"voice": "marin"}},
        "tools": [{"type": "function", "name": "hora_actual"}],
        "tool_choice": "auto",
    }


def test_la_sesion_va_en_pcm_24k_con_microfono_cercano_y_tomar_foto():
    sesion = voz_lentes.construir_sesion(_cfg())
    entrada, salida = sesion["audio"]["input"], sesion["audio"]["output"]
    assert entrada["format"] == salida["format"] == {"type": "audio/pcm", "rate": 24000}
    assert entrada["noise_reduction"] == {"type": "near_field"}
    assert entrada["turn_detection"]["silence_duration_ms"] == 300
    assert entrada["transcription"]["model"] == "gpt-live-transcribe"
    assert salida["voice"] == "marin"
    assert [h["name"] for h in sesion["tools"]] == ["hora_actual", "tomar_foto"]
    assert sesion["instructions"].startswith("Eres Jarvis.") and "lentes inteligentes" in sesion["instructions"]
    # Sin lentes, la camara es la del telefono.
    assert "desde el telefono" in voz_lentes.construir_sesion(_cfg(), telefono=True)["instructions"]
    # No se duplica, y no se toca la configuracion original (sale de cerebro).
    cfg = _cfg()
    cfg["tools"].append(voz_lentes.HERRAMIENTA_FOTO)
    assert [h["name"] for h in voz_lentes.construir_sesion(cfg)["tools"]].count("tomar_foto") == 1
    assert _cfg()["audio"]["input"]["noise_reduction"] == {"type": "far_field"}


def test_la_foto_se_valida_antes_de_mostrarsela_al_modelo():
    ok = voz_lentes.leer_imagen({"mime": "image/jpeg", "dato": base64.b64encode(JPEG).decode(), "ancho": 640, "alto": 480})
    assert ok["bytes"] == JPEG and (ok["ancho"], ok["alto"]) == (640, 480)
    with pytest.raises(voz_lentes.FotoMala, match="formato"):
        voz_lentes.leer_imagen({"mime": "image/gif", "dato": "R0lG"})
    with pytest.raises(voz_lentes.FotoMala, match="no es image/png"):
        voz_lentes.leer_imagen({"mime": "image/png", "dato": base64.b64encode(JPEG).decode()})
    with pytest.raises(voz_lentes.FotoMala, match="pesa mas"):
        voz_lentes.leer_imagen({"mime": "image/jpeg", "dato": base64.b64encode(JPEG).decode()}, max_bytes=50)
    with pytest.raises(voz_lentes.FotoMala, match="vacia"):
        voz_lentes.leer_imagen({"mime": "image/jpeg", "dato": ""})


def test_los_adjuntos_van_al_chat_de_la_app_solo_por_https():
    mensajes = voz_lentes.mensajes_de_adjuntos([
        {"url": "https://x.test/a.jpg", "titulo": "Llave", "codigo": "L-1"},
        {"url": "https://x.test/ficha", "titulo": "Ficha", "tipo": "ficha"},
        {"url": "https://x.test/c.pdf", "titulo": "COT-1", "tipo": "cotizacion", "total": 1500},
        {"url": "http://x.test/inseguro.jpg"},
        "basura",
    ])
    assert [m["tipo"] for m in mensajes] == ["imagen_jarvis", "documento_jarvis", "documento_jarvis"]
    assert mensajes[0]["detalle"] == "Codigo L-1"
    assert mensajes[1]["tipo_documento"] == "ficha_tecnica"
    assert mensajes[2]["detalle"] == "Total RD$ 1,500.00"
    assert voz_lentes.mensajes_de_adjuntos(None) == []


# --- La sesion entera, con un OpenAI de mentira ---

class OpenAIFalso:
    """Responde como Realtime: pide una herramienta de Jarvis y una foto, y contesta."""

    def __init__(self):
        self.enviados = []
        self.cola = asyncio.Queue()
        self.cerrado = False

    def _soltar(self, *eventos):
        for ev in eventos:
            self.cola.put_nowait(ev)

    async def send(self, crudo):
        ev = json.loads(crudo)
        self.enviados.append(ev)
        t = ev.get("type")
        if t == "session.update":
            self._soltar(
                {"type": "conversation.item.input_audio_transcription.completed",
                 "transcript": "Que es esto?", "usage": {"type": "duration", "seconds": 2}},
                {"type": "response.created"},
                {"type": "response.function_call_arguments.done", "call_id": "c1",
                 "name": "buscar_producto", "arguments": "{\"texto\": \"llave\"}"},
                {"type": "response.function_call_arguments.done", "call_id": "c2",
                 "name": "tomar_foto", "arguments": "{\"motivo\": \"ver la pieza\"}"},
                {"type": "response.done", "response": {"usage": {
                    "input_tokens": 100, "output_tokens": 10,
                    "input_token_details": {"text_tokens": 20, "audio_tokens": 80},
                    "output_token_details": {"text_tokens": 10, "audio_tokens": 0}}}},
            )
        elif t == "response.create":
            self._soltar(
                {"type": "response.created"},
                {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 8).decode()},
                {"type": "response.output_audio_transcript.done", "transcript": "Es una llave de paso."},
                {"type": "response.done", "response": {"usage": {
                    "input_tokens": 300, "output_tokens": 60,
                    "input_token_details": {"text_tokens": 200, "audio_tokens": 100},
                    "output_token_details": {"text_tokens": 15, "audio_tokens": 45}}}},
            )

    def __aiter__(self):
        return self

    async def __anext__(self):
        ev = await self.cola.get()
        if ev is None:
            raise StopAsyncIteration
        return json.dumps(ev)

    async def close(self):
        if not self.cerrado:
            self.cerrado = True
            self.cola.put_nowait(None)


def _lentes(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    org = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    _, token = dispositivos.vincular(dispositivos.generar_codigo(org.id, "lentes")["codigo"])
    monkeypatch.setattr(cerebro, "configuracion_de_sesion", lambda usuario, extra="": _cfg())
    falso = OpenAIFalso()

    async def abrir(modelo):
        falso.modelo = modelo
        return falso

    monkeypatch.setattr(voz_lentes, "_abrir_openai", abrir)
    return TestClient(app), {"Authorization": f"Bearer {token}"}, org, falso


def _consumo(usuario_id):
    from backend import basedatos

    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute(
            "SELECT modo, modelo, organizacion_id, dispositivo, costo FROM consumo "
            "WHERE usuario_id = ? ORDER BY id", (usuario_id,))]


def test_una_sesion_de_lentes_habla_usa_herramientas_ve_la_foto_y_anota_a_la_persona(monkeypatch):
    cliente, h, org, falso = _lentes(monkeypatch)
    llamadas = []

    def ejecutar(nombre, argumentos, usuario_id, quien=None, dispositivo="navegador"):
        llamadas.append((nombre, usuario_id, dispositivo))
        return "Llave de paso 1/2, RD$ 350", [{"url": "https://x.test/llave.jpg", "titulo": "Llave"}]

    monkeypatch.setattr(herramientas, "ejecutar_completo", ejecutar)

    recibidos, audio = [], b""
    with cliente.websocket_connect("/api/voz/vivo", headers=h) as ws:
        assert ws.receive_json() == {"tipo": "listo"}
        ws.send_bytes(array("h", [100] * 320).tobytes())
        while True:
            mensaje = ws.receive()
            if mensaje.get("bytes"):
                audio += mensaje["bytes"]
                continue
            ctrl = json.loads(mensaje["text"])
            recibidos.append(ctrl)
            if ctrl["tipo"] == "captura":
                assert ctrl["origen"] == "lentes" and ctrl["motivo"] == "ver la pieza"
                ws.send_json({"tipo": "imagen", "id": ctrl["id"], "mime": "image/jpeg",
                              "dato": base64.b64encode(JPEG).decode(), "ancho": 640, "alto": 480})
            if ctrl["tipo"] == "finTurno" and audio:
                break

    tipos = [c["tipo"] for c in recibidos]
    assert "imagen_jarvis" in tipos
    assert {"tipo": "transcripcion", "quien": "jarvis", "dato": "Es una llave de paso.", "final": True} in recibidos
    assert audio == b"\x01\x02" * 8
    assert llamadas == [("buscar_producto", org.id, "lentes")]

    enviados = [e["type"] for e in falso.enviados]
    assert enviados[0] == "session.update"
    assert falso.enviados[0]["session"]["audio"]["input"]["format"]["rate"] == 24000
    # El microfono entra estirado a 24 kHz: 320 muestras -> 480.
    append = next(e for e in falso.enviados if e["type"] == "input_audio_buffer.append")
    assert len(base64.b64decode(append["audio"])) == 480 * 2
    salidas = {e["item"]["call_id"]: e["item"]["output"] for e in falso.enviados
               if e["type"] == "conversation.item.create" and e["item"]["type"] == "function_call_output"}
    assert salidas["c1"] == "Llave de paso 1/2, RD$ 350"
    assert salidas["c2"].startswith("Foto #1 tomada ahora (640x480)")
    imagen = next(e for e in falso.enviados if e["type"] == "conversation.item.create"
                  and e["item"]["type"] == "message")
    assert imagen["item"]["content"][0]["image_url"].startswith("data:image/jpeg;base64,")
    # Una sola respuesta pedida, despues de las dos herramientas.
    assert enviados.count("response.create") == 1
    assert enviados.index("response.create") > enviados.index("conversation.item.create")

    filas = _consumo(org.id)
    assert {f["dispositivo"] for f in filas} == {"lentes"}
    assert {f["organizacion_id"] for f in filas} == {org.organizacion_id}
    modos = [f["modo"] for f in filas]
    assert modos[0] == "apertura" and modos[-1] == "sesion"
    assert modos.count("voz") == 2 and modos.count("transcripcion") == 1
    assert sum(f["costo"] for f in filas) > 0


def test_sin_llave_o_con_una_revocada_no_se_abre_la_voz(monkeypatch):
    cliente, h, org, _ = _lentes(monkeypatch)
    for cabeceras in ({}, {"Authorization": "Bearer una-que-no-existe"}):
        with pytest.raises(WebSocketDisconnect) as fallo:
            with cliente.websocket_connect("/api/voz/vivo", headers=cabeceras):
                pass
        assert fallo.value.code == 4401
    # Desvincular desde la app corta los lentes.
    assert cliente.delete("/api/dispositivos/yo", headers=h).status_code == 200
    with pytest.raises(WebSocketDisconnect) as fallo:
        with cliente.websocket_connect("/api/voz/vivo", headers=h):
            pass
    assert fallo.value.code == 4401


def test_si_openai_no_abre_la_app_recibe_un_error_que_puede_decir(monkeypatch):
    cliente, h, _, _ = _lentes(monkeypatch)

    async def no_abre(modelo):
        raise OSError("sin red")

    monkeypatch.setattr(voz_lentes, "_abrir_openai", no_abre)
    with cliente.websocket_connect("/api/voz/vivo", headers=h) as ws:
        assert ws.receive_json() == {"tipo": "error", "dato": "No pude abrir la voz."}


def test_los_lentes_suben_una_foto_suelta_a_su_jarvis(monkeypatch):
    cliente, h, org, _ = _lentes(monkeypatch)
    vistos = []

    def leer_foto(url, motivo, usuario, dispositivo):
        vistos.append((motivo, usuario.id, dispositivo))
        return "Una llave de paso."

    monkeypatch.setattr(cerebro, "leer_foto", leer_foto)
    r = cliente.post("/api/fotos", headers=h, json={
        "mime": "image/jpeg", "dato": base64.b64encode(JPEG).decode(), "motivo": "prueba", "origen": "lentes"})
    assert r.status_code == 200 and r.json()["lectura"] == "Una llave de paso."
    assert vistos == [("prueba", org.id, "lentes")]


# --- Los lentes dentro de la app de Jarvis (la sesion de la persona, sin llave) ---

def _con_la_sesion(monkeypatch):
    from backend import acceso

    cliente, _, org, falso = _lentes(monkeypatch)
    return cliente, {"cookie": f"{acceso.COOKIE}={acceso.crear_token(org)}"}, org, falso


def test_desde_la_app_entra_con_la_sesion_y_lo_hablado_queda_en_su_chat(monkeypatch):
    from backend import memoria

    cliente, h, org, _ = _con_la_sesion(monkeypatch)
    monkeypatch.setattr(herramientas, "ejecutar_completo", lambda *a, **k: (
        "Llave de paso 1/2", [{"tipo": "imagen", "url": "https://x.test/llave.jpg", "titulo": "Llave",
                                "codigo": "LL-1", "interno": "no sale"}]))

    recibidos, con_audio = [], False
    with cliente.websocket_connect("/api/voz/vivo", headers=h) as ws:
        assert ws.receive_json() == {"tipo": "listo"}
        while True:
            mensaje = ws.receive()
            if mensaje.get("bytes"):
                con_audio = True
                continue
            ctrl = json.loads(mensaje["text"])
            recibidos.append(ctrl)
            if ctrl["tipo"] == "captura":
                ws.send_json({"tipo": "imagen", "id": ctrl["id"], "mime": "image/jpeg",
                              "dato": base64.b64encode(JPEG).decode()})
            if ctrl["tipo"] == "finTurno" and con_audio:
                break

    # Los archivos llegan como los pinta la web, sin campos de mas.
    adjuntos = next(c for c in recibidos if c["tipo"] == "adjuntos")
    assert adjuntos["lista"] == [{"tipo": "imagen", "titulo": "Llave", "url": "https://x.test/llave.jpg", "codigo": "LL-1"}]

    # Al cerrar, el dialogo queda en el historial del chat de esa persona.
    historial = memoria.cargar_conversacion(org.id)
    assert {"role": "user", "content": "Que es esto?"} in historial
    assert {"role": "assistant", "content": "Es una llave de paso."} in historial
    con_archivo = next(m for m in historial if m.get("adjuntos"))
    assert con_archivo["content"] == "[Enviado al chat: imagen de Llave]"
    # Y el gasto, a su nombre como lentes.
    assert {f["dispositivo"] for f in _consumo(org.id)} == {"lentes"}


def test_con_la_sesion_otra_pagina_no_puede_abrir_la_voz(monkeypatch):
    cliente, h, _, _ = _con_la_sesion(monkeypatch)
    with pytest.raises(WebSocketDisconnect) as fallo:
        with cliente.websocket_connect("/api/voz/vivo", headers={**h, "origin": "https://otro.neboaiconsulting.com"}):
            pass
    assert fallo.value.code == 4401
    # Desde Jarvis mismo (o la app, que no manda Origin) si.
    with cliente.websocket_connect("/api/voz/vivo", headers={**h, "origin": "http://testserver"}) as ws:
        assert ws.receive_json() == {"tipo": "listo"}
