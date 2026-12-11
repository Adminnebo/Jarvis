"""Jarvis dentro de la presentacion del Plan 2027: el guion, las instrucciones y la
herramienta que mueve la pagina."""

import json

import pytest
from fastapi.testclient import TestClient

from backend import acceso, cerebro, herramientas, paneles_jh, presentacion, supabase_sesion
from backend.main import app

PANEL = {"Authorization": "Bearer ana.jwt.firma", "X-Jarvis-Panel": "presentacion"}

GUION = {
    "titulo": "Plan Estrategico 2027 de JH",
    "evento": "Jornada de planificacion, 25 personas",
    "objetivos": [
        {"clave": "CRECIMIENTO", "titulo": "Aumentar las ventas en un 20%",
         "pantallas": [{"titulo": "Chats de Camila", "muestra": "la bandeja de Camila"},
                       {"titulo": "Impacto en la meta", "muestra": "la proyeccion de los 600 M"}],
         "ya": ["Camila cotiza 24/7"], "viene": ["Seguimiento automatico"], "pregunta": "Mesa 1"},
        {"clave": "EXPANSION", "titulo": "Concluir la tienda de Punta Cana", "pantallas": []},
    ],
    "cifras": ["Reactivacion: 8,276 clientes, unos RD$ 40 M"],
    "indicaciones": ["Tono tranquilo"],
    "otra_cosa": "se descarta",
}


@pytest.fixture
def con_panel(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    ana = acceso.Usuario("sb-ana", "Ana", "usuario")
    monkeypatch.setattr(supabase_sesion, "entrar", lambda t: ana if t == "ana.jwt.firma" else None)
    monkeypatch.setattr(supabase_sesion, "revalidar", lambda u: u)
    paneles_jh._activos.clear()
    presentacion._guiones.clear()
    presentacion._planes.clear()
    return TestClient(app)


def test_guarda_el_guion_y_entra_en_el_chat(con_panel, monkeypatch):
    r = con_panel.post("/api/presentacion/guion", headers=PANEL, json=GUION)
    assert r.status_code == 200 and r.json() == {"ok": True, "objetivos": 2}
    assert "otra_cosa" not in presentacion.guion("sb-ana")

    vistos = []

    def responder(mensajes, usuario, extra, dispositivo):
        vistos.append((extra, dispositivo))
        yield {"tipo": "texto", "dato": "ok"}

    monkeypatch.setattr(cerebro, "responder", responder)
    con_panel.post("/api/chat", headers=PANEL, json={"mensaje": "presenta tu", "panel": "presentacion",
                                                     "contexto": "Objetivo 01, pantalla 2"})
    ((extra, dispositivo),) = vistos
    assert dispositivo == "panel-presentacion"
    assert "mover_presentacion" in extra and "Impacto en la meta" in extra and "8,276" in extra
    assert "Objetivo 01, pantalla 2" in extra and "consultar_panel" in extra
    assert "Sin pantallas" in extra   # Punta Cana se menciona, no se abre


def test_el_guion_pide_el_token_del_panel(con_panel):
    assert con_panel.post("/api/presentacion/guion", json=GUION).status_code == 401
    malo = con_panel.post("/api/presentacion/guion", headers=PANEL, json={"objetivos": []})
    assert malo.status_code == 400


def test_el_guion_es_de_cada_persona_y_se_recorta(con_panel):
    largo = dict(GUION, objetivos=[{"clave": "X" * 500, "titulo": "t" * 5000,
                                    "pantallas": [{"titulo": "p", "muestra": "m" * 5000}] * 40}])
    presentacion.guardar("sb-ana", largo)
    g = presentacion.guion("sb-ana")
    assert len(g["objetivos"][0]["clave"]) == 60 and len(g["objetivos"][0]["pantallas"]) == presentacion.MAX_LISTA
    assert presentacion.guion("otra") is None
    assert len(presentacion.instruccion("sb-ana")) < presentacion.MAX_GUION + 3000


def test_la_voz_lleva_el_guion(con_panel, monkeypatch):
    presentacion.guardar("sb-ana", GUION)
    vistos = {}
    monkeypatch.setattr(cerebro, "negociar_webrtc", lambda oferta, usuario, extra="": vistos.update(extra=extra) or "v=0")
    r = con_panel.post("/api/voz/sdp?panel=presentacion&contexto=portada", content="v=0 oferta", headers=PANEL)
    assert r.status_code == 200
    assert "Chats de Camila" in vistos["extra"] and "portada" in vistos["extra"]


# --- la herramienta ---

def test_mover_solo_desde_la_presentacion():
    paneles_jh._activos.clear()
    assert "presentacion" in presentacion.mover("u1", "siguiente")
    paneles_jh.activar("u1", "cobranzas", "tok")
    assert "presentacion" in presentacion.mover("u1", "siguiente")


def test_ir_valida_contra_el_guion():
    paneles_jh.activar("u1", "presentacion", "tok")
    presentacion.guardar("u1", GUION)
    hecho = presentacion.mover("u1", "ir", "1", "2")
    assert isinstance(hecho, herramientas.ConAdjuntos) and "Impacto en la meta" in hecho.texto
    assert hecho.adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "ir", "esperar_voz": False,
                               "objetivo": 1, "pantalla": 2}]
    assert "no tiene pantallas" in presentacion.mover("u1", "ir", "2")
    assert "No hay objetivo 7" in presentacion.mover("u1", "ir", "7")
    assert "tiene 2 pantallas" in presentacion.mover("u1", "ir", "1", "9")
    assert "numero del objetivo" in presentacion.mover("u1", "ir", "")
    assert "no existe" in presentacion.mover("u1", "bailar")


