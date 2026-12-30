"""Outlook dentro de la vista de calendario: Zernio de mentira (nada sale a internet)."""

import json
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import apps_calendario, gmail, google_calendario, integraciones, rutas_apps_calendario, zernio
from backend import apps_calendario_outlook as aco
from backend.main import app

API = "/api/apps/calendario"
RANGO = {"desde": "2026-11-22T00:00:00-04:00", "hasta": "2026-11-29T00:00:00-04:00"}


def evento(id_="ev1", **extra):
    return {"id": id_, "title": "Revisión de obra", "start": "2026-11-24T09:00:00-04:00",
            "end": "2026-11-24T10:00:00-04:00", "allDay": False, "status": "confirmed",
            "organizer": {"email": "ana@contoso.com"}, "participants": [], **extra}


@pytest.fixture
def zer(monkeypatch):
    """Zernio de mentira: anota los pedidos y contesta con lo que diga `estado`."""
    monkeypatch.setenv("ZERNIO_API_KEY", "clave")
    monkeypatch.delenv("MICROSOFT_JARVIS_CLIENT_ID", raising=False)
    estado = {"pedidos": [], "falla": None, "eventos": [evento()], "extra": {}, "uno": {}, "malos": set(),
              "calendarios": [{"id": "c2", "name": "Equipo", "primary": False, "readOnly": True},
                              {"id": "c1", "name": "Calendario", "primary": True, "readOnly": False}]}

    def responder(r: httpx.Request) -> httpx.Response:
        ruta = unquote(r.url.path).split("/calendar/")[1]
        cuerpo = json.loads(r.content) if r.content else {}
        estado["pedidos"].append((r.method, ruta, dict(r.url.params), cuerpo))
        if estado["falla"]:
            return httpx.Response(estado["falla"][0], json={"error": "no", "code": estado["falla"][1]})
        if ruta == "calendars":
            return httpx.Response(200, json={"data": estado["calendarios"]})
        if ruta == "events" and r.method == "GET":
            if r.url.params["calendarId"] in estado["malos"]:
                return httpx.Response(502, json={"error": "no"})
            propios = estado["eventos"] if r.url.params["calendarId"] == "c1" else []
            return httpx.Response(200, json={"data": propios, **estado["extra"]})
        if r.method == "GET":
            return httpx.Response(200, json={"data": estado["uno"][ruta.split("/")[1]]})
        if r.method == "DELETE":
            return httpx.Response(200, json={"data": {"deleted": True}})
        return httpx.Response(200, json={"data": evento("nuevo", **{k: v for k, v in cuerpo.items() if k in ("title", "start", "end")})})

    monkeypatch.setattr(zernio, "_http", lambda: httpx.Client(transport=httpx.MockTransport(responder)))
    return estado


@pytest.fixture
def cliente(monkeypatch, zer):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "secreto")
    rutas_apps_calendario._cache_calendarios.clear()
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    integraciones.guardar_outlook("admin", "acc-o1", "ana@contoso.com")
    return c


@pytest.fixture
def con_google(cliente, monkeypatch):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "refresh-1", "100")
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.CALENDARIO, gmail.CALENDARIOS})
    monkeypatch.setattr(apps_calendario, "calendarios", lambda t: [
        {"id": "yo@gmail.com", "nombre": "yo", "principal": True, "puede_editar": True}])
    monkeypatch.setattr(apps_calendario, "eventos_de", lambda t, c, d, h, fallidos=None: [{"id": "g1"}])
    return cliente


def escrituras(zer):
    return [p for p in zer["pedidos"] if p[0] != "GET"]


# ---------------------------------------------------------------- solo Outlook

def test_solo_con_outlook_no_pide_google(cliente):
    datos = cliente.get(f"{API}/estado").json()
    assert datos["conectado"] and datos["lista"] and datos["fallas"] == []
    assert datos["cuentas"] == [{"id": "outlook", "nombre": "Outlook", "cuenta": "ana@contoso.com"}]
    listas = cliente.get(f"{API}/calendarios").json()
    assert [(c["id"], c["cuenta"], c["puede_editar"]) for c in listas["calendarios"]] == [
        ("o:c1", "outlook", True), ("o:c2", "outlook", False)]
    assert len({c["color"] for c in listas["calendarios"]}) == 2
    (e,) = cliente.get(f"{API}/eventos", params=RANGO).json()["eventos"]
    assert e["cuenta"] == "outlook" and e["calendario"] == "o:c1" and e["puede_editar"]


def test_gmail_sin_permiso_de_calendario_no_estorba(cliente, monkeypatch):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "refresh-1", "100")
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    datos = cliente.get(f"{API}/estado").json()
    assert [c["id"] for c in datos["cuentas"]] == ["outlook"] and datos["fallas"] == [] and "reconectar" not in datos
    assert cliente.get(f"{API}/calendarios").json()["fallas"] == []


# ---------------------------------------------------------------- las dos cuentas

