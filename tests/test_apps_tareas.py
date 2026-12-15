"""La pestaña Tareas (/apps/tareas): Google Tasks simulado, nunca una cuenta real."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import gmail, google_tareas, integraciones
from backend.main import app


@pytest.fixture
def google(monkeypatch):
    """Tasks API simulada con estado: listas, tareas y lo que se pidio."""
    datos = {
        "listas": [{"id": "L1", "title": "Mis tareas"}, {"id": "L2", "title": "JH"}],
        "tareas": {
            "L1": [
                {"id": "t1", "title": "Llamar a Jefferson", "status": "needsAction", "position": "002"},
                {"id": "t2", "title": "Pagar luz", "status": "needsAction", "position": "001",
                 "due": "2026-12-10T00:00:00.000Z", "notes": "Antes del 10"},
                {"id": "t2a", "title": "Buscar factura", "status": "needsAction", "position": "001",
                 "parent": "t2"},
                {"id": "t3", "title": "Vieja", "status": "completed", "completed": "2026-12-01T10:00:00.000Z",
                 "position": "003"},
            ],
            "L2": [],
        },
        "pedidos": [], "permisos": {gmail.LEER, gmail.TAREAS}, "pagina": False,
    }

    def responder(p: httpx.Request) -> httpx.Response:
        cuerpo = json.loads(p.content) if p.content else None
        datos["pedidos"].append((p.method, p.url.path, dict(p.url.params), cuerpo))
        ruta = p.url.path.removeprefix("/tasks/v1")
        if ruta == "/users/@me/lists":
            return httpx.Response(200, json={"items": datos["listas"]})
        partes = ruta.split("/")   # ['', 'lists', L, 'tasks', (id)]
        lista = datos["tareas"].setdefault(partes[2], [])
        if p.method == "GET" and len(partes) == 4:
            if datos["pagina"] and "pageToken" not in p.url.params:
                return httpx.Response(200, json={"items": lista[:1], "nextPageToken": "p2"})
            if datos["pagina"]:
                return httpx.Response(200, json={"items": lista[1:]})
            return httpx.Response(200, json={"items": lista})
        if p.method == "POST":
            nueva = {"id": f"n{len(lista)}", "status": "needsAction", "position": "000", **cuerpo}
            lista.insert(0, nueva)
            return httpx.Response(200, json=nueva)
        t = next((t for t in lista if t["id"] == partes[4]), None)
        if t is None:
            return httpx.Response(404, json={"error": {"code": 404}})
        if p.method == "PATCH":
            for clave, valor in cuerpo.items():
                if valor is None:
                    t.pop(clave, None)
                else:
                    t[clave] = valor
            if cuerpo.get("status") == "completed":
                t["completed"] = "2026-12-15T12:00:00.000Z"
            return httpx.Response(200, json=t)
        if p.method == "DELETE":
            lista.remove(t)
            return httpx.Response(204)
        return httpx.Response(400)

    monkeypatch.setattr(google_tareas, "_cliente", httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "acceso")
    monkeypatch.setattr(gmail, "permisos", lambda r: datos["permisos"])
    return datos


@pytest.fixture
def cliente(google, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    integraciones.guardar_gmail("admin", "ana@gmail.com", "r-admin", "1")
    return c


# ---------------------------------------------------------------- google_tareas

LISTA = {"id": "L1", "titulo": "Mis tareas"}


def test_de_la_lista_trae_las_hechas_y_pone_las_subtareas_bajo_su_madre(google):
    tareas = google_tareas.de_la_lista("acceso", LISTA)
    assert [t["id"] for t in tareas] == ["t2", "t2a", "t1", "t3"]
    assert tareas[1]["padre"] == "t2" and tareas[3]["hecha"] and tareas[3]["hecha_el"] == "2026-12-01"
    (pedido,) = [p for p in google["pedidos"] if p[1].endswith("/lists/L1/tasks")]
    assert pedido[2]["showCompleted"] == "true"


def test_de_la_lista_sigue_las_paginas(google):
    google["pagina"] = True
    assert len(google_tareas.de_la_lista("acceso", LISTA)) == 4


def test_cambiar_solo_manda_lo_que_cambia(google):
    google_tareas.cambiar("acceso", "L1", "t2", titulo="  Pagar la luz ", vence="")
    cuerpo = google["pedidos"][-1][3]
    assert cuerpo == {"title": "Pagar la luz", "due": None}   # vence vacio = quitar la fecha
    t2 = next(t for t in google["tareas"]["L1"] if t["id"] == "t2")
    assert "due" not in t2


def test_desmarcar_vuelve_a_pendiente(google):
    google_tareas.cambiar("acceso", "L1", "t3", hecha=False)
    assert google["pedidos"][-1][3] == {"status": "needsAction", "completed": None}


def test_cambiar_sin_titulo_o_sin_nada(google):
    with pytest.raises(google_tareas.ErrorTareas, match="título"):
        google_tareas.cambiar("acceso", "L1", "t1", titulo="  ")
    with pytest.raises(google_tareas.ErrorTareas, match="nada"):
        google_tareas.cambiar("acceso", "L1", "t1")


def test_sin_google_lo_marca(google):
    with pytest.raises(google_tareas.ErrorTareas) as error:
        google_tareas.token("nadie")
    assert error.value.sin_google and not error.value.sin_permiso


# ---------------------------------------------------------------- rutas

def test_pagina(cliente):
    r = cliente.get("/apps/tareas")
    assert r.status_code == 200 and 'src="/apps/tareas.js"' in r.text


def test_estado_conectado(cliente):
    assert cliente.get("/api/apps/tareas/estado").json() == {"conectado": True, "cuenta": "ana@gmail.com"}


def test_estado_sin_permiso_de_tareas(cliente, google):
    google["permisos"] = {gmail.LEER}
    datos = cliente.get("/api/apps/tareas/estado").json()
    assert datos["conectado"] is False and datos["reconectar"] is True


def test_sin_google_pide_conectar(google, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    assert c.get("/api/apps/tareas/estado").json()["conectado"] is False
    r = c.get("/api/apps/tareas/listas")
    assert r.status_code == 409 and r.json()["conectar"] is True and "reconectar" not in r.json()


def test_listas_y_tareas(cliente):
    assert [x["titulo"] for x in cliente.get("/api/apps/tareas/listas").json()["listas"]] == ["Mis tareas", "JH"]
    tareas = cliente.get("/api/apps/tareas/listas/L1").json()["tareas"]
    assert [t["titulo"] for t in tareas] == ["Pagar luz", "Buscar factura", "Llamar a Jefferson", "Vieja"]
    assert tareas[0]["vence"] == "2026-12-10" and tareas[0]["notas"] == "Antes del 10"


def test_lista_ajena_no(cliente):
    r = cliente.get("/api/apps/tareas/listas/OTRA")
    assert r.status_code == 502 and "no existe" in r.json()["error"]


def test_crear_con_fecha(cliente, google):
    r = cliente.post("/api/apps/tareas/listas/L2", json={"titulo": " Cotizar bombas ", "vence": "2026-12-20"})
    assert r.status_code == 200
    t = r.json()
    assert t["titulo"] == "Cotizar bombas" and t["vence"] == "2026-12-20" and t["lista_id"] == "L2"
    assert google["pedidos"][-1][3] == {"title": "Cotizar bombas", "due": "2026-12-20T00:00:00.000Z"}


def test_crear_sin_titulo_o_fecha_mala(cliente):
    assert cliente.post("/api/apps/tareas/listas/L1", json={"titulo": "  "}).status_code == 400
    r = cliente.post("/api/apps/tareas/listas/L1", json={"titulo": "x", "vence": "mañana"})
    assert r.status_code == 502 and "2026-12-12" in r.json()["error"]


def test_marcar_editar_y_desmarcar(cliente):
    t = cliente.patch("/api/apps/tareas/listas/L1/t1", json={"hecha": True}).json()
    assert t["hecha"] and t["hecha_el"] == "2026-12-15" and t["id"] == "t1"
    t = cliente.patch("/api/apps/tareas/listas/L1/t1", json={"hecha": False, "titulo": "Llamar a Jeff",
                                                              "notas": "a las 3", "vence": "2026-12-18"}).json()
    assert not t["hecha"] and t["titulo"] == "Llamar a Jeff" and t["notas"] == "a las 3" and t["vence"] == "2026-12-18"


def test_borrar(cliente, google):
    assert cliente.delete("/api/apps/tareas/listas/L1/t1").json() == {"ok": True}
    assert all(t["id"] != "t1" for t in google["tareas"]["L1"])
    assert cliente.delete("/api/apps/tareas/listas/L1/t1").status_code == 502   # ya no existe


def test_tasks_api_apagada(cliente, google, monkeypatch):
    def apagada(p):
        return httpx.Response(403, json={"error": {"details": [{"reason": "SERVICE_DISABLED"}]}})
    monkeypatch.setattr(google_tareas, "_cliente", httpx.Client(transport=httpx.MockTransport(apagada)))
    r = cliente.get("/api/apps/tareas/listas")
    assert r.status_code == 503 and r.json()["apagado"] is True
