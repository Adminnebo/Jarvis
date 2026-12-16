"""La bandeja de Outlook en /apps/correo (?buzon=outlook): Graph y Zernio de mentira."""

import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import apps_correo_outlook as aco
from backend import gmail, integraciones, microsoft, outlook, zernio
from backend.main import app

G = microsoft.URL_GRAPH
CONV = "AAQkAGI2TG93AAA" + "c" * 100 + "="
CONV2 = "AAQkAGI2TG93AAA" + "d" * 100 + "="
FIJAS = {"inbox": "F-IN", "sentitems": "F-SENT", "drafts": "F-DRAFT", "archive": "F-ARCH",
         "junkemail": "F-JUNK", "deleteditems": "F-DEL"}


def mensaje(id_, conv, de="luis@x.com", carpeta="F-IN", leido=True, **extra):
    return {"id": id_, "conversationId": conv, "subject": "Pedido", "receivedDateTime": f"2026-12-15T1{id_[-1]}:00:00Z",
            "from": {"emailAddress": {"name": de.split("@")[0].title(), "address": de}},
            "toRecipients": [{"emailAddress": {"address": "ana@contoso.com"}}], "bodyPreview": f"texto {id_}",
            "isRead": leido, "flag": {"flagStatus": "notFlagged"}, "hasAttachments": False, "isDraft": False,
            "parentFolderId": carpeta, "body": {"contentType": "html", "content": f"<p>{id_}</p>"}, **extra}


