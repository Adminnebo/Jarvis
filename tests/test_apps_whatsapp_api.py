"""Rutas de la vista de WhatsApp (/apps/whatsapp y /api/apps/whatsapp/...)."""

import asyncio
import base64
import json

import pytest
from fastapi.testclient import TestClient

from backend import apps_whatsapp, avisos, avisos_telefono, evolution_wa, integraciones, rutas_apps_whatsapp
from backend.main import app

JID = "18097778888@s.whatsapp.net"


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    monkeypatch.setenv("EVOLUTION_URL", "https://evo")
    monkeypatch.setenv("EVOLUTION_API_KEY", "k")
    monkeypatch.setattr(evolution_wa, "asegurar_eventos", lambda inst, url: None)
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return c


@pytest.fixture
def conectado(cliente):
    integraciones.preparar_evolution("admin")
    integraciones.conectar_evolution("admin", "18095551234")
    return cliente


def test_la_pagina(cliente):
    r = cliente.get("/apps/whatsapp")
    assert r.status_code == 200 and "whatsapp.js" in r.text


def test_sin_sesion_no_entra(cliente):
    r = TestClient(app).get("/api/apps/whatsapp/chats", follow_redirects=False)
    assert r.status_code in (401, 302, 303, 307) and "chats" not in r.text


def test_sin_whatsapp_vinculado_es_409(cliente):
    r = cliente.get("/api/apps/whatsapp/chats")
    assert r.status_code == 409 and r.json()["vincular"] is True


def test_estado(conectado):
    assert conectado.get("/api/apps/whatsapp/estado").json() == {"conectado": True, "cuenta": "+1 809-555-1234"}


def test_chats(conectado, monkeypatch):
    monkeypatch.setattr(evolution_wa, "chats", lambda inst, limite=50: [{"id": JID, "nombre": "Pedro"}])
    assert conectado.get("/api/apps/whatsapp/chats").json() == {"chats": [{"id": JID, "nombre": "Pedro"}]}


def test_mensajes_con_pagina(conectado, monkeypatch):
    pedidos = []
    monkeypatch.setattr(evolution_wa, "mensajes", lambda inst, jid, limite=30, pagina=1:
                        pedidos.append((inst, jid, pagina)) or [{"id": "m1"}])
    r = conectado.get(f"/api/apps/whatsapp/chats/{JID}/mensajes?pagina=2")
    assert r.json() == {"mensajes": [{"id": "m1"}], "jid": JID} and pedidos == [("jarvis-admin", JID, 2)]
    nuevo = conectado.get("/api/apps/whatsapp/chats/8097778888/mensajes").json()
    assert nuevo["jid"] == JID


def test_grupo_es_400(conectado):
    assert conectado.get("/api/apps/whatsapp/chats/1203@g.us/mensajes").status_code == 400


def test_numero_nuevo_se_vuelve_jid(conectado, monkeypatch):
    enviados = []
    monkeypatch.setattr(evolution_wa, "enviar", lambda inst, jid, texto, cita=None:
                        enviados.append((jid, texto, cita)) or "nuevo")
    r = conectado.post("/api/apps/whatsapp/chats/8097778888/mensajes", json={"texto": "hola"})
    assert r.json() == {"id": "nuevo", "jid": JID} and enviados == [(JID, "hola", None)]


def test_enviar_texto_con_cita_y_vacio(conectado, monkeypatch):
    enviados = []
    monkeypatch.setattr(evolution_wa, "enviar", lambda inst, jid, texto, cita=None: enviados.append(cita) or "x")
    conectado.post(f"/api/apps/whatsapp/chats/{JID}/mensajes", json={"texto": "si", "cita": {"id": "m0", "texto": "va?"}})
    assert enviados == [{"id": "m0", "texto": "va?"}]
    assert conectado.post(f"/api/apps/whatsapp/chats/{JID}/mensajes", json={"texto": "  "}).status_code == 400


def test_si_evolution_falla_es_502(conectado, monkeypatch):
    def falla(*a, **k):
        raise evolution_wa.ErrorEvolution("caido", 500)

    monkeypatch.setattr(evolution_wa, "enviar", falla)
    r = conectado.post(f"/api/apps/whatsapp/chats/{JID}/mensajes", json={"texto": "hola"})
    assert r.status_code == 502 and "caido" in r.json()["error"]