def test_pausar_es_ya_y_presentar_no_habla():
    paneles_jh.activar("u1", "presentacion", "tok")
    pausa = presentacion.mover("u1", "pausar")
    assert pausa.adjuntos[0]["accion"] == "pausar" and pausa.adjuntos[0]["esperar_voz"] is False
    sigue = presentacion.mover("u1", "presentar")
    assert sigue.adjuntos[0]["accion"] == "presentar" and "No digas nada" in sigue.texto


def test_la_herramienta_devuelve_la_orden_a_la_voz():
    paneles_jh.activar("u1", "presentacion", "tok")
    texto, adjuntos = herramientas.ejecutar_completo(
        "mover_presentacion", json.dumps({"accion": "siguiente"}), "u1")
    assert "siguiente" in texto and adjuntos[0]["accion"] == "siguiente"
    assert "mover_presentacion" in {e["name"] for e in herramientas.esquemas()}


def test_habla_como_quien_lo_sabe_sin_prometer_ni_alarmar():
    presentacion.guardar("u1", GUION)
    texto = presentacion.instruccion("u1")
    assert "Nunca prometas resultados" in texto and "levante alarmas" in texto
    assert "No digas 'guion'" in texto and "Guion de la presentacion" not in texto
    assert "Impacto en la meta" in texto   # el conocimiento sigue entrando


def test_moverse_es_inmediato_y_entiende_punto_y_ventana():
    presentacion.guardar("u1", GUION)
    assert "'ventana'" in presentacion.instruccion("u1") and "de inmediato" in presentacion.instruccion("u1")
    paneles_jh.activar("u1", "presentacion", "tok")
    assert all(presentacion.mover("u1", a).adjuntos[0]["esperar_voz"] is False
               for a in ("siguiente", "anterior", "portada", "notas", "presentar", "pausar"))