@pytest.fixture
def graph(monkeypatch):
    """Graph de mentira: anota cada pedido y contesta segun `estado`."""
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_ID", "cid")
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_SECRET", "csec")
    m1 = mensaje("m1", CONV, leido=False, hasAttachments=True,
                 body={"contentType": "html", "content": '<p>Hola</p><img src="cid:logo@x"><script>alert(1)</script>'
                                                         '<img src="https://rastreo.com/p.gif">'})
    m2 = mensaje("m2", CONV, de="ana@contoso.com", carpeta="F-SENT")
    m3 = mensaje("m3", CONV2, de="pedro@y.com", body={"contentType": "text", "content": "linea1\nlinea2"})
    estado = {"pedidos": [], "scope": "Mail.Read Mail.ReadWrite Mail.Send User.Read",
              "lista": [m3, m1], "conv": {CONV: [m2, m1], CONV2: [m3]}, "siguiente": None,
              "sin_archivo": False, "adjunto": b"%PDF-1.4 datos", "revocado": False}

    def responder(r: httpx.Request) -> httpx.Response:
        cuerpo = r.content.decode() if r.content else ""
        ruta = r.url.path.removeprefix("/v1.0")
        params = dict(r.url.params)
        estado["pedidos"].append((r.method, ruta, params, cuerpo, dict(r.headers)))
        if r.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600,
                                             "scope": estado["scope"]})
        if estado["revocado"]:
            return httpx.Response(401, json={"error": {"message": "InvalidAuthenticationToken"}})
        if r.method == "GET" and ruta.startswith("/me/mailFolders/") and ruta.count("/") == 3:
            nombre = ruta.rsplit("/", 1)[1]
            if nombre == "archive" and estado["sin_archivo"]:
                return httpx.Response(404, json={"error": {"message": "no existe"}})
            if nombre in FIJAS:
                return httpx.Response(200, json={"id": FIJAS[nombre], "displayName": nombre,
                                                 "unreadItemCount": 3 if nombre == "inbox" else 0,
                                                 "totalItemCount": 7})
        if ruta == "/me/mailFolders":
            return httpx.Response(200, json={"value": [
                {"id": "F-IN", "displayName": "Bandeja de entrada"}, {"id": "F-OUT", "displayName": "Outbox"},
                {"id": "F-CLI", "displayName": "Clientes", "unreadItemCount": 2, "totalItemCount": 9}]})
        if ruta == "/me/mailFolders/inbox/childFolders":
            return httpx.Response(200, json={"value": [{"id": "F-SUB", "displayName": "Facturas", "unreadItemCount": 0}]})
        if r.method == "GET" and ruta.endswith("/messages") and "$filter" in params and "conversationId" in params["$filter"]:
            conv = params["$filter"].split("'")[1].replace("''", "'")
            return httpx.Response(200, json={"value": estado["conv"].get(conv, [])})
        if r.method == "GET" and ruta.endswith("/messages"):
            datos = {"value": estado["lista"]}
            if estado["siguiente"]:
                datos["@odata.nextLink"] = estado["siguiente"]
            return httpx.Response(200, json=datos)
        if r.method == "GET" and ruta.endswith("/attachments") and "/m1/" not in ruta:
            return httpx.Response(200, json={"value": []})   # un borrador nuevo, sin adjuntos
        if r.method == "GET" and ruta.endswith("/attachments"):
            return httpx.Response(200, json={"value": [
                {"id": "a-logo", "name": "logo.png", "contentType": "image/png", "size": 10, "isInline": True},
                {"id": "a-pdf", "name": "factura.pdf", "contentType": "application/pdf", "size": 14, "isInline": False}]})
        if r.method == "GET" and ruta.endswith("/attachments/a-logo"):
            return httpx.Response(200, json={"contentId": "<logo@x>", "contentBytes": base64.b64encode(b"PNG").decode()})
        if r.method == "GET" and ruta.endswith("/$value"):
            return httpx.Response(200, content=estado["adjunto"])
        if r.method == "POST" and ruta == "/me/messages":
            return httpx.Response(201, json={"id": "nuevo1"})
        if r.method == "POST" and ruta.endswith("/createReply"):
            return httpx.Response(201, json={"id": "resp1"})
        if r.method == "POST" and ruta.endswith("/send"):
            return httpx.Response(202)
        if r.method in ("POST", "PATCH"):
            return httpx.Response(200, json={"id": "x"})
        if r.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(404, json={"error": {"message": "no"}})

    cliente = httpx.Client(transport=httpx.MockTransport(responder))
    monkeypatch.setattr(microsoft, "_http", lambda: cliente)
    outlook._tokens.clear()
    outlook._permisos.clear()
    integraciones.guardar_outlook_microsoft("u1", "ana@contoso.com", "rt0")
    estado["hechos"] = lambda metodo, fin="": [p for p in estado["pedidos"] if p[0] == metodo and p[1].endswith(fin)]
    return estado


def corto(conv=CONV, usuario="u1"):
    return integraciones.corto_de_hilo(usuario, conv)


# --- carpetas y lista ---

def test_estado_con_graph(graph):
    datos = aco.estado("u1")
    assert datos["conectado"] and datos["via"] == "graph" and datos["modificar"] is True
    assert datos["cuenta"] == "ana@contoso.com" and datos["historyId"] and datos["motivo"] == ""
    assert datos["reconectar"] is False


def test_fragmento_de_graph_sin_restos_de_html(graph):
    graph["lista"] = [mensaje("m1", CONV, bodyPreview="<!-- [if mso]> x <![endif]--> Hola\u200c\u00a0 Ana")]
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert filas[0]["fragmento"] == "Hola Ana"


def test_carpetas_fijas_y_propias_con_no_leidos(graph):
    carpetas = {c["id"]: c for c in aco.carpetas("u1")}
    assert carpetas["INBOX"]["no_leidos"] == 3 and carpetas["INBOX"]["nombre"] == "Recibidos"
    assert {"SENT", "DRAFT", "ARCHIVE", "SPAM", "TRASH"} <= set(carpetas)
    assert carpetas["F-CLI"]["propia"] and carpetas["F-CLI"]["no_leidos"] == 2 and carpetas["F-SUB"]["nombre"] == "Facturas"
    assert "F-IN" not in carpetas and "F-OUT" not in carpetas   # la fija no se repite y la de salida no sale


