"""Las tareas del equipo en el Monitor (tareas_monitor.py). Nada sale a internet: el Monitor es falso."""

import json

import httpx
import pytest

from backend import acceso, cerebro, herramientas, tareas_monitor

ANA = acceso.Usuario("sb-ana", "Ana Perez", "usuario")
OTRO = acceso.Usuario("sb-otro", "Pedro Ruiz", "usuario")


def _t(id_, titulo, columna="pendiente", responsable=None, **mas):
    return {"id": id_, "titulo": titulo, "descripcion": "", "columna": columna, "prioridad": "media", "vence": None,
            "responsable": responsable, "proyecto": None, **mas}


@pytest.fixture
def monitor(monkeypatch):
    estado = {"pedidos": [], "falla": {}, "tareas": [
        _t("t1", "Revisar los pagos de enero", responsable="u1"), _t("t2", "Llamar al proveedor de cable"),
        _t("t3", "Llamar al proveedor de tubos"), _t("t4", "Subir catálogo", "hecha", "u2")]}

    def responder(pedido):
        assert pedido.headers["x-api-key"] == "clave-de-prueba"
        b = json.loads(pedido.content)
        estado["pedidos"].append(b)
        if b["accion"] in estado["falla"]:
            return estado["falla"][b["accion"]]()
        if b["accion"] == "ver":
            return httpx.Response(200, json={"ok": True, "hoy": "2027-01-05", "tareas": estado["tareas"],
                                             "usuarios": [{"id": "u1", "nombre": "Ana Pérez"}, {"id": "u2", "nombre": "Luis Gil"},
                                                          {"id": "u3", "nombre": "Luisa Mora"}],
                                             "proyectos": [{"id": "p1", "nombre": "Web nueva"}]})
        if b["accion"] == "crear":
            t = _t("n1", **{"columna": "pendiente", **b["tarea"]})
            estado["tareas"].append(t)
        else:
            t = next(x for x in estado["tareas"] if x["id"] == b["id"])
            t.update(b.get("cambios") or {"columna": b["columna"]})
        return httpx.Response(200, json={"ok": True, "tarea": t})

    monkeypatch.setenv("JARVIS_MONITOR_TAREAS_CLAVE", "clave-de-prueba")
    monkeypatch.setenv("JARVIS_MONITOR_TAREAS_USUARIOS", "sb-ana, sb-luis")
    monkeypatch.setattr(tareas_monitor, "_cliente", lambda: httpx.Client(transport=httpx.MockTransport(responder)))
    return estado


def _usar(nombre, usuario=ANA, **argumentos):
    return herramientas.ejecutar_completo(nombre, json.dumps(argumentos), usuario.id, usuario)[0]


def _escritos(monitor):
    return [p for p in monitor["pedidos"] if p["accion"] != "ver"]


def test_solo_para_la_lista(monitor, monkeypatch):
    def ofrecidas(usuario):
        return {h.get("name") for h in cerebro.catalogo_de_herramientas(False, usuario)} & set(tareas_monitor.HERRAMIENTAS)

    assert ofrecidas(ANA) == set(tareas_monitor.HERRAMIENTAS)
    assert not ofrecidas(OTRO) and not ofrecidas(None)
    assert "crear_tarea_monitor" in cerebro.instrucciones(ANA)
    assert "crear_tarea_monitor" not in cerebro.instrucciones(OTRO)
    for nombre, args in (("ver_tareas_monitor", {}), ("crear_tarea_monitor", {"titulo": "x"}),
                         ("cambiar_tarea_monitor", {"tarea": "pagos", "estado": "completada"})):
        assert _usar(nombre, OTRO, **args) == tareas_monitor.SIN_ACCESO
    assert not monitor["pedidos"]
    monkeypatch.delenv("JARVIS_MONITOR_TAREAS_CLAVE")
    assert not ofrecidas(ANA)
    monkeypatch.setenv("JARVIS_MONITOR_TAREAS_CLAVE", "x")
    monkeypatch.delenv("JARVIS_MONITOR_TAREAS_USUARIOS")
    assert not ofrecidas(ANA)


def test_crea_sin_asignar_para_mi_y_para_otro(monitor):
    assert "sin asignar" in _usar("crear_tarea_monitor", titulo="Pedir cajas")
    assert "Ana Pérez" in _usar("crear_tarea_monitor", titulo="Pedir sillas", asignar_a="yo")
    assert "Luis Gil" in _usar("crear_tarea_monitor", titulo="Pedir mesas", asignar_a="luis gil", prioridad="alta",
                               vence="2027-02-01", estado="en progreso", proyecto="web")
    escritos = _escritos(monitor)
    assert [p["tarea"]["responsable"] for p in escritos] == [None, "u1", "u2"]
    assert escritos[2]["tarea"] | {"titulo": ""} == {"titulo": "", "descripcion": "", "responsable": "u2", "prioridad": "alta",
                                                     "vence": "2027-02-01", "columna": "en_curso", "proyecto": "p1"}
    assert {p["quien"] for p in escritos} == {"Ana Perez"}