def test_ve_todo_lo_que_hay_en_pantalla(con_panel, monkeypatch):
    vistos = []

    def responder(mensajes, usuario, extra, dispositivo):
        vistos.append(extra)
        yield {"tipo": "texto", "dato": "ok"}

    monkeypatch.setattr(cerebro, "responder", responder)
    pantalla = ("objetivo 01 CRECIMIENTO, pantalla 2 de 6: Ventas: comparar años\n"
                "Datos de los gráficos en pantalla:\nFacturación de JH por mes (series: 2025, 2026)\n"
                "- nov: 2025: 231,4 M · 2026: 262,9 M\n" + "x" * 20000)
    con_panel.post("/api/chat", headers=PANEL, json={"mensaje": "cuanto fue noviembre", "panel": "presentacion",
                                                     "contexto": "Objetivo 01", "pantalla": pantalla})
    (extra,) = vistos
    assert "nov: 2025: 231,4 M · 2026: 262,9 M" in extra and "cifras exactas" in extra
    assert "x" * 16001 not in extra   # se recorta
    assert "punto por punto" in presentacion.instruccion("sb-ana")

    vistos.clear()   # fuera de un panel de JH no entra
    con_panel.post("/api/chat", headers={"Authorization": "Bearer ana.jwt.firma"},
                   json={"mensaje": "hola", "pantalla": "secreto en pantalla"})
    assert not vistos or "secreto en pantalla" not in vistos[0]


def test_ajusta_un_supuesto_y_la_pantalla_recalcula():
    paneles_jh.activar("u1", "presentacion", "tok")
    texto, adjuntos = herramientas.ejecutar_completo(
        "ajustar_supuesto", json.dumps({"supuesto": "Aumento de respuesta en por ciento", "valor": "50%"}), "u1")
    assert adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "ajustar",
                         "supuesto": "Aumento de respuesta en por ciento", "valor": 50, "esperar_voz": False}]
    assert "recalculo" in texto
    for valor, esperado in (("1,5", 1.5), ("3,000", 3000), ("RD$ 2500", 2500)):
        _, a = herramientas.ejecutar_completo("ajustar_supuesto", json.dumps({"supuesto": "x", "valor": valor}), "u1")
        assert a[0]["valor"] == esperado, valor
    assert "no es un numero" in herramientas.ejecutar_completo(
        "ajustar_supuesto", json.dumps({"supuesto": "x", "valor": "mucho"}), "u1")[0]
    assert "ajustar_supuesto" in {e["name"] for e in herramientas.esquemas()}
    assert "ajustar_supuesto" in presentacion.instruccion("u1")
    paneles_jh.activar("u1", "cobranzas", "tok")
    assert "solo funciona" in herramientas.ejecutar_completo(
        "ajustar_supuesto", json.dumps({"supuesto": "x", "valor": "5"}), "u1")[0]


class _RespuestaFalsa:
    def __init__(self, texto):
        self.output_text = texto
        self.usage = None


def test_master_plan_reparte_lo_que_falta_sin_pasarse(con_panel, monkeypatch):
    pedido = {}

    class _Cliente:
        class responses:  # noqa: N801
            @staticmethod
            def create(**kw):
                pedido.update(kw)
                return _RespuestaFalsa(json.dumps({
                    "titulo": "Cubrir los 546 M",
                    "resumen": "Tres frentes.",
                    "palancas": [
                        {"nombre": "Proyectos y constructoras", "monto": 400, "confianza": "alta", "plazo": "T1 2027",
                         "area": "Ventas", "con_nebo": False, "idea": "Hay obra.", "como": ["a", "b", "c"]},
                        {"nombre": "Punta Cana", "monto": "300", "confianza": "media", "como": ["x"]},
                        {"nombre": "", "monto": 50},
                        {"nombre": "Nada", "monto": 0},
                    ],
                    "primeros_90_dias": ["Uno"],
                }))

    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente)
    datos = {"meta": 600, "cierre": 3000, "pct": 20, "falta": 546,
             "aportes": [{"nombre": "Seguimiento de cotizaciones", "monto": 14, "base": "en vivo"},
                         {"nombre": "Reactivacion", "monto": 40}]}
    r = con_panel.post("/api/presentacion/master-plan", headers=PANEL, json=datos)
    assert r.status_code == 200, r.text
    plan = r.json()
    assert [p["nombre"] for p in plan["palancas"]] == ["Proyectos y constructoras", "Punta Cana"]
    assert round(sum(p["monto"] for p in plan["palancas"])) == 546      # 700 se escala a lo que falta
    assert plan["palancas"][0]["confianza"] == "baja"                    # «alta» no vale para un plan nuevo
    assert "RD$ 546.0 M" in pedido["input"] and "Seguimiento de cotizaciones" in pedido["input"]
    # Jarvis lo conoce despues, para contarlo en la sala
    assert "Proyectos y constructoras" in presentacion.instruccion("sb-ana")


