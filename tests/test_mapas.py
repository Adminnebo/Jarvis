"""mapas.py: el estimado sin clave y Google simulado (nunca la API real)."""

import httpx
import pytest

from backend import consumo, mapas

CASA = mapas.Punto(18.4861, -69.9312)      # Santo Domingo, cerca de la 27
BANCO = mapas.Punto(18.4655, -69.9395)     # ~2.4 km en linea recta


@pytest.fixture(autouse=True)
def sin_clave(monkeypatch):
    monkeypatch.delenv("JARVIS_MAPS_KEY", raising=False)
    monkeypatch.delenv("JARVIS_MAPAS_PROVEEDOR", raising=False)
    mapas.olvidar_cache()


def test_sin_clave_el_proveedor_es_el_estimado():
    assert mapas.proveedor() == "estimado"
    assert mapas.describir() == {"proveedor": "estimado", "busca_direcciones": False, "con_trafico": False}


def test_estimado_es_conservador():
    tr = mapas.trayecto(CASA, BANCO, "carro")
    recta = mapas.distancia_m(CASA, BANCO)
    assert 2200 < recta < 2600
    assert tr.fuente == "estimado" and not tr.con_trafico
    # 2.4 km x 1.6 a 22 km/h + 8 min: unos 19 min. Nunca menos que ir derecho a 40 km/h.
    assert 15 <= tr.minutos <= 25
    assert tr.minutos > recta / 1000 / 40 * 60
    assert mapas.trayecto(CASA, BANCO, "caminando").minutos > tr.minutos


def test_coordenadas_y_enlaces_sin_proveedor():
    assert mapas.coordenadas_en("18.4655, -69.9395") == mapas.Punto(18.4655, -69.9395)
    p = mapas.coordenadas_en("https://www.google.com/maps/place/Banco/@18.4655,-69.9395,17z/data=x")
    assert (p.lat, p.lon) == (18.4655, -69.9395)
    p = mapas.coordenadas_en("https://maps.google.com/?q=18.47,-69.93")
    assert (p.lat, p.lon) == (18.47, -69.93)
    assert mapas.coordenadas_en("Banco Popular de la 27") is None
    assert mapas.geocodificar("Banco Popular de la 27") is None   # sin clave no se busca


def _google(monkeypatch, respuestas, pedidos):
    def responder(p: httpx.Request) -> httpx.Response:
        pedidos.append(p)
        return respuestas[p.url.host]
    transporte = httpx.MockTransport(responder)
    monkeypatch.setattr(mapas, "_http", lambda: httpx.Client(transport=transporte))
    monkeypatch.setenv("JARVIS_MAPS_KEY", "clave-de-prueba")


def test_google_geocodifica_y_calcula_con_trafico_y_anota_el_gasto(monkeypatch):
    pedidos = []
    _google(monkeypatch, {
        "maps.googleapis.com": httpx.Response(200, json={"status": "OK", "results": [
            {"formatted_address": "Banco Popular, Av. 27 de Febrero", "geometry": {"location": {"lat": 18.4655, "lng": -69.9395}}}]}),
        "routes.googleapis.com": httpx.Response(200, json={"routes": [{"duration": "1530s", "distanceMeters": 4100}]}),
    }, pedidos)
    assert mapas.proveedor() == "google"
    p = mapas.geocodificar("Banco Popular de la 27", cerca=CASA)
    assert (p.lat, p.lon, p.nombre) == (18.4655, -69.9395, "Banco Popular, Av. 27 de Febrero")
    assert pedidos[0].url.params["region"] == "do" and "bounds" in pedidos[0].url.params
    tr = mapas.trayecto(CASA, BANCO, "carro")
    assert (tr.minutos, tr.metros, tr.fuente, tr.con_trafico) == (26, 4100, "google", True)
    ruta = pedidos[1]
    assert ruta.headers["x-goog-api-key"] == "clave-de-prueba"
    assert b'"TRAFFIC_AWARE"' in ruta.content and b'"DRIVE"' in ruta.content
    # Dentro de 10 minutos y a menos de ~100 m, la misma ruta no se vuelve a pagar.
    assert mapas.trayecto(mapas.Punto(18.4862, -69.9313), BANCO, "carro").minutos == 26
    assert len(pedidos) == 2
    gastos = [r for r in consumo.todos() if r["modo"] == "mapas"]
    assert sorted(r["modelo"] for r in gastos) == ["google-geocoding", "google-routes-pro"]
    assert sorted(r["costo"] for r in gastos) == [0.005, 0.01]


def test_si_google_falla_queda_el_estimado_y_no_se_filtra_la_clave(monkeypatch, capsys):
    pedidos = []
    _google(monkeypatch, {"routes.googleapis.com": httpx.Response(500, json={})}, pedidos)
    tr = mapas.trayecto(CASA, BANCO, "carro")
    assert tr.fuente == "estimado"

    def caida(p):
        raise httpx.ConnectError("sin red", request=p)
    monkeypatch.setattr(mapas, "_http", lambda: httpx.Client(transport=httpx.MockTransport(caida)))
    with pytest.raises(mapas.ErrorMapas) as error:
        mapas.geocodificar("Agora Mall")
    assert "clave-de-prueba" not in str(error.value) and error.value.__cause__ is None
    assert "clave-de-prueba" not in capsys.readouterr().out


def test_pagar_false_no_llama_a_google(monkeypatch):
    pedidos = []
    _google(monkeypatch, {}, pedidos)
    assert mapas.trayecto(CASA, BANCO, "carro", pagar=False).fuente == "estimado"
    assert pedidos == []


def test_forzar_estimado_aunque_haya_clave(monkeypatch):
    monkeypatch.setenv("JARVIS_MAPS_KEY", "x")
    monkeypatch.setenv("JARVIS_MAPAS_PROVEEDOR", "estimado")
    assert mapas.proveedor() == "estimado"