def test_enviar_archivo(conectado, monkeypatch):
    enviados = []
    monkeypatch.setattr(evolution_wa, "enviar_archivo", lambda inst, jid, mime, nombre, b64, pie="", cita=None:
                        enviados.append((mime, nombre, base64.b64decode(b64), pie, cita)) or "f1")
    r = conectado.post(f"/api/apps/whatsapp/chats/{JID}/archivo",
                       files={"archivo": ("factura.pdf", b"%PDF-1", "application/pdf")},
                       data={"pie": "la factura", "cita": json.dumps({"id": "m0", "texto": "x"})})
    assert r.json()["id"] == "f1"
    assert enviados == [("application/pdf", "factura.pdf", b"%PDF-1", "la factura", {"id": "m0", "texto": "x"})]


def test_archivo_muy_grande(conectado, monkeypatch):
    monkeypatch.setattr(rutas_apps_whatsapp, "MAX_ARCHIVO", 10)
    r = conectado.post(f"/api/apps/whatsapp/chats/{JID}/archivo",
                       files={"archivo": ("a.bin", b"x" * 11, "application/octet-stream")})
    assert r.status_code == 413


def test_enviar_nota(conectado, monkeypatch):
    enviadas = []
    monkeypatch.setattr(evolution_wa, "enviar_nota", lambda inst, jid, b64, cita=None:
                        enviadas.append(base64.b64decode(b64)) or "n1")
    r = conectado.post(f"/api/apps/whatsapp/chats/{JID}/nota", files={"audio": ("nota.webm", b"OPUS", "audio/webm")})
    assert r.json()["id"] == "n1" and enviadas == [b"OPUS"]


def test_marcar_leido(conectado, monkeypatch):
    marcados = []
    monkeypatch.setattr(evolution_wa, "marcar_leido", lambda inst, jid, ids: marcados.append((jid, ids)))
    assert conectado.post(f"/api/apps/whatsapp/chats/{JID}/leido", json={"ids": ["a", "b"]}).json() == {"ok": True}
    assert marcados == [(JID, ["a", "b"])]


def test_marcar_leido_quita_los_avisos_del_telefono(conectado, monkeypatch):
    monkeypatch.setattr(evolution_wa, "marcar_leido", lambda inst, jid, ids: None)
    avisos.crear("admin", "m1", JID, "Pedro", "WhatsApp de Pedro", "reclama", False, app="whatsapp")
    assert len(avisos_telefono.pendientes("admin")) == 1
    conectado.post(f"/api/apps/whatsapp/chats/{JID}/leido", json={"ids": ["m1"]})
    assert avisos_telefono.pendientes("admin") == []


def test_archivo_de_un_mensaje(conectado, monkeypatch):
    monkeypatch.setattr(evolution_wa, "archivo", lambda inst, id_: {
        "mime": "image/jpeg", "nombre": "foto.jpg", "base64": base64.b64encode(b"JPEG").decode()})
    r = conectado.get("/api/apps/whatsapp/archivo/m1")
    assert r.status_code == 200 and r.content == b"JPEG" and r.headers["content-type"] == "image/jpeg"
    assert "private" in r.headers["cache-control"]