def test_cuenta_sin_archivo(graph):
    graph["sin_archivo"] = True
    assert "ARCHIVE" not in {c["id"] for c in aco.carpetas("u1")}


def test_lista_agrupa_por_conversacion_con_ids_cortos(graph):
    graph["lista"] = [mensaje("m4", CONV, leido=False), mensaje("m1", CONV), mensaje("m3", CONV2)]
    graph["siguiente"] = G + "/me/mailFolders/inbox/messages?$skip=50"
    filas, siguiente = aco.hilos("u1", "INBOX", "", "")
    assert [f["id"] for f in filas] == [corto(CONV), corto(CONV2)] and len(filas[0]["id"]) == 12
    assert filas[0]["cantidad"] == 2 and filas[0]["no_leido"] and filas[0]["remitentes"] == ["Luis"]
    assert siguiente == graph["siguiente"]
    pedido = graph["hechos"]("GET", "/me/mailFolders/inbox/messages")[-1]
    assert pedido[2]["$orderby"] == "receivedDateTime desc" and pedido[2]["$top"] == "50"


def test_pagina_siguiente_solo_de_graph(graph):
    aco.hilos("u1", "INBOX", "", G + "/me/mailFolders/inbox/messages?$skip=50")
    assert graph["hechos"]("GET", "/me/mailFolders/inbox/messages")[-1][2]["$skip"] == "50"
    for mala in ("https://malo.com/me/messages", G + "/users/otro/messages", "http://graph.microsoft.com/v1.0/me/x"):
        with pytest.raises(ValueError):
            aco.hilos("u1", "INBOX", "", mala)


def test_buscar_y_marcados(graph):
    aco.hilos("u1", "", 'precio "jh"', "")   # la pantalla busca en todo el buzon
    pedido = graph["hechos"]("GET", "/me/messages")[-1]
    assert pedido[2]["$search"] == '"precio  jh"' and "$orderby" not in pedido[2]
    aco.hilos("u1", "STARRED", "", "")
    assert graph["hechos"]("GET", "/me/messages")[-1][2]["$filter"] == "flag/flagStatus eq 'flagged'"
    aco.hilos("u1", "F-CLI", "", "")
    assert graph["hechos"]("GET", "/me/mailFolders/F-CLI/messages")
    with pytest.raises(ValueError):
        aco.hilos("u1", "../../users/otro", "", "")


# --- leer ---

def test_leer_hilo_html_limpio_imagen_incrustada_adjunto_y_marca_leido(graph):
    corto(CONV2)
    datos = aco.hilo("u1", corto())
    primero, segundo = datos["mensajes"]
    assert primero["id"] == "m1" and segundo["id"] == "m2"   # del mas viejo al mas nuevo
    assert "<script" not in primero["html"] and "data:image/png;base64,UE5H" in primero["html"]
    assert primero["imagenes_remotas"] is True and primero["message_id"] == "m1"
    assert primero["adjuntos"] == [{"id": "a-pdf", "mensaje": "m1", "nombre": "factura.pdf",
                                    "tipo": "application/pdf", "tamano": 14}]
    assert primero["de"] == {"nombre": "Luis", "correo": "luis@x.com"} and datos["cuenta"] == "ana@contoso.com"
    filtro = graph["hechos"]("GET", "/me/messages")[-1]
    assert 'outlook.body-content-type="text"' not in filtro[4].get("prefer", "")   # HTML, no texto
    (marcado,) = graph["hechos"]("PATCH")
    assert marcado[1] == "/me/messages/m1" and json.loads(marcado[3]) == {"isRead": True}


def test_texto_plano_pasa_a_html(graph):
    datos = aco.hilo("u1", corto(CONV2))
    assert "linea1<br>" in datos["mensajes"][0]["html"].replace("<br/>", "<br>").replace("<br />", "<br>")