def test_no_duplica_ni_adivina_a_la_persona(monitor):
    assert "Ya hay una tarea" in _usar("crear_tarea_monitor", titulo="revisar los pagos de ENERO")
    assert "No se a quien" in _usar("crear_tarea_monitor", titulo="Otra", asignar_a="Lui")      # Luis o Luisa
    assert "No se a quien" in _usar("crear_tarea_monitor", titulo="Otra", asignar_a="Marta")
    assert not _escritos(monitor)


@pytest.mark.parametrize("dicho, columna", [("completada", "hecha"), ("en revisión", "revision"), ("en progreso", "en_curso"),
                                            ("en_curso", "en_curso"), ("a revisión", "revision"), ("terminada", "hecha")])
def test_mueve_por_el_titulo(monitor, dicho, columna):
    _usar("cambiar_tarea_monitor", tarea="la de los pagos", estado=dicho)
    assert _escritos(monitor) == [{"accion": "mover", "id": "t1", "columna": columna, "quien": "Ana Perez"}]


def test_reasigna_y_mueve_en_la_misma_orden(monitor):
    salida = _usar("cambiar_tarea_monitor", tarea="proveedor de tubos", asignar_a="Luis", estado="revision")
    assert "en revision" in salida and "Luis Gil" in salida
    assert [p["accion"] for p in _escritos(monitor)] == ["editar", "mover"]
    _usar("cambiar_tarea_monitor", tarea="t3", asignar_a="nadie")
    assert _escritos(monitor)[-1]["cambios"] == {"responsable": None}


def test_si_hay_varias_pregunta_y_no_toca_nada(monitor):
    salida = _usar("cambiar_tarea_monitor", tarea="llamar al proveedor", estado="completada")
    assert "t2" in salida and "t3" in salida and "Pregunta cual" in salida
    assert "No encuentro" in _usar("cambiar_tarea_monitor", tarea="comprar un avion", estado="completada")
    assert "No conozco el estado" in _usar("cambiar_tarea_monitor", tarea="pagos", estado="papelera", asignar_a="yo")
    assert not _escritos(monitor)


def test_la_completada_se_reabre_y_lo_igual_no_se_repite(monitor):
    _usar("cambiar_tarea_monitor", tarea="catalogo", estado="pendiente")
    assert _escritos(monitor)[-1]["id"] == "t4"
    antes = len(_escritos(monitor))
    assert "Ya estaba asi" in _usar("cambiar_tarea_monitor", tarea="pagos", asignar_a="yo", estado="pendiente")
    assert len(_escritos(monitor)) == antes


def test_ver_filtra(monitor):
    assert "Subir" not in _usar("ver_tareas_monitor")
    assert "Subir" in _usar("ver_tareas_monitor", estado="completadas")
    monitor["tareas"][1]["columna"] = "en_curso"
    assert "cable" in _usar("ver_tareas_monitor", estado="pendientes")
    assert "cable" not in _usar("ver_tareas_monitor", estado="sin empezar")
    mias = _usar("ver_tareas_monitor", persona="yo")
    assert "pagos" in mias and "proveedor" not in mias
    assert _usar("ver_tareas_monitor", persona="sin asignar").startswith("2 tareas")


def test_si_el_monitor_falla_lo_dice(monitor):
    def corte():
        raise httpx.ReadTimeout("x")

    monitor["falla"] = {"crear": corte, "mover": lambda: httpx.Response(400, json={"ok": False, "error": "esa tarea ya no existe"})}
    assert "No se si llego" in _usar("crear_tarea_monitor", titulo="Pedir cajas")
    assert "ya no existe" in _usar("cambiar_tarea_monitor", tarea="pagos", estado="hecha")
    assert "Le cambie los datos" in _usar("cambiar_tarea_monitor", tarea="pagos", estado="hecha", prioridad="alta")
    monitor["falla"] = {"ver": lambda: httpx.Response(401, json={"ok": False})}
    salida = _usar("ver_tareas_monitor")
    assert "revisar la conexion" in salida and "clave-de-prueba" not in salida


def test_lo_de_hoy_es_lo_de_quien_pregunta(monitor):
    monitor["tareas"][:] = [_t("a", "Pagar la luz", responsable="u1", hoy="ahora"), _t("b", "Firmar", responsable="u1", hoy="vencida"),
                            _t("c", "Ordenar", responsable="u1", hoy="luego"), _t("d", "De Luis", responsable="u2", hoy="ahora"),
                            _t("e", "Vieja", "hecha", "u1", hoy=None)]
    salida = _usar("ver_tareas_monitor", estado="hoy", persona="yo")
    assert salida.index("Firmar") < salida.index("Pagar la luz")
    assert "De Luis" not in salida and "Ordenar" not in salida and "Vieja" not in salida
    assert "1 abiertas que no tocan hoy" in salida
    assert "De Luis" in _usar("ver_tareas_monitor", estado="hoy")
    assert "Nada para hoy" in _usar("ver_tareas_monitor", estado="hoy", persona="Luisa")
