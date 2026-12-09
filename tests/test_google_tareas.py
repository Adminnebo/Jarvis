# tests/test_google_tareas.py
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import bot_meet, gmail, google_tareas, herramientas, integraciones, main, reuniones
from backend import reuniones_datos as rd

LISTAS = {"items": [{"id": "L1", "title": "Mis tareas"}, {"id": "L2", "title": "JH"}]}
TAREAS = {
    "L1": [{"id": "t1", "title": "Llamar a Jefferson", "status": "needsAction"},
           {"id": "t2", "title": "Pagar luz", "status": "needsAction", "due": "2026-12-10T00:00:00.000Z"}],
    "L2": [{"id": "t3", "title": "Cotizar bombas", "status": "needsAction", "notes": "Para Hayward",
            "due": "2026-12-15T00:00:00.000Z"},
           {"id": "t4", "title": "Vieja", "status": "completed"}],
}


@pytest.fixture
def google(monkeypatch):
    """Tasks API simulada; devuelve {pedidos, creadas}."""
    estado = {"pedidos": [], "creadas": [], "fallar_desde": None}

    def responder(p: httpx.Request) -> httpx.Response:
        estado["pedidos"].append(p)
        ruta = p.url.path.removeprefix("/tasks/v1")
        if ruta == "/users/@me/lists":
            return httpx.Response(200, json=LISTAS)
        partes = ruta.split("/")   # ['', 'lists', L, 'tasks', (id)]
        lista = partes[2]
        if p.method == "GET" and len(partes) == 4:
            return httpx.Response(200, json={"items": TAREAS.get(lista, [])})
        if p.method == "GET":
            t = next((t for t in TAREAS.get(lista, []) if t["id"] == partes[4]), None)
            return httpx.Response(200, json=t) if t else httpx.Response(404, json={"error": {"code": 404}})
        if p.method == "POST":
            if estado["fallar_desde"] is not None and len(estado["creadas"]) >= estado["fallar_desde"]:
                return httpx.Response(500)
            cuerpo = json.loads(p.content)
            estado["creadas"].append((lista, cuerpo))
            return httpx.Response(200, json={"id": f"n{len(estado['creadas'])}", **cuerpo})
        if p.method == "PATCH":
            estado["creadas"].append((lista, partes[4], json.loads(p.content)))
            return httpx.Response(200, json={})
        return httpx.Response(400)

    monkeypatch.setattr(google_tareas, "_cliente", httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "acceso")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER, gmail.TAREAS})
    for u in ("u1", "admin", "ana"):
        integraciones.guardar_gmail(u, f"{u}@gmail.com", f"r-{u}", "1")
    return estado


def test_pendientes_de_todas_las_listas_las_que_vencen_primero(google):
    tareas = google_tareas.pendientes("u1")
    assert [t["titulo"] for t in tareas] == ["Pagar luz", "Cotizar bombas", "Llamar a Jefferson"]
    assert tareas[0]["vence"] == "2026-12-10" and tareas[1]["lista"] == "JH"


def test_pendientes_de_una_lista_y_lista_que_no_existe(google):
    assert [t["titulo"] for t in google_tareas.pendientes("u1", "jh")] == ["Cotizar bombas"]
    with pytest.raises(google_tareas.ErrorTareas, match="Tus listas: Mis tareas, JH"):
        google_tareas.pendientes("u1", "Casa")