def test_master_plan_solo_desde_el_panel_y_con_meta(con_panel):
    assert con_panel.post("/api/presentacion/master-plan", json={"meta": 600}).status_code in (401, 403)
    r = con_panel.post("/api/presentacion/master-plan", headers=PANEL, json={"meta": 0})
    assert r.status_code == 400


def test_volver_y_masterplan_son_acciones_de_la_presentacion(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    for accion in ("volver", "masterplan", "oficina"):
        r = presentacion.mover("sb-ana", accion)
        assert isinstance(r, herramientas.ConAdjuntos), r
        assert r.adjuntos[0]["accion"] == accion


PLAN_PAGINA = {
    "titulo": "Plan", "resumen": "r", "meta": 600, "falta": 546, "creado": 1797000000,
    "palancas": [
        {"nombre": "Punta Cana y Este", "monto": 110, "confianza": "media", "idea": "Tienda nueva."},
        {"nombre": "Red de ferreterías", "monto": 48, "confianza": "media", "idea": "Mayoristas."},
        {"nombre": "Crédito selectivo", "monto": 32, "confianza": "baja", "idea": "Cupos."},
    ],
}


def test_editar_plan_cambia_la_palanca_pedida(con_panel, monkeypatch):
    pedido = {}

    class _Cliente:
        class responses:  # noqa: N801
            @staticmethod
            def create(**kw):
                pedido.update(kw)
                return _RespuestaFalsa(json.dumps({"palanca": {
                    "nombre": "Licitaciones del Estado", "monto": 9999, "confianza": "alta", "idea": "Compras publicas.",
                    "como": ["a"]}}))

    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente)
    r = con_panel.post("/api/presentacion/master-plan/editar", headers=PANEL, json={
        "plan": PLAN_PAGINA, "falta": 546, "cambio": "cambiar", "palanca": "lo de ferreterias",
        "pedido": "no vamos a meter programa para ferreterias, que otra cosa propones"})
    assert r.status_code == 200, r.text
    plan = r.json()
    nombres = [p["nombre"] for p in plan["palancas"]]
    assert "Red de ferreterías" not in nombres and "Licitaciones del Estado" in nombres
    nueva = next(p for p in plan["palancas"] if p["nombre"] == "Licitaciones del Estado")
    assert nueva["monto"] <= 546 - 110 - 32 + 0.1 and nueva["confianza"] == "baja"
    assert "ferreterias, que otra cosa" in pedido["input"] and "Punta Cana y Este" in pedido["input"]
    assert plan["ultimo_cambio"]["antes"] == "Red de ferreterías"
    assert "Licitaciones del Estado" in presentacion.instruccion("sb-ana")


def test_quitar_no_llama_al_modelo_y_nombre_desconocido_avisa(con_panel, monkeypatch):
    monkeypatch.setattr(cerebro, "cliente", lambda: (_ for _ in ()).throw(AssertionError("no")))
    r = con_panel.post("/api/presentacion/master-plan/editar", headers=PANEL, json={
        "plan": PLAN_PAGINA, "falta": 546, "cambio": "quitar", "palanca": "2"})
    assert r.status_code == 200 and len(r.json()["palancas"]) == 2
    r = con_panel.post("/api/presentacion/master-plan/editar", headers=PANEL, json={
        "plan": PLAN_PAGINA, "falta": 546, "cambio": "quitar", "palanca": "marcianos"})
    assert r.status_code == 400 and "Punta Cana" in r.json()["error"]


