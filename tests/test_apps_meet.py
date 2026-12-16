"""La pestaña Meet (/apps/meet) y la herramienta crear_videollamada: Google Calendar simulado,
nunca una cuenta real ni un evento de verdad."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import (bot_meet, calendario, cerebro, confirmacion, gmail, google_calendario, herramientas,
                     integraciones, meet, zernio)
from backend import reuniones_datos as rd
from backend.main import app

UTC = timezone.utc


def _iso(delta_min: int) -> str:
    return (datetime.now(UTC) + timedelta(minutes=delta_min)).replace(microsecond=0).isoformat()


@pytest.fixture
def google(monkeypatch):
    """Google Calendar simulado: los eventos de cada token y lo que se pidio."""
    datos = {"eventos": {}, "pedidos": [], "permisos": {gmail.LEER, gmail.CALENDARIO}, "sin_meet": False}

    def responder(p: httpx.Request) -> httpx.Response:
        cuerpo = json.loads(p.content) if p.content else None
        token = p.headers.get("authorization", "").removeprefix("Bearer ")
        datos["pedidos"].append((p.method, p.url.path, dict(p.url.params), cuerpo, token))
        ruta = p.url.path.removeprefix("/calendar/v3")
        if ruta == "/colors":
            return httpx.Response(200, json={"event": {}})
        if ruta == "/calendars/primary/events" and p.method == "GET":
            return httpx.Response(200, json={"items": datos["eventos"].get(token, [])})
        if ruta == "/calendars/primary/events" and p.method == "POST":
            nuevo = {"id": f"nuevo{len(datos['pedidos'])}", "status": "confirmed", "htmlLink": "https://calendar/x",
                     "organizer": {"email": "yo@gmail.com", "self": True}, **cuerpo}
            nuevo.pop("conferenceData", None)
            if not datos["sin_meet"]:
                nuevo["hangoutLink"] = "https://meet.google.com/abc-defg-hij"
                nuevo["conferenceData"] = {"entryPoints": [
                    {"entryPointType": "video", "uri": "https://meet.google.com/abc-defg-hij"}]}
            nuevo["attendees"] = [{**a, "responseStatus": "needsAction"} for a in cuerpo.get("attendees") or []]
            datos["eventos"].setdefault(token, []).append(nuevo)
            return httpx.Response(200, json=nuevo)
        if ruta.startswith("/calendars/primary/events/") and p.method == "GET":
            evento = next((e for e in datos["eventos"].get(token, []) if e["id"] == ruta.rsplit("/", 1)[1]), None)
            return httpx.Response(200, json=evento) if evento else httpx.Response(404, json={"error": {"code": 404}})
        return httpx.Response(400, json={"error": {"message": f"no simulado: {p.method} {ruta}"}})

    monkeypatch.setattr(google_calendario, "_cliente", httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda refresh: f"tok-{refresh}")
    monkeypatch.setattr(gmail, "permisos", lambda refresh: datos["permisos"])
    monkeypatch.setattr(meet.time, "sleep", lambda s: None)
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "secreto")
    calendario._borradores.clear()
    return datos


def _entrar(clave: str) -> TestClient:
    c = TestClient(app)
    c.post("/acceso", data={"clave": clave}, follow_redirects=False)
    return c


@pytest.fixture
def cliente(google, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_ANA", "la-de-ana")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    return _entrar("la-del-admin")


def _evento(id_, titulo, desde_min, hasta_min, **extra):
    return {"id": id_, "summary": titulo, "status": "confirmed",
            "start": {"dateTime": _iso(desde_min)}, "end": {"dateTime": _iso(hasta_min)}, **extra}


MEET = {"hangoutLink": "https://meet.google.com/aaa-bbbb-ccc"}


# ---------------------------------------------------------------- pagina y estado

def test_la_pagina(cliente):
    r = cliente.get("/apps/meet")
    assert r.status_code == 200 and 'src="/apps/meet.js"' in r.text


def test_la_pestana_esta_en_la_estructura_y_en_mas_en_el_celular():
    from pathlib import Path

    from backend import barra

    estructura = (Path(__file__).resolve().parent.parent / "web" / "estructura.js").read_text(encoding="utf-8")
    assert '{ id: "meet", nombre: "Meet", src: () => "/apps/meet",' in estructura
    # En el celular va en el menu «Más» salvo que la persona la ponga en la barra (barra.py).
    assert "meet" in barra.ELEMENTOS and "meet" not in barra.POR_DEFECTO_BARRA


def test_estado_conectado(cliente):
    datos = cliente.get("/api/apps/meet/estado").json()
    assert datos["conectado"] and datos["google"] and datos["cuenta"] == "yo@gmail.com"
    assert datos["grabar"] is False


def test_estado_sin_google_y_sin_permiso_de_calendario(cliente, google):
    ana = _entrar("la-de-ana")
    datos = ana.get("/api/apps/meet/estado").json()
    assert datos["conectado"] is False and not datos["reconectar"]
    google["permisos"] = {gmail.LEER}
    datos = cliente.get("/api/apps/meet/estado").json()
    assert datos["conectado"] is False and datos["reconectar"] is True
    r = cliente.get("/api/apps/meet/reuniones")
    assert r.status_code == 409 and r.json()["reconectar"] is True


def test_sin_sesion_no_hay_meet(google, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    r = TestClient(app).get("/api/apps/meet/reuniones", follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401)


# ---------------------------------------------------------------- las proximas

def test_lista_solo_las_que_tienen_videollamada_en_orden(cliente, google):
    google["eventos"]["tok-r-admin"] = [
        _evento("e3", "Mañana con Zoom", 60 * 20, 60 * 21, description="Entra en https://us02web.zoom.us/j/123?pwd=x."),
        _evento("e1", "En curso", -10, 20, **MEET, attendees=[
            {"email": "yo@gmail.com", "self": True, "responseStatus": "accepted"},
            {"email": "ana@x.com", "displayName": "Ana", "responseStatus": "accepted"}]),
        _evento("e2", "Sin enlace", 30, 60),
        _evento("e4", "Ya terminó", -90, -30, **MEET),
        _evento("e5", "La rechacé", 40, 70, **MEET, attendees=[
            {"email": "yo@gmail.com", "self": True, "responseStatus": "declined"}]),
        {"id": "e6", "summary": "Feriado", "start": {"date": "2026-12-25"}, "end": {"date": "2026-12-26"}, **MEET},
    ]
    datos = cliente.get("/api/apps/meet/reuniones").json()
    assert [r["id"] for r in datos["reuniones"]] == ["e1", "e3"]
    primera, zoom = datos["reuniones"]
    assert primera["plataforma"] == "meet" and primera["enlace"] == "https://meet.google.com/aaa-bbbb-ccc"
    assert primera["invitados"] == [{"correo": "ana@x.com", "nombre": "Ana", "estado": "si"}]
    assert zoom["plataforma"] == "zoom" and zoom["enlace"] == "https://us02web.zoom.us/j/123?pwd=x"
    (pedido,) = [p for p in google["pedidos"] if p[0] == "GET" and p[1].endswith("/primary/events")]
    desde = datetime.fromisoformat(pedido[2]["timeMin"])
    assert desde < datetime.now(UTC) - timedelta(hours=7)   # trae la que ya empezo


def test_cada_quien_ve_su_calendario(cliente, google):
    google["eventos"]["tok-r-admin"] = [_evento("del-admin", "Del admin", 10, 40, **MEET)]
    google["eventos"]["tok-r-ana"] = [_evento("de-ana", "De Ana", 10, 40, **MEET)]
    ana = _entrar("la-de-ana")
    assert ana.get("/api/apps/meet/reuniones").status_code == 409   # Ana aun no conecto Google
    integraciones.guardar_gmail("ana", "ana@gmail.com", "r-ana", "1")
    assert [r["id"] for r in ana.get("/api/apps/meet/reuniones").json()["reuniones"]] == ["de-ana"]
    assert [r["id"] for r in cliente.get("/api/apps/meet/reuniones").json()["reuniones"]] == ["del-admin"]
    ana.post("/api/apps/meet/reuniones", json={})
    (creado,) = [p for p in google["pedidos"] if p[0] == "POST"]
    assert creado[4] == "tok-r-ana"   # en el calendario de Ana, con su token


def test_junta_outlook_y_si_google_falla_avisa_sin_tapar_outlook(cliente, google, monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    monkeypatch.setattr(zernio, "eventos", lambda cuenta, desde, hasta, zona: [
        {"id": "o1", "title": "Con Teams", "start": _iso(5), "end": _iso(35),
         "conferencing": {"url": "https://teams.microsoft.com/l/meetup-join/19%3a"},
         "participants": [{"email": "yo@contoso.com", "self": True, "status": "accepted"},
                          {"email": "p@x.com", "name": "Pedro", "status": "tentative"}]},
        {"id": "o2", "title": "Sin enlace", "start": _iso(50), "end": _iso(80)}])
    google["eventos"]["tok-r-admin"] = [_evento("g1", "Con Meet", 60, 90, **MEET)]
    datos = cliente.get("/api/apps/meet/reuniones").json()
    assert [(r["id"], r["origen"], r["plataforma"]) for r in datos["reuniones"]] == [
        ("o1", "outlook", "teams"), ("g1", "google", "meet")]
    assert datos["reuniones"][0]["invitados"] == [{"correo": "p@x.com", "nombre": "Pedro", "estado": "quizas"}]
    google["permisos"] = {gmail.LEER}
    datos = cliente.get("/api/apps/meet/reuniones").json()
    assert [r["id"] for r in datos["reuniones"]] == ["o1"] and datos["avisos"] and datos["google"] is False


# ---------------------------------------------------------------- crear

def _creados(google):
    return [p for p in google["pedidos"] if p[0] == "POST"]


def test_crear_ahora_pide_meet_a_google_sin_permisos_nuevos(cliente, google):
    r = cliente.post("/api/apps/meet/reuniones", json={})
    assert r.status_code == 200
    datos = r.json()
    assert datos["enlace"] == "https://meet.google.com/abc-defg-hij" and datos["titulo"] == "Reunión rápida"
    ((_, ruta, params, cuerpo, _),) = _creados(google)
    assert ruta.endswith("/calendars/primary/events") and params["conferenceDataVersion"] == "1"
    pedido = cuerpo["conferenceData"]["createRequest"]
    assert pedido["conferenceSolutionKey"] == {"type": "hangoutsMeet"} and pedido["requestId"]
    assert "attendees" not in cuerpo
    inicio = datetime.fromisoformat(cuerpo["start"]["dateTime"])
    fin = datetime.fromisoformat(cuerpo["end"]["dateTime"])
    assert abs((inicio - datetime.now(UTC)).total_seconds()) < 90 and fin - inicio == timedelta(minutes=30)


def test_crear_para_luego_con_invitados(cliente, google):
    inicio = (datetime.now(UTC) + timedelta(days=1)).replace(second=0, microsecond=0)
    r = cliente.post("/api/apps/meet/reuniones", json={
        "titulo": "Revisión", "inicio": inicio.isoformat(), "minutos": 45,
        "invitados": ["ana@x.com", "Pedro <p@x.com>", "ana@x.com"]})
    assert r.status_code == 200 and [p["correo"] for p in r.json()["invitados"]] == ["ana@x.com", "p@x.com"]
    ((_, _, params, cuerpo, _),) = _creados(google)
    assert cuerpo["summary"] == "Revisión" and params["sendUpdates"] == "all"
    assert cuerpo["attendees"] == [{"email": "ana@x.com"}, {"email": "p@x.com"}]
    assert datetime.fromisoformat(cuerpo["start"]["dateTime"]) == inicio
    assert datetime.fromisoformat(cuerpo["end"]["dateTime"]) == inicio + timedelta(minutes=45)


def test_crear_rechaza_lo_que_no_sirve(cliente, google):
    assert cliente.post("/api/apps/meet/reuniones", json={"invitados": ["Ana"]}).status_code == 400
    assert cliente.post("/api/apps/meet/reuniones", json={"inicio": _iso(-60)}).status_code == 400
    assert cliente.post("/api/apps/meet/reuniones", json={"minutos": 1000}).status_code == 400
    assert cliente.post("/api/apps/meet/reuniones", json={"inicio": "mañana"}).status_code == 400
    assert _creados(google) == []


def test_si_google_no_le_pone_meet_lo_dice_sin_inventar_enlace(cliente, google):
    google["sin_meet"] = True
    datos = cliente.post("/api/apps/meet/reuniones", json={}).json()
    assert datos["enlace"] == "" and "no le puso Meet" in datos["aviso"]


# ---------------------------------------------------------------- Teams (Outlook por Zernio)

@pytest.fixture
def teams(monkeypatch):
    """Zernio simulado: lo que se creo y lo que devuelve (con o sin Teams)."""
    datos = {"creados": [], "conferencing": {"provider": "teams", "url": "https://teams.microsoft.com/l/meetup-join/19%3aabc"}}
    monkeypatch.setenv("ZERNIO_API_KEY", "z")

    def crear(cuenta, titulo, inicio, fin, zona, invitados, notas):
        datos["creados"].append({"cuenta": cuenta, "titulo": titulo, "inicio": inicio, "fin": fin, "invitados": invitados})
        return {"id": "t1", "title": titulo, "start": inicio, "end": fin, "conferencing": datos["conferencing"],
                "organizer": {"email": "yo@contoso.com"}, "htmlLink": "https://outlook.office.com/x"}

    monkeypatch.setattr(zernio, "crear_evento", crear)
    monkeypatch.setattr(zernio, "eventos", lambda *a: [])
    return datos


def test_crear_teams_desde_la_pestana(cliente, google, teams):
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    estado = cliente.get("/api/apps/meet/estado").json()
    assert estado["plataformas"] == ["meet", "teams"]
    datos = cliente.post("/api/apps/meet/reuniones", json={"con": "teams", "invitados": ["p@x.com"], "titulo": "Con Pedro"}).json()
    assert datos["plataforma"] == "teams" and datos["origen"] == "outlook" and datos["soy_organizador"]
    assert datos["enlace"].startswith("https://teams.microsoft.com/")
    assert datos["invitados"] == [{"correo": "p@x.com", "nombre": None, "estado": "pendiente"}]
    (creado,) = teams["creados"]
    assert creado["cuenta"] == "acc-1" and creado["invitados"] == ["p@x.com"] and creado["titulo"] == "Con Pedro"
    assert _creados(google) == []   # nada en Google


def test_teams_sin_teams_en_la_cuenta_no_inventa_enlace(cliente, teams):
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    teams["conferencing"] = None
    datos = cliente.post("/api/apps/meet/reuniones", json={"con": "teams"}).json()
    assert datos["enlace"] == "" and "no tiene Teams" in datos["aviso"]


def test_teams_sin_outlook_y_solo_outlook(google, teams, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = _entrar("la-del-admin")
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    r = c.post("/api/apps/meet/reuniones", json={"con": "teams"})
    assert r.status_code == 400 and "Outlook" in r.json()["error"] and teams["creados"] == []
    # solo Outlook: sin pedir nada, sale Teams
    integraciones.desconectar("admin", "gmail")
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    assert c.get("/api/apps/meet/estado").json()["plataformas"] == ["teams"]
    assert c.post("/api/apps/meet/reuniones", json={}).json()["plataforma"] == "teams"


def test_la_lista_marca_teams_por_el_proveedor_de_zernio(cliente, google, monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    monkeypatch.setattr(zernio, "eventos", lambda *a: [
        {"id": "o1", "title": "Teams raro", "start": _iso(5), "end": _iso(35),
         "conferencing": {"provider": "teams", "url": "https://aka.ms/xyz"}, "organizer": {"email": "otro@contoso.com"}},
        {"id": "o2", "title": "Meet desde Outlook", "start": _iso(40), "end": _iso(70),
         "conferencing": {"provider": "google_meet", "url": "https://meet.google.com/aaa-bbbb-ccc"}}])
    datos = cliente.get("/api/apps/meet/reuniones").json()["reuniones"]
    assert [(r["id"], r["plataforma"], r["soy_organizador"]) for r in datos] == [("o1", "teams", False), ("o2", "meet", False)]


def test_la_herramienta_crea_teams_si_lo_pide(google, teams):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    texto, adjuntos = _herramienta("crear_videollamada", {"plataforma": "teams"})
    assert "Teams" in texto and adjuntos[0]["url"].startswith("https://teams.microsoft.com/")
    assert len(teams["creados"]) == 1 and _creados(google) == []
    texto, _ = _herramienta("crear_videollamada", {})   # con las dos, sin pedir: Meet
    assert "Meet" in texto and len(_creados(google)) == 1
    teams["conferencing"] = None
    texto, adjuntos = _herramienta("crear_videollamada", {"plataforma": "teams"})
    assert "no tiene Teams" in texto and adjuntos == []


def test_la_herramienta_teams_con_invitados_va_por_confirmar_reunion(google, teams):
    integraciones.guardar_outlook("admin", "acc-1", "yo@contoso.com")
    texto, _ = _herramienta("crear_videollamada", {"plataforma": "teams", "invitados": "p@x.com"})
    assert "Teams listo para crear" in texto and teams["creados"] == []
    texto, adjuntos = _herramienta("confirmar_reunion", {})
    assert teams["creados"][0]["invitados"] == ["p@x.com"]
    assert adjuntos and adjuntos[0]["url"].startswith("https://teams.microsoft.com/")


def test_la_herramienta_teams_sin_outlook(google):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    assert "conecta tu Outlook" in _herramienta("crear_videollamada", {"plataforma": "teams"})[0]


# ---------------------------------------------------------------- grabar con el bot

def test_grabar_es_la_misma_reunion_que_el_aviso(cliente, monkeypatch):
    pedidos = []
    monkeypatch.setattr(bot_meet, "configurado", lambda: True)
    monkeypatch.setattr(bot_meet, "agendar", lambda *a: pedidos.append(a))
    inicio, fin = _iso(30), _iso(60)
    r = cliente.post("/api/apps/meet/grabar", json={"enlace": "https://meet.google.com/aaa-bbbb-ccc",
                                                    "titulo": "Revisión", "inicio": inicio, "fin": fin})
    assert r.status_code == 200 and "grabar" in r.json()["mensaje"]
    assert len(pedidos) == 1 and pedidos[0][1] == "https://meet.google.com/aaa-bbbb-ccc"
    # el aviso previo arma el mismo evento (hora en la zona de la persona): no hay segundo bot
    zona = meet._zona("admin")
    from backend import reuniones
    otra = reuniones.proponer("admin", {"title": "Revisión", "start": datetime.fromisoformat(inicio).astimezone(zona).isoformat(),
                                        "end": fin, "conferencing": {"url": "https://meet.google.com/aaa-bbbb-ccc"}})
    assert [x["id"] for x in rd.en_curso_de("admin")] == [otra["id"]]
    assert cliente.post("/api/apps/meet/grabar", json={"enlace": "https://teams.microsoft.com/l/x", "inicio": inicio,
                                                       "fin": fin}).status_code == 400


def test_grabar_sin_bot(cliente):
    r = cliente.post("/api/apps/meet/grabar", json={"enlace": "https://meet.google.com/aaa-bbbb-ccc",
                                                    "inicio": _iso(5), "fin": _iso(30)})
    assert r.status_code == 400 and "bot" in r.json()["error"]


# ---------------------------------------------------------------- la herramienta crear_videollamada

def _herramienta(nombre, argumentos, usuario="admin"):
    return herramientas.ejecutar_completo(nombre, json.dumps(argumentos), usuario)


def test_crear_videollamada_solo_para_mi_lo_crea_de_una_con_boton(google):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    texto, adjuntos = _herramienta("crear_videollamada", {})
    assert "videollamada de Meet" in texto and "https://meet.google.com/abc-defg-hij" in texto
    assert adjuntos == [{"tipo": "meet", "titulo": "Reunión rápida", "url": "https://meet.google.com/abc-defg-hij"}]
    ((_, _, _, cuerpo, token),) = _creados(google)
    assert token == "tok-r-admin" and "attendees" not in cuerpo
    assert confirmacion.pendientes("admin") == []


def test_crear_videollamada_con_invitados_pregunta_una_vez_y_confirmar_reunion_lo_crea(google):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    integraciones.guardar_gmail("ana", "ana@gmail.com", "r-ana", "1")
    texto, adjuntos = _herramienta("crear_videollamada", {"invitados": "Ana <ana@x.com>", "titulo": "Precios"})
    assert _creados(google) == [] and adjuntos == []
    assert "ana@x.com" in texto and "pregunta UNA sola vez" in texto and "confirmar_reunion" in texto
    assert [h for _, h in confirmacion.pendientes("admin")] == ["confirmar_reunion"]
    assert confirmacion.pendientes("ana") == []   # el borrador es de quien lo pidio
    assert "pendiente" in _herramienta("confirmar_reunion", {}, "ana")[0]
    texto, adjuntos = _herramienta("confirmar_reunion", {})
    assert "https://meet.google.com/abc-defg-hij" in texto
    assert adjuntos == [{"tipo": "meet", "titulo": "Entrar a la reunión", "url": "https://meet.google.com/abc-defg-hij"}]
    ((_, _, params, cuerpo, token),) = _creados(google)
    assert token == "tok-r-admin" and cuerpo["summary"] == "Precios" and params["sendUpdates"] == "all"
    assert cuerpo["attendees"] == [{"email": "ana@x.com"}]
    assert cuerpo["conferenceData"]["createRequest"]["conferenceSolutionKey"] == {"type": "hangoutsMeet"}
    assert _herramienta("confirmar_reunion", {})[1] == []   # un si repetido no crea otra


def test_crear_videollamada_con_nombres_sin_correo_pide_buscarlos(google):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    texto, _ = _herramienta("crear_videollamada", {"invitados": "Ana y Pedro"})
    assert "buscar_contacto" in texto and _creados(google) == []


def test_crear_videollamada_para_luego_y_sin_google(google):
    texto, _ = _herramienta("crear_videollamada", {})
    assert "Conecta" in texto and _creados(google) == []
    integraciones.guardar_gmail("admin", "yo@gmail.com", "r-admin", "1")
    manana = (datetime.now(meet._zona("admin")) + timedelta(days=1)).strftime("%Y-%m-%d")
    assert "Falta la hora" in _herramienta("crear_videollamada", {"inicio": manana})[0]
    texto, adjuntos = _herramienta("crear_videollamada", {"inicio": f"{manana} 15:00", "duracion": "60"})
    assert "videollamada de Meet" in texto and adjuntos
    ((_, _, _, cuerpo, _),) = _creados(google)
    inicio = datetime.fromisoformat(cuerpo["start"]["dateTime"])
    assert inicio.strftime("%Y-%m-%d %H:%M") == f"{manana} 15:00"
    assert datetime.fromisoformat(cuerpo["end"]["dateTime"]) - inicio == timedelta(hours=1)


def test_la_herramienta_y_el_prompt(google):
    nombres = {e["name"] for e in herramientas.esquemas()}
    assert {"crear_videollamada", "preparar_reunion", "confirmar_reunion"} <= nombres
    esquema = herramientas.REGISTRO["crear_videollamada"]["esquema"]
    assert esquema["parameters"]["required"] == [] and "usuario" not in esquema["parameters"]["properties"]
    from backend import acceso
    assert "crear_videollamada" in cerebro.instrucciones(acceso.por_defecto())


def test_confirmar_reunion_de_teams_tambien_trae_boton():
    texto, adjuntos = meet.con_boton("Creada. Enlace de Teams: https://teams.microsoft.com/l/meetup-join/19%3a.")
    assert adjuntos == [{"tipo": "meet", "titulo": "Entrar a la reunión", "url": "https://teams.microsoft.com/l/meetup-join/19%3a"}]
    assert meet.con_boton("No hay una reunion pendiente.")[1] == []
