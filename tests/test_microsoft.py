"""Outlook con la app propia de Microsoft (Graph): conectar, correo y avisos."""

import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import avisos, correo, dispositivos, gmail, integraciones, microsoft, outlook

CONV = "AAQkAGI2TG93AAA" + "x" * 100 + "="   # los de Graph son largos
M1 = {"id": "m1", "conversationId": CONV, "subject": "Pedido", "receivedDateTime": "2026-12-15T10:00:00Z",
      "from": {"emailAddress": {"name": "Luis", "address": "luis@x.com"}},
      "toRecipients": [{"emailAddress": {"address": "ana@contoso.com"}}],
      "bodyPreview": "Quiero 10", "uniqueBody": {"contentType": "text", "content": "Quiero 10"}}
M2 = {"id": "m2", "conversationId": CONV, "subject": "RE: Pedido", "receivedDateTime": "2026-12-15T11:00:00Z",
      "from": {"emailAddress": {"address": "ana@contoso.com"}},
      "toRecipients": [{"emailAddress": {"address": "luis@x.com"}}],
      "bodyPreview": "Van", "uniqueBody": {"contentType": "html", "content": "<p>Van&nbsp;<b>ya</b></p>"}}


@pytest.fixture
def graph(monkeypatch):
    """Microsoft de mentira: anota cada pedido y contesta lo que diga `estado`."""
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_ID", "cid")
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_SECRET", "csec")
    estado = {"pedidos": [], "refresh": 0, "scope": "Mail.Read Mail.Send User.Read openid email",
              "mensajes": [M2, M1], "nuevos": [], "revocado": False}

    def manejar(r: httpx.Request) -> httpx.Response:
        cuerpo = r.content.decode() if r.content else ""
        estado["pedidos"].append((r.method, r.url.path, dict(r.url.params), cuerpo))
        if r.url.path.endswith("/token"):
            datos = parse_qs(cuerpo)
            if estado["revocado"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            if datos["grant_type"] == ["refresh_token"]:
                estado["refresh"] += 1
            return httpx.Response(200, json={"access_token": f"at{estado['refresh']}",
                                             "refresh_token": f"rt{estado['refresh']}",
                                             "expires_in": 3600, "scope": estado["scope"]})
        if r.url.path == "/v1.0/me":
            return httpx.Response(200, json={"mail": None, "userPrincipalName": "ana@contoso.com"})
        if r.url.path == "/v1.0/me/messages" and "$filter" in r.url.params:
            return httpx.Response(200, json={"value": estado["mensajes"]})
        if r.url.path in ("/v1.0/me/messages", "/v1.0/me/mailFolders/inbox/messages"):
            lista = estado["nuevos"] if "$filter" in r.url.params else estado["mensajes"]
            return httpx.Response(200, json={"value": lista})
        if r.method == "POST":
            return httpx.Response(202)
        return httpx.Response(404, json={"error": {"message": "no"}})

    cliente = httpx.Client(transport=httpx.MockTransport(manejar))
    monkeypatch.setattr(microsoft, "_http", lambda: cliente)
    outlook._tokens.clear()
    outlook._permisos.clear()
    return estado


@pytest.fixture
def conectado(graph):
    assert outlook.conectar_microsoft("u1", "codigo") == "ana@contoso.com"
    return graph


def _post(graph, fin):
    return [p for p in graph["pedidos"] if p[0] == "POST" and p[1].endswith(fin)]


def test_url_pide_correo_y_vuelve_a_jarvis(graph):
    url = urlparse(microsoft.url_de_autorizacion("estado-firmado"))
    q = parse_qs(url.query)
    assert url.netloc == "login.microsoftonline.com" and "/common/" in url.path
    assert set(q["scope"][0].split()) >= {"offline_access", "Mail.Read", "Mail.Send"}
    assert q["redirect_uri"] == ["https://asistente.neboaiconsulting.com/integraciones/microsoft/callback"]
    assert q["state"] == ["estado-firmado"]


def test_sin_permiso_de_enviar_no_conecta(graph):
    graph["scope"] = "Mail.Read User.Read"
    with pytest.raises(microsoft.ErrorMicrosoft, match="leer y enviar"):
        outlook.conectar_microsoft("u1", "codigo")
    assert integraciones.conexion("u1", "outlook") is None


def test_conectar_guarda_la_cuenta_y_la_tarjeta_lo_dice(conectado):
    fila = integraciones.conexion("u1", "outlook")
    assert fila["cuenta"] == "ana@contoso.com" and fila["token"] == "rt0" and fila["estado"] == "conectado"
    assert outlook.conectado("u1") and integraciones.cuenta_outlook("u1") is None   # sin Zernio
    tarjeta = next(a for a in integraciones.catalogo("u1") if a["app"] == "outlook")
    assert tarjeta["estado"] == "conectado" and tarjeta["calendario"] is False
    # sin Mail.ReadWrite falta ordenar: la tarjeta muestra "Agregar permisos"
    assert tarjeta["permisos"] == [{"clave": "correo", "nombre": "Correo: leer, enviar y ordenar", "concedido": False}]
    assert "Microsoft 365" in tarjeta["descripcion"] and "Teams" not in tarjeta["descripcion"]


def test_con_permiso_de_ordenar_la_tarjeta_queda_completa(graph):
    graph["scope"] = "Mail.Read Mail.ReadWrite Mail.Send User.Read openid email"
    outlook.conectar_microsoft("u1", "codigo")
    tarjeta = next(a for a in integraciones.catalogo("u1") if a["app"] == "outlook")
    assert tarjeta["permisos"] == [{"clave": "correo", "nombre": "Correo: leer, enviar y ordenar", "concedido": True}]
    assert outlook.puede_ordenar("u1") and outlook.via("u1") == "graph"


def test_url_pide_ordenar(graph):
    q = parse_qs(urlparse(microsoft.url_de_autorizacion("e")).query)
    assert "Mail.ReadWrite" in q["scope"][0].split()


def test_renovar_guarda_el_refresh_token_nuevo(conectado):
    outlook._tokens.clear()
    assert outlook.token("u1") == "at1"
    assert integraciones.conexion("u1", "outlook")["token"] == "rt1"
    assert outlook.token("u1") == "at1" and conectado["refresh"] == 1   # el de cache, sin pedir otro


def test_revocado_lo_desconecta_y_lo_dice(conectado):
    outlook._tokens.clear()
    conectado["revocado"] = True
    with pytest.raises(correo.ErrorCorreo, match="Microsoft retiro el acceso"):
        correo.buscar("u1", "pedido")
    assert integraciones.conexion("u1", "outlook")["estado"] == "desconectado"
    assert not outlook.conectado("u1")


def test_buscar_da_ids_cortos_y_un_resultado_por_hilo(conectado):
    texto = correo.buscar("u1", 'pedido "urgente"')
    (busqueda,) = [p for p in conectado["pedidos"] if p[1] == "/v1.0/me/messages"]
    assert busqueda[2]["$search"] == '"pedido  urgente"'
    corto = "o:" + integraciones.corto_de_hilo("u1", CONV)
    assert len(corto) == 14 and texto.count(corto) == 1 and CONV not in texto
    assert "1 correo(s)" in texto


def test_leer_un_hilo_por_su_id_corto(conectado):
    corto = "o:" + integraciones.corto_de_hilo("u1", CONV)
    texto = correo.leer("u1", corto)
    filtro = [p for p in conectado["pedidos"] if "$filter" in p[2]][-1][2]["$filter"]
    assert filtro == f"conversationId eq '{CONV}'"
    assert texto.index("Quiero 10") < texto.index("Van ya")   # del mas viejo al mas nuevo, sin HTML
    assert f"id para responder: {corto}" in texto


def test_id_corto_desconocido(conectado):
    with pytest.raises(correo.ErrorCorreo, match="Buscalo de nuevo"):
        correo.leer("u1", "o:abc123")


def test_responder_va_al_ultimo_ajeno_y_sale_por_graph(conectado):
    corto = "o:" + integraciones.corto_de_hilo("u1", CONV)
    borrador = correo.preparar("u1", "", "", "Te los mando hoy", responder_a=corto)
    assert "luis@x.com" in borrador and "Re: Pedido" in borrador
    assert correo.confirmar("u1") == "Enviado a luis@x.com desde ana@contoso.com."
    (envio,) = _post(conectado, "/me/messages/m1/reply")
    cuerpo = json.loads(envio[3])
    assert cuerpo["comment"] == "Te los mando hoy"
    assert cuerpo["message"]["toRecipients"] == [{"emailAddress": {"address": "luis@x.com"}}]


def test_correo_nuevo_sale_por_sendmail(conectado):
    correo.preparar("u1", "Pedro <pedro@y.com>", "Hola", "Buenas")
    correo.confirmar("u1")
    (envio,) = _post(conectado, "/me/sendMail")
    mensaje = json.loads(envio[3])["message"]
    assert mensaje["subject"] == "Hola" and mensaje["body"] == {"contentType": "Text", "content": "Buenas"}
    assert mensaje["toRecipients"] == [{"emailAddress": {"address": "pedro@y.com"}}]


def test_con_gmail_y_outlook_pregunta_desde_cual(conectado):
    integraciones.guardar_gmail("u1", "ana@gmail.com", "rt-google", "1")
    with pytest.raises(correo.ErrorCorreo, match="dos correos"):
        correo.preparar("u1", "pedro@y.com", "Hola", "Buenas")


def test_desconectar_borra_el_token(conectado):
    assert integraciones.desconectar_outlook("u1") is None   # no habia cuenta de Zernio que borrar
    fila = integraciones.conexion("u1", "outlook")
    assert fila["estado"] == "desconectado" and fila["token"] is None
    assert integraciones.hilo_de_corto("u1", integraciones.corto_de_hilo("u1", CONV)) == CONV  # se vuelve a anotar


# --------------------------------------------------------------------------
# Avisos de correo nuevo
# --------------------------------------------------------------------------

@pytest.fixture
def buzon(conectado, monkeypatch):
    integraciones.guardar_reglas("u1", "clientes que piden precio", "8095551234", True)
    integraciones.mover_cursor("u1", "2026-12-15T09:00:00+00:00", app="outlook")
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: object() if u == "u1" else None)
    conectado["clasificados"], conectado["veredicto"] = [], True

    def clasificar(reglas, datos, usuario, etiqueta="avisos-gmail"):
        conectado["clasificados"].append((datos["asunto"], datos["texto"], etiqueta))
        if isinstance(conectado["veredicto"], Exception):
            raise conectado["veredicto"]
        return {"importante": conectado["veredicto"], "resumen": "resumen de " + datos["asunto"]}

    monkeypatch.setattr(avisos, "clasificar", clasificar)
    outlook._ultimo_barrido.clear()
    return conectado