def test_jarvis_pide_la_edicion_a_la_pagina(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    r = presentacion.pedir_edicion("sb-ana", "cambiar", "ferreterias", "otra cosa")
    assert isinstance(r, herramientas.ConAdjuntos) and r.adjuntos[0]["accion"] == "editarplan"
    assert r.adjuntos[0]["palanca"] == "ferreterias"
    assert isinstance(presentacion.pedir_edicion("sb-ana", "cambiar", ""), str)


def _plan_con_duenos():
    plan = json.loads(json.dumps(PLAN_PAGINA))
    plan["palancas"].append({"nombre": "Contratistas e industria", "monto": 20, "confianza": "baja", "idea": "Obras."})
    plan["palancas"][2]["con_nebo"] = True          # Credito selectivo: de Nebo; el resto de JH
    return plan


def test_jarvis_pasa_una_palanca_de_dueno(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": _plan_con_duenos()})
    r = presentacion.pedir_movimiento("sb-ana", [("lo de punta cana", "Nebo")])
    assert isinstance(r, herramientas.ConAdjuntos)
    assert r.adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "moverplan", "esperar_voz": False,
                           "movimientos": [{"palanca": "Punta Cana y Este", "a": "nebo"}]}]
    # El servidor ya cuenta el reparto nuevo: 54 en marcha + 32 + 110 = 196 de Nebo.
    plan = presentacion.ultimo_plan("sb-ana")
    assert next(p for p in plan["palancas"] if p["nombre"] == "Punta Cana y Este")["con_nebo"] is True
    assert "RD$ 196.0 M (32.7 % de la meta" in r.texto and "1. Punta Cana y Este (Nebo)" in presentacion.instruccion("sb-ana")
    assert isinstance(presentacion.pedir_movimiento("sb-ana", [("punta cana", "los dos")]), str)