def test_id_desconocido_es_lookup(graph):
    with pytest.raises(LookupError):
        aco.hilo("u1", "000000000000")


def test_adjunto_con_tope(graph, monkeypatch):
    assert aco.adjunto("u1", "m1", "a-pdf") == b"%PDF-1.4 datos"
    monkeypatch.setattr(aco, "MAX_ADJUNTO", 4)
    with pytest.raises(microsoft.ErrorMicrosoft) as error:
        aco.adjunto("u1", "m1", "a-pdf")
    assert error.value.status == 413


# --- ordenar ---

def test_acciones_mueven_a_la_carpeta_correcta(graph):
    graph["conv"][CONV] = [mensaje("m1", CONV), mensaje("m2", CONV, carpeta="F-SENT")]
    aco.accion("u1", [corto()], "archivar")
    (movido,) = graph["hechos"]("POST", "/move")
    assert movido[1] == "/me/messages/m1/move" and json.loads(movido[3]) == {"destinationId": "archive"}
    graph["pedidos"].clear()
    aco.accion("u1", [corto()], "eliminar")
    assert sorted(json.loads(p[3])["destinationId"] for p in graph["hechos"]("POST", "/move")) == ["deleteditems"] * 2
    graph["pedidos"].clear()
    aco.accion("u1", [corto()], "mover", "F-CLI")
    assert [json.loads(p[3]) for p in graph["hechos"]("POST", "/move")] == [{"destinationId": "F-CLI"}]
    graph["pedidos"].clear()
    aco.accion("u1", [corto()], "spam")   # lo enviado no va a no deseado
    assert [p[1] for p in graph["hechos"]("POST", "/move")] == ["/me/messages/m1/move"]


def test_leido_y_marca(graph):
    graph["conv"][CONV] = [mensaje("m1", CONV, leido=False), mensaje("m2", CONV)]
    aco.accion("u1", [corto()], "leido")
    assert [(p[1], json.loads(p[3])) for p in graph["hechos"]("PATCH")] == [("/me/messages/m1", {"isRead": True})]
    graph["pedidos"].clear()
    aco.accion("u1", [corto()], "destacar")
    assert [(p[1], json.loads(p[3])) for p in graph["hechos"]("PATCH")] == [
        ("/me/messages/m2", {"flag": {"flagStatus": "flagged"}})]


def test_accion_desconocida(graph):
    with pytest.raises(ValueError):
        aco.accion("u1", [corto()], "volar")


def test_sin_permiso_de_ordenar(graph):
    graph["scope"] = "Mail.Read Mail.Send User.Read"
    assert aco.estado("u1")["modificar"] is False
    assert "permiso de ordenar" in aco.estado("u1")["motivo"]
    assert aco.estado("u1")["reconectar"] is True   # con la app de Microsoft si hay a donde ir
    with pytest.raises(aco.Prohibido):
        aco.accion("u1", [corto()], "archivar")
    with pytest.raises(aco.Prohibido):
        aco.guardar_borrador("u1", {"para": "x@y.com"}, [])
    aco.hilo("u1", corto())
    assert not graph["hechos"]("PATCH")   # sin el permiso no se marca leido


# --- redactar ---