def test_sin_permiso_de_tareas_dice_que_toque_agregar_permisos(google, monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    texto = herramientas._tareas(herramientas._ver_tareas, "u1", "")
    assert "Agregar permisos" in texto and google["pedidos"] == []


def test_api_apagada_y_sin_google(google, monkeypatch):
    def apagada(p):
        return httpx.Response(403, json={"error": {"code": 403, "details": [{"reason": "SERVICE_DISABLED"}]}})
    monkeypatch.setattr(google_tareas, "_cliente", httpx.Client(transport=httpx.MockTransport(apagada)))
    with pytest.raises(google_tareas.ErrorTareas) as error:
        google_tareas.pendientes("u1")
    assert error.value.apagado and "Tasks API" in str(error.value)
    with pytest.raises(google_tareas.ErrorTareas, match="No tienes Google conectado"):
        google_tareas.pendientes("nadie")


def test_ver_tareas_trae_ids_y_listas(google):
    texto = herramientas._ver_tareas("u1", "")
    assert "- Pagar luz (vence 2026-12-10, lista Mis tareas) [id t2]" in texto
    assert "Cotizar bombas (vence 2026-12-15, lista JH) — Para Hayward [id t3]" in texto
    assert "Vieja" not in texto


def test_crear_espera_el_si(google):
    texto = google_tareas.preparar_crear("u1", "Mandar catálogo", "a Hayward", "2026-12-12", "JH")
    assert "«Mandar catálogo» para el 2026-12-12 en la lista «JH»" in texto and google["creadas"] == []
    assert "creé la tarea «Mandar catálogo»" in google_tareas.confirmar("u1")
    assert google["creadas"] == [("L2", {"title": "Mandar catálogo", "notes": "a Hayward",
                                         "due": "2026-12-12T00:00:00.000Z"})]
    with pytest.raises(google_tareas.ErrorTareas, match="No hay ninguna tarea pendiente"):
        google_tareas.confirmar("u1")   # un "si" repetido no crea otra


def test_crear_con_fecha_mala_o_sin_titulo(google):
    with pytest.raises(google_tareas.ErrorTareas, match="2026-12-12"):
        google_tareas.preparar_crear("u1", "Algo", fecha="el viernes")
    with pytest.raises(google_tareas.ErrorTareas, match="título"):
        google_tareas.preparar_crear("u1", "  ")


def test_completar_busca_la_tarea_en_sus_listas(google):
    texto = google_tareas.preparar_completar("u1", "t3")
    assert "«Cotizar bombas» (lista JH)" in texto
    assert "quedó como hecha" in google_tareas.confirmar("u1")
    assert google["creadas"] == [("L2", "t3", {"status": "completed"})]
    with pytest.raises(google_tareas.ErrorTareas, match="No encontre esa tarea"):
        google_tareas.preparar_completar("u1", "zz")


def test_las_herramientas_estan_en_el_catalogo(monkeypatch):
    monkeypatch.setattr(gmail, "configurado", lambda: True)
    nombres = set(herramientas.REGISTRO)
    assert {"ver_tareas", "crear_tarea", "completar_tarea", "confirmar_tarea"} <= nombres


# ---------------------------------------------------------------- el boton de la reunion

EVENTO = {"id": "e1", "title": "Ventas", "start": "2026-12-01T14:00:00-04:00",
          "end": "2026-12-01T15:00:00-04:00", "conferencing": {"url": "https://meet.google.com/abc-defg-hij"}}


@pytest.fixture
def reunion(monkeypatch):
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "x" * 40)
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_ANA", "la-de-ana")
    monkeypatch.setattr(bot_meet, "configurado", lambda: True)
    monkeypatch.setattr(bot_meet, "agendar", lambda *a: None)
    r = reuniones.proponer("admin", EVENTO)
    reuniones.pedir("admin", r["id"])
    rd.actualizar(r["id"], estado="lista", resumen="Se habló de precios.", nombres={"Hablante 1": "Lucas"},
                  tareas=[{"quien": "Hablante 1", "que": "Mandar la cotización", "cuando": "el viernes"},
                          {"quien": "?", "que": "Revisar inventario"}])
    return r["id"]


def entrar(clave):
    c = TestClient(main.app)
    c.post("/acceso", data={"clave": clave}, follow_redirects=False)
    return c


def test_boton_manda_las_tareas_una_sola_vez(google, reunion):
    c = entrar("la-del-admin")
    assert c.get(f"/api/reuniones/{reunion}").json()["tareas_google"] == []
    r = c.post(f"/api/reuniones/{reunion}/tareas-google")
    assert r.status_code == 200 and r.json()["mensaje"] == "Listo: mandé 2 tareas a tu Google Tasks."
    primera, segunda = (cuerpo for _, cuerpo in google["creadas"])
    assert primera["title"] == "Lucas: Mandar la cotización"   # con el nombre puesto, no "Hablante 1"
    assert primera["notes"].startswith("Para: el viernes\nDe la reunión «Ventas» del 2026-12-01")
    assert primera["notes"].endswith(f"/apps/reuniones#{reunion}")
    assert segunda["title"] == "Revisar inventario"
    assert c.get(f"/api/reuniones/{reunion}").json()["tareas_google"] == [0, 1]
    otra = c.post(f"/api/reuniones/{reunion}/tareas-google").json()
    assert otra["mensaje"] == "Ya estaban todas en tu Google Tasks." and len(google["creadas"]) == 2


def test_boton_si_google_falla_a_la_mitad_quedan_anotadas_las_que_entraron(google, reunion):
    google["fallar_desde"] = 1
    c = entrar("la-del-admin")
    r = c.post(f"/api/reuniones/{reunion}/tareas-google")
    assert r.status_code == 502 and "Mandé 1" in r.json()["error"] and r.json()["mandadas"] == [0]
    google["fallar_desde"] = None
    assert c.post(f"/api/reuniones/{reunion}/tareas-google").json()["creadas"] == 1
    assert [cuerpo["title"] for _, cuerpo in google["creadas"]] == ["Lucas: Mandar la cotización", "Revisar inventario"]


def test_boton_sin_permiso_y_de_otra_persona(google, reunion, monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    r = entrar("la-del-admin").post(f"/api/reuniones/{reunion}/tareas-google")
    assert r.status_code == 409 and "Agregar permisos" in r.json()["error"]
    assert entrar("la-de-ana").post(f"/api/reuniones/{reunion}/tareas-google").status_code == 404
    assert google["creadas"] == []