def test_palanca_desconocida_no_mueve_nada(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": _plan_con_duenos()})
    antes = json.dumps(presentacion.ultimo_plan("sb-ana"))
    r = presentacion.pedir_movimiento("sb-ana", [("punta cana", "nebo"), ("marcianos", "nebo")])
    assert isinstance(r, str) and "«marcianos»" in r and "No movi nada" in r
    assert "1. Punta Cana y Este (JH)" in r and "Crédito selectivo (Nebo)" in r
    assert json.dumps(presentacion.ultimo_plan("sb-ana")) == antes
    presentacion._planes.clear()
    assert "no hay un master plan" in presentacion.pedir_movimiento("sb-ana", [("1", "jh")])
    paneles_jh._activos.clear()
    assert "presentacion" in presentacion.pedir_movimiento("sb-ana", [("1", "jh")])


def test_la_herramienta_mueve_varias_palancas(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": _plan_con_duenos()})
    # «y» separa, salvo dentro de un nombre del plan ('Punta Cana y Este', 'Contratistas e industria').
    assert presentacion.separar_palancas("sb-ana", "Punta Cana y Este, ferreterias y contratistas e industria") == [
        "palanca 1", "ferreterias", "palanca 4"]
    texto, adjuntos = herramientas.ejecutar_completo(
        "mover_palanca_master_plan", json.dumps({"palancas": "Punta Cana y Este, la 2 y contratistas e industria",
                                                 "a": "Nebo"}), "sb-ana")
    assert [m for m in adjuntos[0]["movimientos"]] == [
        {"palanca": "Punta Cana y Este", "a": "nebo"}, {"palanca": "Red de ferreterías", "a": "nebo"},
        {"palanca": "Contratistas e industria", "a": "nebo"}]
    assert "Contratistas e industria" in texto and "a Nebo" in texto
    assert all(p["con_nebo"] for p in presentacion.ultimo_plan("sb-ana")["palancas"])
    assert "mover_palanca_master_plan" in {e["name"] for e in herramientas.esquemas()}


def test_el_plan_en_texto_dice_de_quien_es_cada_palanca_y_los_totales(con_panel):
    presentacion.guardar_plan("sb-ana", {"plan": _plan_con_duenos()})
    texto = presentacion._plan_en_texto(presentacion.ultimo_plan("sb-ana"))
    assert "1. Punta Cana y Este (JH): unos RD$ 110.0 M" in texto and "3. Crédito selectivo (Nebo)" in texto
    # meta 600, falta 546: 54 en marcha + 32 de Nebo = 86; JH 110 + 48 + 20 = 178; sin cubrir 546 - 210 = 336.
    assert "Nebo: unos RD$ 86.0 M (14.3 % de la meta" in texto
    assert "JH: unos RD$ 178.0 M (29.7 %)" in texto and "sin cubrir: RD$ 336.0 M (56.0 %)" in texto
    instr = presentacion.instruccion("sb-ana")
    assert "mover_palanca_master_plan" in instr and "como los repartirias" in instr and "diga que si" in instr


def test_master_plan_respeta_las_indicaciones_de_quien_presenta(con_panel, monkeypatch):
    pedido = {}

    class _Cliente:
        class responses:  # noqa: N801
            @staticmethod
            def create(**kw):
                pedido.update(kw)
                return _RespuestaFalsa(json.dumps({"titulo": "Plan", "resumen": "r", "palancas": [
                    {"nombre": "Punta Cana", "monto": 100, "confianza": "media", "idea": "Tienda nueva."}]}))

    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente)
    r = con_panel.post("/api/presentacion/master-plan", headers=PANEL, json={
        "meta": 600, "falta": 546, "contexto": "  sin programa para ferreterias,\n enfocate en Punta Cana  " + "x" * 3000})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["contexto"].startswith("sin programa para ferreterias, enfocate en Punta Cana")
    assert len(plan["contexto"]) == presentacion.MAX_CONTEXTO
    assert "Indicaciones de quien presenta" in pedido["input"] and "sin programa para ferreterias" in pedido["input"]
    assert "indicaciones de quien presenta" in pedido["instructions"]
    assert "sin programa para ferreterias" in presentacion.instruccion("sb-ana")
    # sin contexto no se agrega nada y el plan lo trae vacio
    r = con_panel.post("/api/presentacion/master-plan", headers=PANEL, json={"meta": 600, "falta": 546})
    assert r.json()["contexto"] == "" and "Indicaciones de quien presenta" not in pedido["input"]


def test_editar_plan_le_pasa_las_indicaciones_al_modelo(con_panel, monkeypatch):
    pedido = {}

    class _Cliente:
        class responses:  # noqa: N801
            @staticmethod
            def create(**kw):
                pedido.update(kw)
                return _RespuestaFalsa(json.dumps({"palanca": {"nombre": "Licitaciones", "monto": 20, "idea": "i"}}))

    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente)
    plan = dict(PLAN_PAGINA, contexto="nada de energia solar")
    r = con_panel.post("/api/presentacion/master-plan/editar", headers=PANEL, json={
        "plan": plan, "falta": 546, "cambio": "agregar", "pedido": "algo mas"})
    assert r.status_code == 200, r.text
    assert r.json()["contexto"] == "nada de energia solar"
    assert "Indicaciones de quien presenta" in pedido["input"] and "nada de energia solar" in pedido["input"]