def test_nuevo_borrador_y_envio(graph):
    campos = {"para": "Luis <luis@x.com>, pedro@y.com", "cc": "jefe@x.com", "cco": "", "asunto": "Hola",
              "html": "<p>hola</p>"}
    assert aco.guardar_borrador("u1", campos, [("a.txt", "text/plain", b"hola")]) == "nuevo1"
    (creado,) = graph["hechos"]("POST", "/me/messages")
    cuerpo = json.loads(creado[3])
    assert cuerpo["subject"] == "Hola" and cuerpo["body"] == {"contentType": "HTML", "content": "<p>hola</p>"}
    assert [d["emailAddress"]["address"] for d in cuerpo["toRecipients"]] == ["luis@x.com", "pedro@y.com"]
    assert cuerpo["ccRecipients"][0]["emailAddress"]["address"] == "jefe@x.com"
    (adjunto,) = graph["hechos"]("POST", "/attachments")
    assert json.loads(adjunto[3])["contentBytes"] == base64.b64encode(b"hola").decode()
    graph["pedidos"].clear()
    aco.enviar("u1", {**campos, "borrador_id": "nuevo1"}, [])
    assert [p[1] for p in graph["hechos"]("PATCH")] == ["/me/messages/nuevo1"]
    assert [p[1] for p in graph["hechos"]("POST", "/send")] == ["/me/messages/nuevo1/send"]


def test_responder_usa_create_reply(graph):
    aco.enviar("u1", {"para": "luis@x.com", "asunto": "Re: Pedido", "html": "<p>van</p>",
                      "responder_message_id": "m1"}, [])
    assert [p[1] for p in graph["hechos"]("POST", "/createReply")] == ["/me/messages/m1/createReply"]
    assert [p[1] for p in graph["hechos"]("POST", "/send")] == ["/me/messages/resp1/send"]


def test_adjuntos_de_mas_de_3_mb(graph):
    with pytest.raises(aco.Prohibido, match="3 MB"):
        aco.enviar("u1", {"para": "x@y.com"}, [("g.bin", "application/octet-stream", b"0" * (3 * 1024 * 1024 + 1))])
    assert not graph["hechos"]("POST", "/send")


def test_sin_ordenar_envia_directo_en_texto(graph, monkeypatch):
    graph["scope"] = "Mail.Read Mail.Send User.Read"
    enviados = []
    monkeypatch.setattr(microsoft, "enviar", lambda t, para, asunto, texto: enviados.append((para, asunto, texto)))
    aco.enviar("u1", {"para": "x@y.com", "asunto": "Hola", "html": "<p>uno</p><p>dos</p>"}, [])
    assert enviados and enviados[0][0] == ["x@y.com"] and "uno" in enviados[0][2] and "<p>" not in enviados[0][2]
    with pytest.raises(aco.Prohibido):
        aco.enviar("u1", {"para": "x@y.com"}, [("a.txt", "text/plain", b"a")])


def test_descartar_borrador(graph):
    aco.descartar_borrador("u1", "nuevo1")
    assert [p[1] for p in graph["hechos"]("DELETE")] == ["/me/messages/nuevo1"]


def test_marca_cambia_con_correo_nuevo(graph):
    antes = aco.marca("u1")
    graph["lista"] = [mensaje("m9", CONV)]
    assert aco.marca("u1") != antes


# --- Zernio (lo de antes) ---