def test_revisar_avisa_de_lo_ajeno_y_mueve_el_cursor(buzon):
    buzon["nuevos"] = [M1, M2]
    outlook.revisar("u1")
    (aviso,) = avisos.listar("u1")
    assert aviso["app"] == "outlook" and aviso["hilo"] == "o:" + integraciones.corto_de_hilo("u1", CONV)
    assert aviso["resumen"] == "resumen de Pedido" and aviso["whatsapp"] == "pendiente"
    assert buzon["clasificados"] == [("Pedido", "Quiero 10", "avisos-outlook")]   # el propio (M2) no
    pedido = [p for p in buzon["pedidos"] if p[1] == "/v1.0/me/mailFolders/inbox/messages"][-1][2]
    assert pedido["$filter"] == "receivedDateTime ge 2026-12-15T09:00:00Z"
    assert integraciones.conexion("u1", "outlook")["cursor"] == "2026-12-15T11:00:00Z"


def test_lo_ya_avisado_no_se_repite(buzon):
    buzon["nuevos"] = [M1]
    outlook.revisar("u1")
    outlook.revisar("u1")   # Graph lo vuelve a dar (ge): ya esta resuelto
    assert len(avisos.listar("u1")) == 1 and len(buzon["clasificados"]) == 1


def test_si_la_ia_falla_no_avanza(buzon):
    buzon["nuevos"] = [M1]
    buzon["veredicto"] = RuntimeError("caida")
    outlook.revisar("u1")
    assert integraciones.conexion("u1", "outlook")["cursor"] == "2026-12-15T09:00:00+00:00"