def test_foto(conectado, monkeypatch):
    monkeypatch.setattr(apps_whatsapp, "foto", lambda inst, jid: "https://pps/x.jpg" if jid == JID else None)
    r = conectado.get(f"/api/apps/whatsapp/foto/{JID}", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "https://pps/x.jpg"
    assert conectado.get("/api/apps/whatsapp/foto/otro@s.whatsapp.net").status_code == 404


def test_flujo_de_eventos():
    class Peticion:
        def __init__(self):
            self.vueltas = 0

        async def is_disconnected(self):
            self.vueltas += 1
            return self.vueltas > 2

    async def prueba():
        flujo = rutas_apps_whatsapp.flujo("u1", Peticion(), latido=0.05)
        assert (await flujo.__anext__()).startswith("retry:")
        apps_whatsapp.publicar("u1", {"tipo": "mensaje", "mensaje": {"id": "m1"}})
        assert json.loads((await flujo.__anext__()).removeprefix("data: ")) == {"tipo": "mensaje", "mensaje": {"id": "m1"}}
        assert (await flujo.__anext__()).startswith(":")   # latido
        with pytest.raises(StopAsyncIteration):
            await flujo.__anext__()
        assert not apps_whatsapp._suscritos.get("u1")

    asyncio.run(prueba())


# --- agenda del telefono (la manda la app de Android) ---

def test_la_agenda_pone_sus_nombres_y_marca_a_los_demas(conectado, monkeypatch):
    monkeypatch.setattr(evolution_wa, "chats", lambda inst, limite=50: [
        {"id": "5@lid", "nombre": "Jh Tulio Cénen Nuñez", "telefono": "18098892024"},
        {"id": JID, "nombre": "Pedro", "telefono": "18097778888"}])
    sin = conectado.get("/api/apps/whatsapp/chats").json()["chats"]
    assert [c["nombre"] for c in sin] == ["Jh Tulio Cénen Nuñez", "Pedro"] and not any(c.get("propio") for c in sin)

    r = conectado.post("/api/apps/whatsapp/agenda", json={"contactos": [
        {"nombre": "Tulio JH", "numero": "809-889-2024"},
        {"nombre": "Mamá", "numero": "829 555 0000", "normalizado": "+18295550000"},
        {"nombre": "Sin numero"}, {"nombre": "", "numero": "8095550001"}]})
    assert r.json()["guardados"] == 2 and r.json()["contactos"] == 2

    chats = conectado.get("/api/apps/whatsapp/chats").json()["chats"]
    tulio, pedro = chats
    assert (tulio["nombre"], tulio["agenda"], tulio["nombre_whatsapp"]) == ("Tulio JH", True, "Jh Tulio Cénen Nuñez")
    assert (pedro["nombre"], pedro["propio"]) == ("Pedro", True)

    assert conectado.delete("/api/apps/whatsapp/agenda").json() == {"ok": True}
    assert conectado.get("/api/apps/whatsapp/agenda").json()["contactos"] == 0
    assert conectado.get("/api/apps/whatsapp/chats").json()["chats"][0]["nombre"] == "Jh Tulio Cénen Nuñez"


def test_una_agenda_vacia_no_borra_la_que_habia(conectado):
    conectado.post("/api/apps/whatsapp/agenda", json={"contactos": [{"nombre": "Ana", "numero": "8095550002"}]})
    assert conectado.post("/api/apps/whatsapp/agenda", json={"contactos": []}).status_code == 400
    assert conectado.get("/api/apps/whatsapp/agenda").json()["contactos"] == 1


def test_renombrar_un_contacto(conectado, monkeypatch):
    monkeypatch.setattr(evolution_wa, "chats", lambda inst, limite=50: [{"id": JID, "nombre": "Pedro", "telefono": "18095550002"}])
    r = conectado.post(f"/api/apps/whatsapp/chats/{JID}/nombre", json={"nombre": "Pedro del taller", "telefono": "18095550002"})
    assert r.json() == {"ok": True, "nombre": "Pedro del taller", "clave": "18095550002"}
    chat = conectado.get("/api/apps/whatsapp/chats").json()["chats"][0]
    assert (chat["nombre"], chat["a_mano"], chat["nombre_whatsapp"], chat["propio"]) == ("Pedro del taller", True, "Pedro", False)
    conectado.post(f"/api/apps/whatsapp/chats/{JID}/nombre", json={"nombre": "", "telefono": "18095550002"})
    assert conectado.get("/api/apps/whatsapp/chats").json()["chats"][0]["nombre"] == "Pedro"


def test_leer_un_archivo_desde_la_vista_y_verlo_al_volver(conectado, monkeypatch):
    from types import SimpleNamespace

    from backend import whatsapp_medios

    monkeypatch.setattr(evolution_wa, "archivo", lambda inst, id_: {
        "mime": "audio/ogg", "nombre": None, "base64": base64.b64encode(b"OGG" * 100).decode()})
    llamadas = []
    transcripciones = SimpleNamespace(create=lambda **kw: llamadas.append(kw) or SimpleNamespace(
        text="Paso a buscarlo manana", usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 300, "output_tokens": 10})))
    monkeypatch.setattr(whatsapp_medios.cerebro, "cliente", lambda: SimpleNamespace(
        audio=SimpleNamespace(transcriptions=transcripciones)))
    nota = {"id": "n1", "jid": JID, "entrante": True, "tipo": "nota", "texto": "", "momento": 1,
            "archivo": {"mime": "audio/ogg", "segundos": 4}}
    monkeypatch.setattr(evolution_wa, "mensajes", lambda *a, **k: [dict(nota)])

    assert conectado.get(f"/api/apps/whatsapp/chats/{JID}/mensajes").json()["mensajes"][0]["lectura"] is None
    assert llamadas == []   # abrir el chat no lee nada (solo el boton)
    r = conectado.post("/api/apps/whatsapp/archivo/n1/leer", json={"tipo": "nota", "mime": "audio/ogg", "segundos": 4})
    assert r.json() == {"texto": "Paso a buscarlo manana"}
    assert conectado.get(f"/api/apps/whatsapp/chats/{JID}/mensajes").json()["mensajes"][0]["lectura"] == "Paso a buscarlo manana"
    assert len(llamadas) == 1


def test_leer_un_video_no_se_hace(conectado):
    r = conectado.post("/api/apps/whatsapp/archivo/v1/leer", json={"tipo": "video"})
    assert r.status_code == 422 and "No lo leo" in r.json()["error"]