@pytest.fixture
def por_zernio(monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    integraciones.guardar_outlook("u1", "acc-o1", "ana@contoso.com")
    estado = {"enviados": [], "hilos": [{"id": "zt1", "subject": "Pedido", "snippet": "hola",
                                         "participants": [{"email": "luis@x.com", "name": "Luis"},
                                                          {"email": "ana@contoso.com"}],
                                         "latestMessageReceivedAt": "2026-12-15T10:00:00Z", "messageCount": 2,
                                         "unreadCount": 1}]}
    monkeypatch.setattr(zernio, "hilos", lambda cuenta, **kw: estado.setdefault("kw", kw) and estado["hilos"])
    monkeypatch.setattr(zernio, "hilo", lambda h, c: {"id": h, "subject": "Pedido", "messages": [
        {"id": "zm1", "from": {"email": "luis@x.com", "name": "Luis"}, "to": [{"email": "ana@contoso.com"}],
         "date": "2026-12-15T10:00:00Z", "html": "<p>hola</p><script>x()</script>", "text": "hola"}]})
    monkeypatch.setattr(zernio, "enviar_correo", lambda *a: estado["enviados"].append(a) or "n1")
    return estado


def test_zernio_lista_lee_y_responde(por_zernio):
    datos = aco.estado("u1")
    assert datos["via"] == "zernio" and datos["modificar"] is False and datos["motivo"]
    assert [c["id"] for c in aco.carpetas("u1")] == ["INBOX"]
    filas, siguiente = aco.hilos("u1", "INBOX", "pedido", "")
    assert filas[0]["id"] == "zt1" and filas[0]["remitentes"] == ["Luis"] and filas[0]["no_leido"] and siguiente is None
    leido = aco.hilo("u1", "zt1")["mensajes"][0]
    assert "<script" not in leido["html"] and leido["adjuntos"] == [] and leido["message_id"] == "zm1"
    aco.enviar("u1", {"para": "luis@x.com", "asunto": "Re: Pedido", "html": "<p>van</p>",
                      "responder_message_id": "zm1"}, [])
    (enviado,) = por_zernio["enviados"]
    assert enviado[0] == "acc-o1" and enviado[1] == ["luis@x.com"] and "van" in enviado[3] and enviado[5] == "zm1"


def _lo_que_no_se_puede_por_zernio():
    return (lambda: aco.accion("u1", ["zt1"], "archivar"),
            lambda: aco.guardar_borrador("u1", {"para": "x@y.com"}, []),
            lambda: aco.adjunto("u1", "zm1", "a"),
            lambda: aco.enviar("u1", {"para": "x@y.com", "cc": "z@y.com"}, []),
            lambda: aco.enviar("u1", {"para": "x@y.com"}, [("a.txt", "text/plain", b"a")]))


def test_zernio_con_app_de_microsoft_pide_reconectar(por_zernio, monkeypatch):
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_ID", "cid")
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_SECRET", "csec")
    datos = aco.estado("u1")
    assert datos["motivo"] == aco.NO_ORDENA_ZERNIO and datos["reconectar"] is True
    for hacer in _lo_que_no_se_puede_por_zernio():
        with pytest.raises(aco.Prohibido, match="Conecta Outlook de nuevo con Microsoft") as error:
            hacer()
        assert error.value.reconectar is True
    assert not por_zernio["enviados"]


def test_zernio_sin_app_de_microsoft_no_pide_reconectar(por_zernio, monkeypatch):
    """En produccion hoy: no hay app de Microsoft, asi que no hay a donde reconectar."""
    monkeypatch.delenv("MICROSOFT_JARVIS_CLIENT_ID", raising=False)
    monkeypatch.delenv("MICROSOFT_JARVIS_CLIENT_SECRET", raising=False)
    datos = aco.estado("u1")
    assert datos["modificar"] is False and datos["reconectar"] is False
    assert datos["motivo"] == aco.NO_DISPONIBLE_ZERNIO and "Microsoft" not in datos["motivo"]
    for hacer in _lo_que_no_se_puede_por_zernio():
        with pytest.raises(aco.Prohibido) as error:
            hacer()
        assert error.value.reconectar is False and "Microsoft" not in str(error.value)
    assert not por_zernio["enviados"]


def test_zernio_fragmento_sin_restos_de_html(por_zernio):
    por_zernio["hilos"][0]["snippet"] = ("Getting started with your mail account - <-- Update the width and "
                                         "height when the final logo is a")
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert filas[0]["fragmento"] == "Getting started with your mail account"
    por_zernio["hilos"][0]["snippet"] = "<style>p{color:red}</style>Hola <!-- oculto --> Ana &amp; <b>Luis</b>"
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert filas[0]["fragmento"] == "Hola Ana & Luis"



def test_zernio_lectura_sin_comentario_mal_escrito(por_zernio, monkeypatch):
    monkeypatch.setattr(zernio, "hilo", lambda h, c: {"id": h, "subject": "Hola", "messages": [
        {"id": "zm1", "from": {"email": "luis@x.com"}, "date": "2026-12-15T10:00:00Z",
         "html": "<html><body><-- Update the width and height --><p>Bienvenido</p></body></html>",
         "clean": {"text": "<-- Update the width and height --> Bienvenido"}}]})
    leido = aco.hilo("u1", "zt1")["mensajes"][0]
    assert "Update the width" not in leido["html"] and "Bienvenido" in leido["html"]
    assert leido["fragmento"] == "Bienvenido"


# --- rutas ---

@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "secreto")
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return c