def test_masterplan_por_voz_con_indicaciones_rehace_el_plan(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    texto, adjuntos = herramientas.ejecutar_completo(
        "mover_presentacion", json.dumps({"accion": "masterplan", "contexto": " sin  ferreterias "}), "sb-ana")
    assert adjuntos[0]["accion"] == "masterplan" and adjuntos[0]["contexto"] == "sin ferreterias"
    assert adjuntos[0]["rehacer"] is True and "indicaciones" in texto
    sin = presentacion.mover("sb-ana", "masterplan")
    assert "contexto" not in sin.adjuntos[0] and "rehacer" not in sin.adjuntos[0]
    assert "contexto tal cual" in presentacion.instruccion("sb-ana")


def test_buscar_palanca_prefiere_el_nombre_y_entiende_numeros():
    palancas = [{"nombre": "Punta Cana y Este", "idea": "Venderle a ferreterias del Este"},
                {"nombre": "Canal ferretero", "idea": "Mayoristas."},
                {"nombre": "Credito selectivo", "idea": "Cupos."}]
    buscar = presentacion._buscar_palanca
    assert buscar(palancas, "lo de ferreterias") == 1
    assert buscar(palancas, "lo de los creditos") == 2
    assert buscar(palancas, "ferre") == 1 and buscar(palancas, "cana") == 0
    for dicho, k in (("2", 1), ("la 2", 1), ("#2", 1), ("2.", 1), ("la segunda", 1), ("la tercera", 2),
                     ("palanca numero 1", 0)):
        assert buscar(palancas, dicho) == k, dicho
    assert buscar(palancas, "la novena") is None and buscar(palancas, "marcianos") is None
    # empate: no elige, y el aviso dice cuales encajan
    empate = [{"nombre": "Ferreterias del Este", "idea": ""}, {"nombre": "Ferreterias del Cibao", "idea": ""}]
    k, empatadas = presentacion._resolver_palanca(empate, "lo de ferreterias")
    assert k is None and empatadas == [0, 1]
    assert "encaja con varias" in presentacion._palanca_no_encontrada(empate, empatadas)


def test_plan_de_la_pagina_aguanta_palancas_agregadas_y_tipos_malos(con_panel):
    muchas = [{"nombre": f"Palanca {i}", "monto": 10, "idea": "i", "como": "no es lista"} for i in range(11)]
    r = con_panel.post("/api/presentacion/master-plan/guardar", headers=PANEL, json={
        "plan": {"meta": 600, "falta": 900, "palancas": muchas, "primeros_90_dias": "abc"}})
    assert r.status_code == 200, r.text
    plan = presentacion.ultimo_plan("sb-ana")
    assert len(plan["palancas"]) == 11 and plan["falta"] == 600      # falta no pasa de la meta
    assert plan["palancas"][0]["como"] == [] and plan["primeros_90_dias"] == []
    # «como» con un numero antes rompia con 500
    r = con_panel.post("/api/presentacion/master-plan/guardar", headers=PANEL, json={
        "plan": {"meta": 600, "falta": 546, "palancas": [{"nombre": "X", "monto": 5, "como": 7}]}})
    assert r.status_code == 200, r.text
    for ruta in ("/api/presentacion/master-plan/guardar", "/api/presentacion/master-plan/editar"):
        for malo in ({"plan": {"meta": 600, "palancas": "texto"}}, {"plan": [1, 2]}, ["no", "es", "objeto"]):
            r = con_panel.post(ruta, headers=PANEL, json=malo)
            assert r.status_code in (400, 422), (ruta, malo, r.text)


def test_agregar_sin_espacio_avisa_y_cambiar_no_se_pasa(con_panel, monkeypatch):
    class _Cliente:
        class responses:  # noqa: N801
            @staticmethod
            def create(**kw):
                return _RespuestaFalsa(json.dumps({"palanca": {"nombre": "Nueva", "monto": 9999, "idea": "i"}}))

    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente)
    lleno = dict(PLAN_PAGINA, falta=190)          # 110 + 48 + 32 = 190: no queda nada libre
    r = con_panel.post("/api/presentacion/master-plan/editar", headers=PANEL, json={
        "plan": lleno, "cambio": "agregar", "pedido": "algo mas"})
    assert r.status_code == 400 and "ya cubre todo" in r.json()["error"]
    r = con_panel.post("/api/presentacion/master-plan/editar", headers=PANEL, json={
        "plan": dict(PLAN_PAGINA, falta=190.34), "cambio": "cambiar", "palanca": "credito"})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert sum(p["monto"] for p in plan["palancas"]) <= 190.34 + 1e-9
    assert next(p for p in plan["palancas"] if p["nombre"] == "Nueva")["monto"] == 32.3


def test_jarvis_revisa_la_palanca_contra_el_ultimo_plan(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    r = presentacion.pedir_edicion("sb-ana", "quitar", "la segunda")
    assert isinstance(r, herramientas.ConAdjuntos) and r.adjuntos[0]["palanca"] == "Red de ferreterías"
    assert "se esta quitando" in r.texto.lower()
    falla = presentacion.pedir_edicion("sb-ana", "cambiar", "marcianos")
    assert isinstance(falla, str) and "No encuentro esa palanca" in falla and "Punta Cana y Este" in falla
