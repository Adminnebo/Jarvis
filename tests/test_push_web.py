"""Notificaciones Web Push (push_web.py, /api/push): suscribir, borrar con 404/410, que
entrega.py y los avisos de WhatsApp las disparen, y apagado sin claves."""

import base64
import json

import pytest
import requests
from fastapi.testclient import TestClient

from backend import avisos, entrega, push_web
from backend.main import app

APPLE = "https://web.push.apple.com/QGz1aBcD"
GOOGLE = "https://fcm.googleapis.com/fcm/send/abc:def"


def _claves_de_navegador() -> dict:
    """Las claves que daria un navegador (p256dh + auth), hechas aqui."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    privada = ec.generate_private_key(ec.SECP256R1())
    p256dh = privada.public_key().public_bytes(serialization.Encoding.X962,
                                               serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    return {"p256dh": b64(p256dh), "auth": b64(b"0123456789abcdef")}


def _sub(endpoint=APPLE) -> dict:
    return {"endpoint": endpoint, "keys": _claves_de_navegador()}


@pytest.fixture
def con_claves(monkeypatch):
    publica, privada = push_web.generar_claves()
    monkeypatch.setenv("JARVIS_VAPID_PUBLICA", publica)
    monkeypatch.setenv("JARVIS_VAPID_PRIVADA", privada)
    return publica


@pytest.fixture
def falso(monkeypatch):
    """Un servicio de push falso: guarda lo que se le manda; codigos[endpoint] = respuesta."""
    class Falso:
        enviados: list = []
        codigos: dict = {}

        def enviar(self, sub, cuerpo, urgente):
            codigo = self.codigos.get(sub["endpoint"], 201)
            if codigo > 202:
                from pywebpush import WebPushException

                raise WebPushException("rechazado", response=type("R", (), {"status_code": codigo, "text": ""})())
            self.enviados.append((sub["endpoint"], json.loads(cuerpo), urgente))

    f = Falso()
    f.enviados, f.codigos = [], {}
    monkeypatch.setattr(push_web, "_enviar", f.enviar)
    # Sin hilos en las pruebas: el push sale en el momento.
    monkeypatch.setattr(push_web, "_despachar", push_web._mandar_seguro)
    return f


def test_sin_claves_esta_apagado(falso):
    assert push_web.configurado() is False
    push_web.suscribir("u1", _sub())
    assert push_web.mandar("u1", {"titulo": "x"}) == 0
    entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r1")
    assert falso.enviados == []


def test_suscribir_valida_el_servicio_y_las_claves(con_claves):
    for mala in ({"endpoint": "http://web.push.apple.com/x", "keys": _claves_de_navegador()},
                 {"endpoint": "https://127.0.0.1/x", "keys": _claves_de_navegador()},
                 {"endpoint": "https://evil.com/push.apple.com", "keys": _claves_de_navegador()},
                 {"endpoint": "https://push.apple.com.evil.com/x", "keys": _claves_de_navegador()},
                 {"endpoint": APPLE, "keys": {}}, None):
        with pytest.raises(push_web.ErrorSuscripcion):
            push_web.suscribir("u1", mala)
    push_web.suscribir("u1", _sub(APPLE))
    push_web.suscribir("u1", _sub(GOOGLE))
    push_web.suscribir("u1", _sub(APPLE))            # el mismo navegador otra vez: no se repite
    assert sorted(s["endpoint"] for s in push_web.listar("u1")) == sorted([APPLE, GOOGLE])
    push_web.suscribir("u2", _sub(APPLE))            # mismo navegador, otra cuenta: pasa a u2
    assert [s["endpoint"] for s in push_web.listar("u1")] == [GOOGLE]
    assert push_web.borrar("u1", APPLE) is False     # ya no es suyo
    assert push_web.borrar("u2", APPLE) is True and push_web.listar("u2") == []


def test_tope_de_navegadores_por_persona(con_claves):
    for i in range(push_web.MAX_POR_PERSONA + 3):
        push_web.suscribir("u1", _sub(f"{GOOGLE}{i}"))
    assert len(push_web.listar("u1")) == push_web.MAX_POR_PERSONA


def test_404_y_410_borran_la_suscripcion_y_otros_errores_no(con_claves, falso):
    push_web.suscribir("u1", _sub(APPLE))
    push_web.suscribir("u1", _sub(GOOGLE))
    push_web.suscribir("u1", _sub(GOOGLE + "x"))
    falso.codigos = {APPLE: 410, GOOGLE: 404, GOOGLE + "x": 500}
    assert push_web.mandar("u1", {"titulo": "Hola"}) == 0
    (queda,) = push_web.listar("u1")
    assert queda["endpoint"] == GOOGLE + "x" and queda["fallos"] == 1


def test_entregar_con_telefono_manda_el_push(con_claves, falso):
    push_web.suscribir("u1", _sub())
    push_web.suscribir("u2", _sub(GOOGLE))
    id1 = entrega.entregar("u1", "al_dia", "Al día", "Tres prioridades", ref="r1")
    id2 = entrega.entregar("u1", "recordatorio", "Llamar a Ana", "a las 3", ref="r2",
                           enlace="/#recordatorios", urgente=True)
    assert entrega.entregar("u1", "al_dia", "Al día", "otra vez", ref="r1") is None   # repetida: nada
    assert [(e, c["id"], c["titulo"], c["url"], u) for e, c, u in falso.enviados] == [
        (APPLE, id1, "Al día", "/#aldia", False),
        (APPLE, id2, "Llamar a Ana", "/#recordatorios", True)]
    assert falso.enviados[0][1]["texto"] == "Tres prioridades"


def test_sin_canal_telefono_no_hay_push(con_claves, falso):
    push_web.suscribir("u1", _sub())
    entrega.guardar_canales("u1", telefono=False)
    entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r1")
    assert falso.enviados == []


def test_aviso_de_whatsapp_y_de_correo_mandan_el_push(con_claves, falso):
    push_web.suscribir("u1", _sub())
    assert avisos.crear("u1", "m1", "18095551234@s.whatsapp.net", "Ana (+18095551234)", "WhatsApp de Ana",
                        "Pide la cotización", app="whatsapp")
    assert not avisos.crear("u1", "m1", "18095551234@s.whatsapp.net", "Ana (+18095551234)", "x", "x", app="whatsapp")   # repetido: nada
    avisos.crear("u1", "c1", "hilo", "Banco", "Pago", "Llegó un pago")   # correo
    (_, carga, _), (_, correo, _) = falso.enviados
    assert correo["titulo"] == "📧 Banco" and correo["url"] == f"/?aviso={correo['id']}#correo"
    entrega.guardar_canales("u1", telefono=False)
    avisos.crear("u1", "c2", "hilo", "Banco", "Pago", "Llegó otro pago")
    assert len(falso.enviados) == 2   # el correo respeta el canal del telefono
    assert carga["titulo"] == "Ana" and carga["texto"] == "Pide la cotización"
    assert carga["url"] == f"/?aviso={carga['id']}#whatsapp"
    assert carga["id"] == next(a["id"] for a in avisos.listar("u1") if a["app"] == "whatsapp")


def test_envio_real_cifrado_contra_un_servicio_falso(con_claves, monkeypatch):
    """Con pywebpush de verdad (cifrado y firma VAPID) y requests.post cambiado: 201 sale, 410 borra."""
    pedidos = []

    class Respuesta:
        def __init__(self, codigo):
            self.status_code, self.text, self.reason, self.headers = codigo, "", "", {}

    def post(url, timeout=None, data=None, headers=None, **k):
        pedidos.append((url, headers))
        return Respuesta(410 if "viejo" in url else 201)

    monkeypatch.setattr(requests, "post", post)
    push_web.suscribir("u1", _sub(APPLE))
    push_web.suscribir("u1", _sub(GOOGLE + "viejo"))
    assert push_web.mandar("u1", {"titulo": "Hola", "texto": "x"}, urgente=True) == 1
    assert [s["endpoint"] for s in push_web.listar("u1")] == [APPLE]
    cabeceras = {k.lower(): v for k, v in dict(pedidos[0][1]).items()}
    assert cabeceras["urgency"] == "high" and cabeceras["content-encoding"] == "aes128gcm"
    assert cabeceras["authorization"].startswith("vapid t=")
    assert con_claves in cabeceras["authorization"]   # la clave publica va en la firma


# ---------------------------------------------------------------- rutas

def _entrar(monkeypatch) -> TestClient:
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    assert c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False).status_code in (302, 303)
    return c


def test_rutas_sin_claves(monkeypatch):
    c = _entrar(monkeypatch)
    assert c.get("/api/push/config").json() == {"disponible": False, "clave_publica": None}
    assert c.post("/api/push/suscribir", json={"suscripcion": _sub()}).status_code == 503


def test_rutas_suscribir_estado_probar_y_borrar(con_claves, falso, monkeypatch):
    c = _entrar(monkeypatch)
    assert c.get("/api/push/config").json() == {"disponible": True, "clave_publica": con_claves}
    assert c.post("/api/push/suscribir", json={"suscripcion": {"endpoint": "https://x.com/a"}}).status_code == 400
    assert c.post("/api/push/suscribir", json={"suscripcion": _sub()}).json() == {"ok": True}
    assert c.post("/api/push/estado", json={"endpoint": APPLE}).json() == {"suscrito": True}
    assert c.post("/api/push/probar").json() == {"ok": True, "enviados": 1}
    assert falso.enviados[0][1]["tag"] == "prueba"
    assert c.post("/api/push/borrar", json={"endpoint": APPLE}).json() == {"ok": True}
    assert c.post("/api/push/estado", json={"endpoint": APPLE}).json() == {"suscrito": False}


def test_service_worker_sin_sesion_y_api_con_sesion(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    r = c.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert "addEventListener(\"push\"" in r.text
    assert c.get("/api/push/config", follow_redirects=False).status_code in (401, 303, 307)


def test_generar_claves_da_el_formato_del_navegador():
    publica, privada = push_web.generar_claves()
    relleno = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    assert len(base64.urlsafe_b64decode(relleno(publica))) == 65
    assert len(base64.urlsafe_b64decode(relleno(privada))) == 32