def test_una_vuelta_mira_la_bandeja_cada_dos_minutos(buzon, monkeypatch):
    revisados = []
    monkeypatch.setattr(outlook, "revisar", revisados.append)
    monkeypatch.setattr(avisos, "mandar_pendientes", lambda: None)
    reloj = [1000.0]
    monkeypatch.setattr(outlook.time, "time", lambda: reloj[0])
    outlook.una_vuelta()
    reloj[0] += 60
    outlook.una_vuelta()
    reloj[0] += 61
    outlook.una_vuelta()
    assert revisados == ["u1", "u1"]


# --------------------------------------------------------------------------
# Rutas
# --------------------------------------------------------------------------

@pytest.fixture
def admin(graph, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    from backend.main import app
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return cliente


def test_conectar_outlook_va_directo_a_microsoft(admin):
    r = admin.get("/integraciones/outlook/conectar", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"].startswith("https://login.microsoftonline.com/common/oauth2/v2.0/authorize?")


def test_vuelta_de_microsoft_conecta_sin_sesion(admin):
    from backend.main import app
    estado = gmail.crear_estado("admin")
    r = TestClient(app).get(f"/integraciones/microsoft/callback?code=abc&state={estado}", follow_redirects=False)
    assert r.status_code == 200 and "Outlook conectado" in r.text
    assert integraciones.conexion("admin", "outlook")["cuenta"] == "ana@contoso.com"


def test_vuelta_con_error_o_estado_falso(admin):
    from backend.main import app
    cliente = TestClient(app)
    assert cliente.get("/integraciones/microsoft/callback?code=abc&state=falso").status_code == 400
    estado = gmail.crear_estado("admin")
    r = cliente.get(f"/integraciones/microsoft/callback?error=access_denied&state={estado}")
    assert r.status_code == 400 and "administrador" in r.text


def test_desconectar_por_la_api(admin):
    outlook.conectar_microsoft("admin", "codigo")
    assert admin.delete("/api/integraciones/outlook").json() == {"ok": True}
    assert not outlook.conectado("admin")