@pytest.fixture
def con_outlook(cliente, graph):
    integraciones.guardar_outlook_microsoft("admin", "ana@contoso.com", "rt0")
    return cliente


def test_estado_lista_los_buzones(con_outlook, monkeypatch):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "refresh-1", "100")
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    monkeypatch.setattr(gmail, "puede_modificar", lambda r: True)
    monkeypatch.setattr(gmail, "perfil", lambda t: {"email": "yo@gmail.com", "historyId": "555"})
    datos = con_outlook.get("/api/apps/correo/estado").json()
    assert datos["buzon"] == "gmail" and datos["cuenta"] == "yo@gmail.com" and datos["historyId"] == "555"
    assert [(b["id"], b["cuenta"]) for b in datos["buzones"]] == [("gmail", "yo@gmail.com"), ("outlook", "ana@contoso.com")]
    datos = con_outlook.get("/api/apps/correo/estado?buzon=outlook").json()
    assert datos["buzon"] == "outlook" and datos["via"] == "graph" and datos["cuenta"] == "ana@contoso.com"


def test_estado_solo_outlook_lo_elige_solo(con_outlook):
    datos = con_outlook.get("/api/apps/correo/estado").json()
    assert datos["buzon"] == "outlook" and datos["conectado"] and [b["id"] for b in datos["buzones"]] == ["outlook"]


def test_estado_sin_nada(cliente):
    datos = cliente.get("/api/apps/correo/estado").json()
    assert datos["conectado"] is False and datos["buzones"] == [] and datos["buzon"] == "gmail"


def test_rutas_de_outlook(con_outlook):
    base = "/api/apps/correo"
    assert {c["id"] for c in con_outlook.get(f"{base}/etiquetas?buzon=outlook").json()["etiquetas"]} >= {"INBOX", "F-CLI"}
    filas = con_outlook.get(f"{base}/hilos?buzon=outlook&etiqueta=INBOX").json()
    assert filas["siguiente"] is None and len(filas["hilos"]) == 2
    hilo = con_outlook.get(f"{base}/hilos/{corto(usuario='admin')}?buzon=outlook").json()
    assert hilo["mensajes"][0]["id"] == "m1"
    assert con_outlook.get(f"{base}/hilos/000000000000?buzon=outlook").status_code == 404
    r = con_outlook.post(f"{base}/acciones?buzon=outlook", json={"ids": [corto(usuario="admin")], "accion": "archivar"})
    assert r.json() == {"ok": True}
    r = con_outlook.post(f"{base}/acciones?buzon=outlook", json={"ids": [corto(usuario="admin")], "accion": "volar"})
    assert r.status_code == 400
    r = con_outlook.get(f"{base}/cambios?buzon=outlook&desde=x").json()
    assert r["hay"] is True and r["historyId"]
    assert con_outlook.get(f"{base}/borrador-de/m1?buzon=outlook").json() == {"id": "m1"}


def test_adjunto_de_outlook_tipo_y_descarga(con_outlook):
    base = "/api/apps/correo/adjunto/m1/a-pdf?buzon=outlook&nombre=factura.pdf"
    r = con_outlook.get(base + "&tipo=application/pdf&ver=1")
    assert r.content == b"%PDF-1.4 datos" and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline") and r.headers["x-content-type-options"] == "nosniff"
    r = con_outlook.get(base + "&tipo=text/html&ver=1")   # un HTML adjunto no se abre dentro de Jarvis
    assert r.headers["content-disposition"].startswith("attachment")


