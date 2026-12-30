# tests/test_integraciones_api.py
import pytest
from fastapi.testclient import TestClient

from backend import avisos, gmail, integraciones
from backend.main import app


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "secreto")
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return cliente


def test_catalogo(admin):
    apps = {a["app"]: a for a in admin.get("/api/integraciones").json()["apps"]}
    assert apps["gmail"]["estado"] == "sin_conectar" and "whatsapp" in apps


def test_conectar_redirige_a_google_con_el_estado_del_usuario(admin):
    r = admin.get("/integraciones/gmail/conectar", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"].startswith("https://accounts.google.com/")


def test_callback_sin_sesion_pero_con_estado_conecta(admin, monkeypatch):
    estado = gmail.crear_estado("admin")
    monkeypatch.setattr(integraciones, "conectar_gmail", lambda u, c: "ana@gmail.com" if u == "admin" else None)
    r = TestClient(app).get(f"/integraciones/gmail/callback?code=abc&state={estado}", follow_redirects=False)
    # Sin la sesion (la app de Android abre Google en Chrome): no se le manda a iniciar sesion.
    assert r.status_code == 200 and "Gmail conectado" in r.text and "volver a Jarvis" in r.text


def test_callback_en_el_navegador_de_esa_persona_vuelve_al_panel(admin, monkeypatch):
    estado = gmail.crear_estado("admin")
    monkeypatch.setattr(integraciones, "conectar_gmail", lambda u, c: "ana@gmail.com")
    r = admin.get(f"/integraciones/gmail/callback?code=abc&state={estado}", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/?integraciones=gmail"


def test_callback_con_la_sesion_de_otra_persona_no_la_mete_en_su_panel(admin, monkeypatch):
    estado = gmail.crear_estado("otra-persona")
    monkeypatch.setattr(integraciones, "conectar_gmail", lambda u, c: "ana@gmail.com")
    r = admin.get(f"/integraciones/gmail/callback?code=abc&state={estado}", follow_redirects=False)
    assert r.status_code == 200 and "Gmail conectado" in r.text


def test_callback_con_estado_falso_es_400():
    r = TestClient(app).get("/integraciones/gmail/callback?code=abc&state=falso", follow_redirects=False)
    assert r.status_code == 400


def test_callback_con_error_de_google_lo_explica(admin):
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(f"/integraciones/gmail/callback?error=access_denied&state={estado}")
    assert r.status_code == 400 and "no se conecto" in r.text.lower()


def test_reglas_ida_y_vuelta(admin):
    r = admin.put("/api/integraciones/gmail/reglas", json={"reglas": "pagos", "activo": True, "al_tocar": "abrir"})
    assert r.json()["al_tocar"] == "abrir" and "whatsapp" not in r.json()
    assert admin.get("/api/integraciones/gmail/reglas").json()["reglas"] == "pagos"
    assert admin.put("/api/integraciones/gmail/reglas", json={"reglas": "", "al_tocar": "x", "activo": True}).status_code == 400


def test_desconectar_revoca(admin, monkeypatch):
    revocados = []
    monkeypatch.setattr(gmail, "revocar", revocados.append)
    integraciones.guardar_gmail("admin", "ana@gmail.com", "r1", "1")
    assert admin.delete("/api/integraciones/gmail").json() == {"ok": True}
    assert revocados == ["r1"]


def test_avisos_solo_los_propios(admin):
    avisos.crear("admin", "m1", "h1", "Carlos", "A", "pide precio")
    avisos.crear("otro", "m2", "h2", "X", "B", "secreto")
    assert admin.get("/api/avisos/contador").json() == {"no_vistos": 1}
    (aviso,) = admin.get("/api/avisos?solo_no_vistos=1").json()["avisos"]
    assert aviso["resumen"] == "pide precio"
    otro = avisos.listar("otro")[0]["id"]
    assert admin.post(f"/api/avisos/{otro}/visto").status_code == 404
    assert admin.post(f"/api/avisos/{aviso['id']}/visto").json() == {"ok": True}


import hashlib
import hmac
import json

from backend import whatsapp_chats, zernio


@pytest.fixture
def con_zernio(admin, monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    monkeypatch.setenv("ZERNIO_WEBHOOK_SECRET", "secreto-w")
    monkeypatch.setattr(zernio, "asegurar_webhook", lambda url: "w1")
    monkeypatch.setattr(zernio, "perfil_de", lambda u, n: "p1")
    monkeypatch.setattr(zernio, "url_conexion", lambda perfil, retorno: f"https://meta/x?perfil={perfil}&r={retorno}")
    return admin


def test_conectar_whatsapp_lleva_a_zernio(con_zernio):
    r = con_zernio.get("/integraciones/whatsapp/conectar", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"].startswith("https://meta/x?perfil=p1")
    assert "estado=" in r.headers["location"]


def test_conectar_whatsapp_sin_zernio_es_503(admin, monkeypatch):
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    assert admin.get("/integraciones/whatsapp/conectar", follow_redirects=False).status_code == 503


def test_callback_whatsapp_guarda_la_cuenta(con_zernio):
    integraciones.iniciar_whatsapp("admin", "Admin")
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(
        f"/integraciones/whatsapp/callback?estado={estado}&connected=whatsapp&profileId=p1"
        "&accountId=acc-1&username=%2B18095551234", follow_redirects=False)
    assert r.status_code == 200 and "WhatsApp conectado" in r.text
    assert integraciones.usuario_de_cuenta("acc-1") == "admin"


def test_callback_whatsapp_con_otro_perfil_no_guarda(con_zernio):
    integraciones.iniciar_whatsapp("admin", "Admin")
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(f"/integraciones/whatsapp/callback?estado={estado}&connected=whatsapp"
                            "&profileId=p-ajeno&accountId=acc-1")
    assert r.status_code == 400 and integraciones.usuario_de_cuenta("acc-1") is None


def test_callback_whatsapp_con_error_lo_explica(con_zernio):
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(f"/integraciones/whatsapp/callback?estado={estado}"
                            "&error=whatsapp_number_already_connected&platform=whatsapp")
    assert r.status_code == 400 and "ya esta conectado" in r.text


def test_desconectar_whatsapp(con_zernio, monkeypatch):
    integraciones.iniciar_whatsapp("admin", "Admin")
    integraciones.guardar_whatsapp("admin", "acc-1", "x")
    borradas = []
    monkeypatch.setattr(zernio, "desconectar_cuenta", borradas.append)
    assert con_zernio.delete("/api/integraciones/whatsapp").json() == {"ok": True}
    assert borradas == ["acc-1"]


def _firmado(cuerpo: dict):
    datos = json.dumps(cuerpo).encode()
    return datos, {"x-zernio-signature": hmac.new(b"secreto-w", datos, hashlib.sha256).hexdigest(),
                   "content-type": "application/json"}


def test_webhook_firmado_se_procesa_una_vez(con_zernio, monkeypatch):
    recibidos = []
    monkeypatch.setattr(whatsapp_chats, "recibir", lambda ev: recibidos.append(ev["id"]) or "ok")
    datos, cabeceras = _firmado({"id": "ev-1", "event": "message.received"})
    sin_sesion = TestClient(app)
    assert sin_sesion.post("/integraciones/whatsapp/webhook", content=datos, headers=cabeceras).status_code == 200
    r = sin_sesion.post("/integraciones/whatsapp/webhook", content=datos, headers=cabeceras)
    assert r.json().get("repetido") and recibidos == ["ev-1"]


def test_webhook_sin_firma_es_401(con_zernio):
    r = TestClient(app).post("/integraciones/whatsapp/webhook", content=b'{"id":"x"}',
                             headers={"x-zernio-signature": "mala"})
    assert r.status_code == 401


def test_webhook_que_falla_se_puede_reintentar(con_zernio, monkeypatch):
    def falla(ev):
        raise RuntimeError("base caida")

    monkeypatch.setattr(whatsapp_chats, "recibir", falla)
    datos, cabeceras = _firmado({"id": "ev-2", "event": "message.received"})
    assert TestClient(app).post("/integraciones/whatsapp/webhook", content=datos, headers=cabeceras).status_code == 500
    assert not whatsapp_chats.ya_procesado("ev-2")   # la marca se borro


def test_ruta_al_tocar_un_aviso(admin):
    from backend import avisos

    avisos.crear("admin", "m1", "h1", "Ana <ana@x.com>", "Precio", "Pide precio")
    avisos.crear("u2", "m2", "h2", "Leo <leo@x.com>", "Pago", "Ya pagó")
    (mio,), (ajeno,) = avisos.listar("admin"), avisos.listar("u2")
    assert admin.get(f"/api/avisos/{mio['id']}/al-tocar").json()["hacer"] == "voz"
    assert admin.get(f"/api/avisos/{ajeno['id']}/al-tocar").status_code == 404


def test_reglas_por_la_ruta_nueva(admin):
    r = admin.put("/api/avisos/reglas", json={"reglas": "pagos", "whatsapp": "", "activo": True})
    assert r.json()["reglas"] == "pagos"
    assert admin.get("/api/avisos/reglas").json()["reglas"] == "pagos"


from backend import outlook


def test_conectar_outlook_lleva_a_microsoft(con_zernio, monkeypatch):
    pedidos = []
    monkeypatch.setattr(zernio, "url_conexion_microsoft",
                        lambda perfil, retorno: pedidos.append((perfil, retorno)) or "https://login.microsoftonline.com/x")
    r = con_zernio.get("/integraciones/outlook/conectar", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "https://login.microsoftonline.com/x"
    assert pedidos[0][0] == "p1" and "/integraciones/outlook/callback?estado=" in pedidos[0][1]


def test_conectar_outlook_sin_zernio_es_503(admin, monkeypatch):
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    assert admin.get("/integraciones/outlook/conectar", follow_redirects=False).status_code == 503


def test_callback_outlook_guarda_la_cuenta(con_zernio):
    integraciones.perfil_zernio("admin", "Admin")
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(
        f"/integraciones/outlook/callback?estado={estado}&connected=microsoft&profileId=p1"
        "&accountId=acc-o1&username=ana%40contoso.com", follow_redirects=False)
    assert r.status_code == 200 and "Outlook conectado" in r.text
    assert integraciones.cuenta_outlook("admin") == "acc-o1"
    assert integraciones.conexion("admin", "outlook")["cuenta"] == "ana@contoso.com"


def test_callback_outlook_con_otro_perfil_o_error_no_guarda(con_zernio):
    integraciones.perfil_zernio("admin", "Admin")
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(f"/integraciones/outlook/callback?estado={estado}&connected=microsoft"
                            "&profileId=p-ajeno&accountId=acc-o1")
    assert r.status_code == 400
    estado = gmail.crear_estado("admin")   # el estado es de un solo uso
    r = TestClient(app).get(f"/integraciones/outlook/callback?estado={estado}&error=access_denied")
    assert r.status_code == 400 and "administrador" in r.text
    assert integraciones.usuario_de_outlook("acc-o1") is None


def test_desconectar_outlook(con_zernio, monkeypatch):
    integraciones.guardar_outlook("admin", "acc-o1", "a@x.com")
    borradas = []
    monkeypatch.setattr(zernio, "desconectar_cuenta", borradas.append)
    assert con_zernio.delete("/api/integraciones/outlook").json() == {"ok": True}
    assert borradas == ["acc-o1"] and integraciones.cuenta_outlook("admin") is None


def test_horario_por_api(con_zernio):
    assert con_zernio.get("/api/integraciones/outlook/horario").json()["inicio"] == "08:00"
    r = con_zernio.put("/api/integraciones/outlook/horario",
                       json={"inicio": "09:00", "fin": "17:00", "dias": [1, 2, 3], "zona": "America/Santo_Domingo"})
    assert r.status_code == 200 and r.json()["dias"] == [1, 2, 3]
    r = con_zernio.put("/api/integraciones/outlook/horario", json={"inicio": "18:00", "fin": "08:00", "dias": [1]})
    assert r.status_code == 400 and r.json()["error"]


def test_webhook_de_outlook_anota_para_revisar(con_zernio):
    integraciones.guardar_outlook("admin", "acc-o1", "a@x.com")
    outlook._por_revisar.clear()
    datos, cabeceras = _firmado({"id": "ev-ol-1", "event": "message.received",
                                 "account": {"accountId": "acc-o1", "platform": "microsoft"}})
    r = TestClient(app).post("/integraciones/whatsapp/webhook", content=datos, headers=cabeceras)
    assert r.status_code == 200 and "admin" in outlook._por_revisar


# --- WhatsApp por Evolution ---

from backend import evolution_wa  # noqa: E402


@pytest.fixture
def con_evolution(admin, monkeypatch):
    monkeypatch.setenv("EVOLUTION_URL", "https://evo")
    monkeypatch.setenv("EVOLUTION_API_KEY", "k")
    whatsapp_chats._qr.clear()
    return admin


def test_vincular_devuelve_el_qr(con_evolution, monkeypatch):
    monkeypatch.setattr(evolution_wa, "estado", lambda inst: None)
    monkeypatch.setattr(evolution_wa, "crear", lambda inst, url, numero="": {"qr": "data:image/png;base64,QQ", "codigo": None})
    r = con_evolution.post("/api/integraciones/whatsapp/vincular", json={})
    assert r.status_code == 200 and r.json() == {"estado": "esperando", "qr": "data:image/png;base64,QQ", "codigo": None}


def test_vincular_con_numero_malo_es_400(con_evolution):
    r = con_evolution.post("/api/integraciones/whatsapp/vincular", json={"numero": "123"})
    assert r.status_code == 400 and r.json()["error"]


def test_sondear_el_vinculo(con_evolution, monkeypatch):
    assert con_evolution.get("/api/integraciones/whatsapp/vincular").json() == {"estado": "sin_conectar"}
    integraciones.preparar_evolution("admin")
    monkeypatch.setattr(evolution_wa, "estado", lambda inst: "open")
    monkeypatch.setattr(evolution_wa, "numero", lambda inst: "18095551234")
    assert con_evolution.get("/api/integraciones/whatsapp/vincular").json()["estado"] == "conectado"


def test_desconectar_borra_la_instancia(con_evolution, monkeypatch):
    integraciones.preparar_evolution("admin")
    integraciones.conectar_evolution("admin", "18095551234")
    borradas = []
    monkeypatch.setattr(evolution_wa, "borrar", borradas.append)
    assert con_evolution.delete("/api/integraciones/whatsapp").json() == {"ok": True}
    assert borradas == ["jarvis-admin"]


def test_webhook_de_evolution_sin_sesion(con_evolution, monkeypatch):
    fila = integraciones.preparar_evolution("admin")
    vistos = []
    monkeypatch.setattr(whatsapp_chats, "recibir_evolution", lambda ev, clave: vistos.append((ev["event"], clave)) or "qr")
    sin_sesion = TestClient(app)
    r = sin_sesion.post(f"/integraciones/whatsapp/evolution?clave={fila['clave']}", json={"event": "qrcode.updated"})
    assert r.status_code == 200 and vistos == [("qrcode.updated", fila["clave"])]


def test_webhook_de_evolution_con_clave_mala_es_401(con_evolution):
    r = TestClient(app).post("/integraciones/whatsapp/evolution?clave=mala", json={"event": "x"})
    assert r.status_code == 401
