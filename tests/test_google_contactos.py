# tests/test_google_contactos.py
import httpx
import pytest
from fastapi.testclient import TestClient

from backend import gmail, google_contactos, herramientas, integraciones, whatsapp_agenda
from backend.main import app

PROPIOS_1 = {"connections": [
    {"names": [{"displayName": "Jefferson Pérez"}], "phoneNumbers": [{"value": "809-555-1234", "canonicalForm": "+18095551234"}],
     "emailAddresses": [{"value": "jefferson@ferre.com"}]},
    {"names": [{"displayName": "Lucas Marte"}], "emailAddresses": [{"value": "lucas@nebo.com"}]},
], "nextPageToken": "p2"}
PROPIOS_2 = {"connections": [{"names": [{"displayName": "Ana Ruiz"}], "phoneNumbers": [{"value": "829 555 0000"}]},
                             {"names": [{"displayName": ""}]}]}   # vacio: se descarta
OTROS = {"otherContacts": [
    {"emailAddresses": [{"value": "LUCAS@nebo.com"}]},                                   # repetido: fuera
    {"names": [{"displayName": "Proveedor Tubos"}], "emailAddresses": [{"value": "ventas@tubos.do"}]},
]}


@pytest.fixture
def google(monkeypatch):
    """People API simulada; devuelve la lista de pedidos que llegaron."""
    pedidos = []

    def responder(peticion: httpx.Request) -> httpx.Response:
        pedidos.append(peticion)
        ruta = peticion.url.path
        if ruta.endswith("/people/me/connections"):
            return httpx.Response(200, json=PROPIOS_2 if peticion.url.params.get("pageToken") == "p2" else PROPIOS_1)
        if ruta.endswith("/otherContacts"):
            return httpx.Response(200, json=OTROS)
        return httpx.Response(404)

    monkeypatch.setattr(google_contactos, "_cliente", httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "acceso")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER, gmail.CONTACTOS, gmail.OTROS_CONTACTOS})
    integraciones.guardar_gmail("u1", "carlos@gmail.com", "r1", "1")
    google_contactos.olvidar("u1")
    return pedidos


def test_descarga_propios_en_dos_paginas_y_otros_sin_repetir(google):
    contactos = google_contactos.de("u1")
    assert [c["nombre"] for c in contactos] == ["Jefferson Pérez", "Lucas Marte", "Ana Ruiz", "Proveedor Tubos"]
    assert contactos[0]["telefonos"] == ["+18095551234"] and contactos[-1]["otro"] is True


def test_queda_en_memoria(google):
    google_contactos.de("u1")
    antes = len(google)
    google_contactos.de("u1")
    assert len(google) == antes


def test_sin_otros_contactos_no_se_piden(google, monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.CONTACTOS})
    assert [c["nombre"] for c in google_contactos.de("u1")] == ["Jefferson Pérez", "Lucas Marte", "Ana Ruiz"]
    assert not any(p.url.path.endswith("/otherContacts") for p in google)


def test_sin_permiso_o_sin_google(google, monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    with pytest.raises(google_contactos.ErrorContactos) as error:
        google_contactos.de("u1")
    assert error.value.sin_permiso and "Agregar permisos" in str(error.value)
    with pytest.raises(google_contactos.ErrorContactos, match="No tienes Google conectado"):
        google_contactos.de("otra")


@pytest.mark.parametrize("status,cuerpo,marca", [
    (403, {"error": {"status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}}, "apagado"),
    (403, {"error": {"status": "PERMISSION_DENIED", "details": [{"reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}]}}, "sin_permiso"),
])
def test_errores_de_google(monkeypatch, status, cuerpo, marca):
    monkeypatch.setattr(google_contactos, "_cliente",
                        httpx.Client(transport=httpx.MockTransport(lambda p: httpx.Response(status, json=cuerpo))))
    with pytest.raises(google_contactos.ErrorContactos) as error:
        google_contactos.descargar("acceso", con_otros=False)
    assert getattr(error.value, marca)


def test_buscar_por_nombre_voz_correo_y_numero(google):
    nombres = lambda texto: [c["nombre"] for c in google_contactos.buscar("u1", texto)]   # noqa: E731
    assert nombres("lucas") == ["Lucas Marte"]
    assert nombres("Yeferson") == ["Jefferson Pérez"]          # como lo escribe el reconocimiento de voz
    assert nombres("tubos.do") == ["Proveedor Tubos"]
    assert nombres("5551234") == ["Jefferson Pérez"]
    assert nombres("nadie") == []


def test_para_el_correo_solo_los_que_tienen_correo(google):
    assert google_contactos.para_el_correo("u1", "an") == []   # Ana no tiene correo
    assert google_contactos.para_el_correo("u1", "lucas") == [{"nombre": "Lucas Marte", "correo": "lucas@nebo.com"}]


def test_herramienta_junta_google_y_la_agenda_del_telefono(google):
    whatsapp_agenda.guardar("u1", [{"nombre": "Lucas Taller", "numero": "8095550101"}])
    texto = herramientas._buscar_contacto("lucas", "u1")
    assert "Lucas Marte: correo lucas@nebo.com (Google)" in texto
    assert "Lucas Taller: tel +18095550101 (agenda del telefono)" in texto
    assert "Proveedor Tubos" in herramientas._buscar_contacto("tubos.do", "u1")
    assert "le escribiste por correo" in herramientas._buscar_contacto("tubos.do", "u1")


def test_herramienta_sin_permiso_lo_dice(monkeypatch):
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "acceso")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    integraciones.guardar_gmail("u1", "carlos@gmail.com", "r1", "1")
    google_contactos.olvidar("u1")
    texto = herramientas._buscar_contacto("lucas", "u1")
    assert "No encontre" in texto and "Agregar permisos" in texto
    whatsapp_agenda.guardar("u1", [{"nombre": "Lucas Taller", "numero": "8095550101"}])
    texto = herramientas._buscar_contacto("lucas", "u1")
    assert "Lucas Taller" in texto and "Agregar permisos" in texto   # el aviso va igual


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return cliente


def test_ruta_del_correo(admin, monkeypatch):
    monkeypatch.setattr(google_contactos, "para_el_correo",
                        lambda u, q: [{"nombre": "Lucas Marte", "correo": "lucas@nebo.com"}] if u == "admin" else [])
    assert admin.get("/api/apps/correo/contactos?q=l").json() == {"contactos": []}   # muy corto
    assert admin.get("/api/apps/correo/contactos?q=lu").json()["contactos"][0]["correo"] == "lucas@nebo.com"

    def falla(u, q):
        raise google_contactos.ErrorContactos(google_contactos.APAGADO, apagado=True)
    monkeypatch.setattr(google_contactos, "para_el_correo", falla)
    datos = admin.get("/api/apps/correo/contactos?q=lu").json()
    assert datos["contactos"] == [] and "People API" in datos["motivo"]