def test_enviar_y_borrador_por_formulario(con_outlook, graph):
    base = "/api/apps/correo"
    r = con_outlook.put(f"{base}/borrador?buzon=outlook", data={"para": "x@y.com", "asunto": "Hola", "html": "<p>a</p>"},
                        files={"adjuntos": ("a.txt", b"hola", "text/plain")})
    assert r.json() == {"id": "nuevo1", "mensaje": "nuevo1"}
    r = con_outlook.post(f"{base}/enviar?buzon=outlook", data={"para": "x@y.com", "asunto": "Hola", "html": "<p>a</p>",
                                                              "borrador_id": "nuevo1",
                                                              "adjuntos_originales": json.dumps([{"mensaje": "m1", "id": "a-pdf",
                                                                                                  "nombre": "factura.pdf",
                                                                                                  "tipo": "application/pdf"}])})
    assert r.json() == {"ok": True}
    nombres = [json.loads(p[3])["name"] for p in graph["hechos"]("POST", "/attachments")]
    assert "factura.pdf" in nombres
    assert con_outlook.post(f"{base}/enviar?buzon=outlook", data={"para": ""}).status_code == 400
    assert con_outlook.delete(f"{base}/borrador/nuevo1?buzon=outlook").json() == {"ok": True}


def test_estado_por_zernio_dice_si_mostrar_la_franja(cliente, por_zernio, monkeypatch):
    integraciones.guardar_outlook("admin", "acc-o1", "ana@contoso.com")
    monkeypatch.delenv("MICROSOFT_JARVIS_CLIENT_ID", raising=False)
    datos = cliente.get("/api/apps/correo/estado?buzon=outlook").json()
    assert datos["via"] == "zernio" and datos["microsoft"] is False and datos["reconectar"] is False
    r = cliente.post("/api/apps/correo/acciones?buzon=outlook", json={"ids": ["zt1"], "accion": "archivar"})
    assert r.status_code == 403 and r.json()["reconectar"] is False and "Microsoft" not in r.json()["error"]
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_ID", "cid")
    monkeypatch.setenv("MICROSOFT_JARVIS_CLIENT_SECRET", "csec")
    datos = cliente.get("/api/apps/correo/estado?buzon=outlook").json()
    assert datos["microsoft"] is True and datos["reconectar"] is True and datos["motivo"] == aco.NO_ORDENA_ZERNIO
    r = cliente.post("/api/apps/correo/acciones?buzon=outlook", json={"ids": ["zt1"], "accion": "archivar"})
    assert r.status_code == 403 and r.json()["reconectar"] is True


def test_rutas_sin_permiso_dicen_por_que(con_outlook, graph):
    graph["scope"] = "Mail.Read Mail.Send User.Read"
    r = con_outlook.post("/api/apps/correo/acciones?buzon=outlook", json={"ids": ["x"], "accion": "archivar"})
    assert r.status_code == 403 and r.json()["reconectar"] is True and "permiso de ordenar" in r.json()["error"]


def test_revocado_pide_conectar_y_desconecta(con_outlook, graph):
    graph["revocado"] = True
    r = con_outlook.get("/api/apps/correo/hilos?buzon=outlook&etiqueta=INBOX")
    assert r.status_code == 409 and r.json()["conectar"] is True
    assert integraciones.conexion("admin", "outlook")["estado"] == "desconectado"


def test_sin_outlook_pide_conectar(cliente):
    r = cliente.get("/api/apps/correo/etiquetas?buzon=outlook")
    assert r.status_code == 409 and r.json()["conectar"] is True


def test_gmail_no_cambia(cliente):
    r = cliente.get("/api/apps/correo/etiquetas")
    assert r.status_code == 409 and "Gmail" in r.json()["error"]