def test_con_las_dos_se_juntan(con_google):
    assert [c["id"] for c in con_google.get(f"{API}/estado").json()["cuentas"]] == ["google", "outlook"]
    r = con_google.get(f"{API}/eventos", params=RANGO).json()
    assert [(e["id"], e["cuenta"]) for e in r["eventos"]] == [("g1", "google"), ("ev1", "outlook")]
    assert r["fallas"] == []


def test_una_cuenta_sin_calendarios_a_la_vista_no_se_consulta(con_google, zer):
    r = con_google.get(f"{API}/eventos", params={**RANGO, "calendarios": "yo@gmail.com"}).json()
    assert [e["id"] for e in r["eventos"]] == ["g1"] and zer["pedidos"] == []


def test_si_falla_outlook_sale_google_y_se_dice(con_google, zer):
    zer["falla"] = (502, None)
    r = con_google.get(f"{API}/eventos", params=RANGO)
    assert r.status_code == 200 and [e["id"] for e in r.json()["eventos"]] == ["g1"]
    (falla,) = r.json()["fallas"]
    assert falla["cuenta"] == "outlook" and falla["nombre"] == "Outlook" and falla["enlace"] is None


def test_si_falla_google_sale_outlook_y_se_dice(con_google, monkeypatch):
    def cae(*a, **k):
        raise google_calendario.ErrorGoogleCalendario("cayo", 500)
    monkeypatch.setattr(apps_calendario, "eventos_de", cae)
    r = con_google.get(f"{API}/eventos", params=RANGO).json()
    assert [e["id"] for e in r["eventos"]] == ["ev1"] and [f["cuenta"] for f in r["fallas"]] == ["google"]


def test_si_fallan_las_dos_sale_el_error(con_google, zer, monkeypatch):
    zer["falla"] = (502, None)
    monkeypatch.setattr(apps_calendario, "calendarios", lambda t: (_ for _ in ()).throw(
        google_calendario.ErrorGoogleCalendario("cayo", 500)))
    assert con_google.get(f"{API}/calendarios").status_code == 502


def test_google_retirado_se_avisa_sin_tapar_outlook(con_google, monkeypatch):
    def revocado(r):
        raise gmail.ErrorGmail("no", revocado=True)
    monkeypatch.setattr(gmail, "token_de_acceso", revocado)
    for _ in range(2):   # al notarlo y tambien al volver a entrar
        datos = con_google.get(f"{API}/estado").json()
        assert datos["conectado"] and [c["id"] for c in datos["cuentas"]] == ["outlook"]
        assert datos["fallas"][0]["cuenta"] == "google" and datos["fallas"][0]["enlace"]


def test_sin_permiso_de_calendario_outlook_no_pierde_el_correo(con_google, zer):
    zer["falla"] = (412, "account_scope_missing")
    r = con_google.get(f"{API}/calendarios").json()
    assert r["fallas"][0]["enlace"] == "/integraciones/outlook/conectar"
    assert integraciones.conexion("admin", "outlook")["estado"] == "conectado"


def test_un_calendario_que_falla_se_nombra(cliente, zer):
    zer["malos"] = {"c2"}
    r = cliente.get(f"{API}/eventos", params=RANGO).json()
    assert [e["id"] for e in r["eventos"]] == ["ev1"] and "«Equipo»" in r["fallas"][0]["mensaje"]


def test_lectura_vieja_se_avisa(cliente, zer):
    zer["extra"] = {"stale": True, "asOf": "2026-11-22T10:00:00Z"}
    r = cliente.get(f"{API}/eventos", params=RANGO).json()
    assert len(r["eventos"]) == 1 and "último" in r["fallas"][0]["mensaje"]


# ---------------------------------------------------------------- la forma del evento

def test_normaliza():
    e = aco._normalizar(evento(
        conferencing={"provider": "teams", "url": "https://teams.example/x"}, masterEventId="madre",
        reminders={"overrides": [{"method": "popup", "minutes": 15}]}, organizer={"email": "luis@x.com"},
        participants=[{"email": "luis@x.com", "organizer": True, "status": "accepted"},
                      {"email": "ana@contoso.com", "self": True, "status": "pending"},
                      {"email": "sala@contoso.com", "resource": True}]), "o:c1", True, "ana@contoso.com")
    assert e["meet"] == "https://teams.example/x" and e["video"] == "Teams" and e["descripcion_fija"]
    assert e["mi_respuesta"] == "pendiente" and not e["soy_organizador"] and not e["puede_editar"]
    assert len(e["invitados"]) == 2 and e["recurrente"] == "madre" and e["aviso_min"] == 15


def test_todo_el_dia_y_cancelados(cliente, zer):
    zer["eventos"] = [evento("dia", allDay=True, start="2026-11-24", end="2026-11-25"), evento("no", status="cancelled")]
    (e,) = cliente.get(f"{API}/eventos", params=RANGO).json()["eventos"]
    assert e["todo_el_dia"] and (e["inicio"], e["fin"]) == ("2026-11-24", "2026-11-25")


def test_calendario_de_feriados(cliente, zer):
    zer["calendarios"].append({"id": "c3", "name": "Días festivos de Ejemplo", "readOnly": True})
    marcas = {c["id"]: c["feriados"] for c in cliente.get(f"{API}/calendarios").json()["calendarios"]}
    assert marcas == {"o:c1": False, "o:c2": False, "o:c3": True}


