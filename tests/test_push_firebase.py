"""La señal de Firebase al APK (backend/push_firebase.py): sin contenido, a los telefonos correctos."""

import base64
import json

import pytest

from backend import avisos, avisos_telefono, entrega, push_firebase

APP = {"project_info": {"project_id": "proyecto-x", "project_number": "123"},
       "client": [{"client_info": {"mobilesdk_app_id": "1:123:android:abc"}, "api_key": [{"current_key": "publica"}]}]}


def _b64(datos) -> str:
    return base64.b64encode(json.dumps(datos).encode()).decode()


class Respuesta:
    def __init__(self, status_code=200, datos=None):
        self.status_code, self._datos = status_code, datos or {}

    def json(self):
        return self._datos

    def raise_for_status(self):
        assert self.status_code == 200


@pytest.fixture
def google(monkeypatch):
    """Un Google de mentira: guarda lo que se le manda y contesta lo que diga `google["da"]`."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    monkeypatch.setenv("JARVIS_FIREBASE_APP", _b64(APP))
    monkeypatch.setenv("JARVIS_FIREBASE_CUENTA", _b64({"project_id": "proyecto-x", "client_email": "a@x",
                                                       "private_key": pem, "token_uri": "https://google/token"}))
    monkeypatch.setattr(push_firebase, "_acceso", ("", 0.0))
    estado = {"mandado": [], "permisos": 0, "da": Respuesta()}

    def post(url, **k):
        if url == "https://google/token":
            estado["permisos"] += 1
            return Respuesta(200, {"access_token": "permiso", "expires_in": 3600})
        estado["mandado"].append((url, k["json"]["message"]))
        return estado["da"]

    class Ya:   # el hilo, pero en el momento
        def __init__(self, target, args, **_):
            self.start = lambda: target(*args)

    monkeypatch.setattr(push_firebase.httpx, "post", post)
    monkeypatch.setattr(push_firebase.threading, "Thread", Ya)
    return estado


def telefono(usuario="u1", aparato="aparato-1", token="tok-1"):
    avisos_telefono.guardar_estado(usuario, aparato, {"avisos": True, "token_push": token})


def correo(usuario="u1", ref="c1"):
    avisos.crear(usuario, ref, "h1", "Ana <ana@x.com>", "Asunto secreto", "Resumen secreto")


def test_la_señal_va_sin_contenido_y_solo_a_su_dueño(google):
    telefono()
    telefono("u2", "aparato-2", "tok-2")
    correo()
    ((url, mensaje),) = google["mandado"]
    assert url.endswith("/projects/proyecto-x/messages:send")
    assert mensaje == {"token": "tok-1", "data": {"que": "avisos"},
                       "android": {"priority": "HIGH", "ttl": "43200s", "collapse_key": "avisos"}}


def test_el_permiso_de_google_se_reusa_y_un_aviso_repetido_no_manda_otra(google):
    telefono()
    correo()
    correo()
    correo(ref="c2")
    assert (len(google["mandado"]), google["permisos"]) == (2, 1)


def test_al_leerlo_se_avisa_sin_prisa_para_quitarlo(google):
    telefono()
    correo()
    (a,) = avisos_telefono.pendientes("u1")
    avisos.marcar_visto("u1", a["id"])
    assert [m["android"]["priority"] for _, m in google["mandado"]] == ["HIGH", "NORMAL"]


def test_la_prueba_y_las_entregas_tambien_la_mandan(google):
    telefono()
    entrega.prueba_telefono("u1")
    assert len(google["mandado"]) == 1


def test_con_los_avisos_apagados_se_borra_y_un_apk_viejo_no_toca_nada(google):
    telefono()
    avisos_telefono.guardar_estado("u1", "aparato-1", {"avisos": True})   # APK sin token_push
    assert push_firebase._tokens("u1") == ["tok-1"]
    telefono(token="")
    correo()
    assert google["mandado"] == []


def test_si_entra_otra_persona_en_el_telefono_pasa_a_ella(google):
    telefono()
    telefono("u2")
    correo()
    assert google["mandado"] == [] and push_firebase._tokens("u2") == ["tok-1"]


def test_un_token_que_google_ya_no_conoce_se_borra_y_otro_fallo_no(google):
    telefono()
    google["da"] = Respuesta(503)
    correo()
    assert push_firebase._tokens("u1") == ["tok-1"]
    google["da"] = Respuesta(404, {"error": {"details": [{"errorCode": "UNREGISTERED"}]}})
    correo(ref="c2")
    assert push_firebase._tokens("u1") == []


def test_los_datos_para_la_app_no_llevan_la_clave_secreta(google):
    assert push_firebase.para_la_app() == {"proyecto": "proyecto-x", "remitente": "123",
                                           "app": "1:123:android:abc", "clave": "publica"}


@pytest.mark.parametrize("valor", ["", "esto no es base64", _b64({"otra": "cosa"})])
def test_sin_configurar_o_mal_configurado_no_rompe_nada(google, monkeypatch, valor):
    telefono()
    monkeypatch.setenv("JARVIS_FIREBASE_APP", valor)
    monkeypatch.setenv("JARVIS_FIREBASE_CUENTA", valor)
    assert push_firebase.para_la_app() is None
    correo()
    assert google["mandado"] == [] and len(avisos_telefono.pendientes("u1")) == 1