# ---------------------------------------------------------------- escribir

def test_crear_con_teams(cliente, zer):
    r = cliente.post(f"{API}/eventos", json={
        "calendario": "o:c1", "titulo": "Visita", "inicio": "2026-11-24T13:00:00Z", "fin": "2026-11-24T14:00:00Z",
        "meet": True, "aviso_min": 10, "descripcion": "a < b\nc", "invitados": ["luis@x.com"]}).json()
    assert r["id"] == "nuevo" and r["cuenta"] == "outlook"
    ((_, ruta, _, cuerpo),) = escrituras(zer)
    assert ruta == "events" and cuerpo["calendarId"] == "c1" and cuerpo["conferencing"] == "teams"
    assert cuerpo["description"] == "a &lt; b<br>c" and cuerpo["participants"] == [{"email": "luis@x.com"}]
    assert cuerpo["reminders"]["overrides"] == [{"method": "popup", "minutes": 10}] and cuerpo["timezone"]


def test_no_escribe_donde_no_puede(cliente, zer):
    datos = {"titulo": "x", "inicio": "2026-11-24T13:00:00Z", "fin": "2026-11-24T14:00:00Z"}
    for calendario in ("o:c2", "o:ajeno"):
        assert cliente.post(f"{API}/eventos", json={**datos, "calendario": calendario}).status_code == 403
        assert cliente.patch(f"{API}/eventos/{calendario}/e", json={"titulo": "y"}).status_code == 403
        assert cliente.delete(f"{API}/eventos/{calendario}/e").status_code == 403
    assert escrituras(zer) == []


def test_cambiar_solo_lo_que_vino(cliente, zer):
    cliente.patch(f"{API}/eventos/o:c1/AAk=", json={"titulo": "Otro"})
    assert escrituras(zer) == [("PATCH", "events/AAk=", {}, {"accountId": "acc-o1", "calendarId": "c1", "title": "Otro"})]


def test_invitados_conserva_salas_y_opcionales(cliente, zer):
    zer["uno"]["ev1"] = evento(participants=[
        {"email": "ana@contoso.com", "self": True}, {"email": "sala@contoso.com", "resource": True},
        {"email": "luis@x.com", "optional": True}, {"email": "fuera@x.com"}])
    cliente.patch(f"{API}/eventos/o:c1/ev1", json={"invitados": ["ana@contoso.com", "luis@x.com", "nuevo@x.com"]})
    assert escrituras(zer)[0][3]["participants"] == [
        {"email": "luis@x.com", "optional": True}, {"email": "nuevo@x.com"}, {"email": "sala@contoso.com", "resource": True}]


def test_no_borra_el_enlace_de_teams(cliente, zer):
    zer["uno"]["ev1"] = evento(conferencing={"provider": "teams", "url": "https://teams.example/x"})
    r = cliente.patch(f"{API}/eventos/o:c1/ev1", json={"descripcion": "otra"})
    assert r.status_code == 400 and escrituras(zer) == []


@pytest.fixture
def serie(zer):
    zer["uno"] = {"rep": evento("rep", masterEventId="madre", start="2026-11-24T09:00:00-04:00", end="2026-11-24T10:00:00-04:00"),
                  "madre": evento("madre", start="2026-11-03T09:00:00-04:00", end="2026-11-03T10:00:00-04:00")}
    return zer


def test_cambiar_la_serie_corre_la_madre(cliente, serie):
    cliente.patch(f"{API}/eventos/o:c1/rep?todos=1", json={"inicio": "2026-11-24T15:30:00Z", "fin": "2026-11-24T17:00:00Z"})
    ((_, ruta, _, cuerpo),) = escrituras(serie)
    assert ruta == "events/madre"
    assert (cuerpo["start"], cuerpo["end"]) == ("2026-11-03T11:30:00-04:00", "2026-11-03T13:00:00-04:00")


def test_la_serie_no_cambia_de_dia(cliente, serie):
    r = cliente.patch(f"{API}/eventos/o:c1/rep?todos=1", json={"inicio": "2026-11-25T13:00:00Z", "fin": "2026-11-25T14:00:00Z"})
    assert r.status_code == 400 and "otro día" in r.json()["error"] and escrituras(serie) == []


def test_borrar_uno_o_la_serie(cliente, serie):
    cliente.delete(f"{API}/eventos/o:c1/rep")
    cliente.delete(f"{API}/eventos/o:c1/rep?todos=1")
    assert [p[1] for p in escrituras(serie)] == ["events/rep", "events/madre"]


def test_responder(cliente, zer):
    assert cliente.post(f"{API}/eventos/o:c2/ev1/respuesta", json={"respuesta": "quizas"}).json() == {"mi_respuesta": "quizas"}
    assert escrituras(zer)[0][3]["status"] == "tentative"
    assert cliente.post(f"{API}/eventos/o:c1/ev1/respuesta", json={"respuesta": "tal vez"}).status_code == 400
