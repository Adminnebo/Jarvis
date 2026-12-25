"""Jarvis dentro de la presentacion del Plan 2027: el guion, las instrucciones y la
herramienta que mueve la pagina."""

import json

import pytest
from fastapi.testclient import TestClient

from backend import basedatos, acceso, cerebro, herramientas, paneles_jh, presentacion, supabase_sesion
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
    monkeypatch.setattr(cerebro, "negociar_webrtc", lambda oferta, usuario, extra="", **_: vistos.update(extra=extra) or "v=0")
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
    # Un despliegue reinicia el servidor: el plan sigue en la base y Jarvis lo ve sin recargar la pagina.
    presentacion._planes.clear()
    assert json.dumps(presentacion.ultimo_plan("sb-ana")) == antes
    presentacion._planes.clear()
    with basedatos.conexion() as con:
        con.execute("DELETE FROM presentacion_planes")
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


# --- mandar el master plan por WhatsApp y correo ---

from backend import consumo, envio_plan, evolution_wa, gmail, google_contactos, integraciones, whatsapp_chats  # noqa: E402

HTML_PLAN = "<!DOCTYPE html><html><body><h1>Master plan</h1></body></html>"


class _Http:
    def __init__(self, status=200, datos=None, contenido=b""):
        self.status_code, self._datos, self.content = status, datos, contenido

    def json(self):
        if self._datos is None:
            raise ValueError("no es json")
        return self._datos

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


@pytest.fixture
def con_cuentas(con_panel, monkeypatch):
    """Ana con su WhatsApp y su Gmail conectados, y pdfjh, Evolution y Gmail de mentira."""
    integraciones.preparar_evolution("sb-ana")
    integraciones.conectar_evolution("sb-ana", "18495551111")
    integraciones.guardar_gmail("sb-ana", "ana@jh.com", "refresh-1", "100")
    monkeypatch.setattr(evolution_wa, "asegurar_eventos", lambda inst, url: None)
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    vistos = {"pdf": [], "wa": [], "correo": []}

    def post(url, headers=None, json=None, timeout=None):
        vistos["pdf"].append(json)
        return _Http(datos={"url": "https://pdfjh/archivo.pdf", "credits": 0, "error": False})

    monkeypatch.setattr(envio_plan.httpx, "post", post)
    monkeypatch.setattr(envio_plan.httpx, "get", lambda url, timeout=None: _Http(contenido=b"%PDF-1.7 plan"))
    monkeypatch.setattr(evolution_wa, "enviar_archivo",
                        lambda inst, jid, mime, nombre, b64, pie="": vistos["wa"].append((inst, jid, mime, nombre, b64, pie)) or "id1")
    monkeypatch.setattr(gmail, "enviar_mime", lambda token, crudo, hilo=None: vistos["correo"].append((token, crudo)) or {"id": "m1"})
    return con_panel, vistos


def test_envio_cuentas_conectadas(con_cuentas):
    cliente, _ = con_cuentas
    r = cliente.get("/api/presentacion/envio", headers=PANEL)
    assert r.status_code == 200
    assert r.json() == {"whatsapp": {"cuenta": "+1 849-555-1111"}, "correo": {"cuenta": "ana@jh.com"}}
    assert TestClient(cliente.app).get("/api/presentacion/envio").status_code in (401, 403)


def test_envio_sin_cuentas_da_null(con_panel):
    assert con_panel.get("/api/presentacion/envio", headers=PANEL).json() == {"whatsapp": None, "correo": None}


def test_manda_el_plan_por_whatsapp_y_correo(con_cuentas, monkeypatch):
    import base64
    import email
    from email import policy

    cliente, vistos = con_cuentas
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "archivo": "Master plan/JH 2027", "mensaje": "Para el lunes",
        "whatsapp": ["809-555-1234", "18095551234@s.whatsapp.net", "+34 600 111 222"],
        "correos": ["pedro@jh.com"]})
    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["enviados"] == 3
    assert [(x["tipo"], x["destino"], x["ok"]) for x in datos["resultados"]] == [
        ("whatsapp", "18095551234@s.whatsapp.net", True), ("whatsapp", "34600111222@s.whatsapp.net", True),
        ("correo", "pedro@jh.com", True)]
    assert len(vistos["pdf"]) == 1 and vistos["pdf"][0]["html"] == HTML_PLAN     # se convierte una vez
    inst, jid, mime, nombre, b64, pie = vistos["wa"][0]
    assert mime == "application/pdf" and nombre == "Master plan JH 2027.pdf" and pie == "Para el lunes"
    assert base64.b64decode(b64) == b"%PDF-1.7 plan"
    ((token, crudo),) = vistos["correo"]
    correo = email.message_from_bytes(crudo, policy=policy.default)
    assert token == "tok" and correo["To"] == "pedro@jh.com" and correo["From"] == "ana@jh.com"
    assert correo["Subject"] == "Master plan JH 2027" and "Para el lunes" in correo.get_body(("html",)).get_content()
    (adjunto,) = list(correo.iter_attachments())
    assert adjunto.get_filename() == "Master plan JH 2027.pdf" and adjunto.get_content() == b"%PDF-1.7 plan"

    # sin mensaje va el pie por defecto, y un envio que falla no frena a los demas
    def falla(inst, jid, *a, **k):
        raise evolution_wa.ErrorEvolution("no existe en WhatsApp")

    vistos["wa"].clear()
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "whatsapp": ["8495550000"], "correos": ["x@y.com"]})
    assert r.json()["enviados"] == 2
    assert vistos["wa"][0][5] == envio_plan.PIE_POR_DEFECTO and vistos["wa"][0][3] == "Master plan JH 2027.pdf"
    monkeypatch.setattr(evolution_wa, "enviar_archivo", falla)
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "whatsapp": ["8495550000"], "correos": ["x@y.com"]})
    assert r.json()["enviados"] == 1
    assert r.json()["resultados"][0] == {"tipo": "whatsapp", "destino": "18495550000@s.whatsapp.net", "ok": False,
                                        "error": "no existe en WhatsApp"}


def test_cada_envio_queda_en_el_consumo(con_cuentas):
    cliente, _ = con_cuentas
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "whatsapp": ["8095551234", "8295551234"], "correos": ["a@b.com"]})
    assert r.json()["enviados"] == 3
    registros = consumo.todos()
    por_modo = {}
    for x in registros:
        por_modo.setdefault(x["modo"], []).append(x)
    assert len(por_modo["pdf"]) == 1 and len(por_modo["whatsapp"]) == 2 and len(por_modo["correo"]) == 1
    for x in por_modo["pdf"] + por_modo["whatsapp"] + por_modo["correo"]:
        assert x["usuario_id"] == "sb-ana" and x["dispositivo"] == "panel-presentacion" and x["costo"] == 0
    assert por_modo["pdf"][0]["modelo"] == consumo.MODELO_PDF
    assert por_modo["whatsapp"][0]["modelo"] == "evolution" and por_modo["whatsapp"][0]["tokens"] == 1
    assert por_modo["correo"][0]["modelo"] == "gmail"
    # salen en el tablero, por origen y concepto
    (origen,) = [o for o in consumo.consultar("7d")["por_origen"] if o["origen"] == "panel-presentacion"]
    assert {c["modo"]: c["cantidad"] for c in origen["conceptos"]} == {"pdf": 1, "whatsapp": 2, "correo": 1}


def test_numeros_de_telefono():
    assert envio_plan.jid_de("809 555 1234") == "18095551234@s.whatsapp.net"
    assert envio_plan.jid_de("(829) 555-1234") == "18295551234@s.whatsapp.net"
    assert envio_plan.jid_de("+1 849 555 1234") == "18495551234@s.whatsapp.net"
    assert envio_plan.jid_de("+34 600 111 222") == "34600111222@s.whatsapp.net"
    assert envio_plan.jid_de("18095551234@s.whatsapp.net") == "18095551234@s.whatsapp.net"
    for malo in ("12345", "7865551234", "grupo@g.us"):
        with pytest.raises(envio_plan.EnvioInvalido):
            envio_plan.jid_de(malo)
    assert envio_plan.nombre_de_archivo("  ../plan:2027.PDF ") == "plan 2027.pdf"
    assert envio_plan.nombre_de_archivo("") == "Master plan JH 2027.pdf"


def test_sin_whatsapp_conectado_es_409(con_panel, monkeypatch):
    integraciones.guardar_gmail("sb-ana", "ana@jh.com", "refresh-1", "100")
    monkeypatch.setattr(envio_plan.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no")))
    r = con_panel.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "whatsapp": ["8095551234"], "correos": ["a@b.com"]})
    assert r.status_code == 409 and r.json()["falta"] == "whatsapp"
    integraciones.preparar_evolution("sb-ana")
    integraciones.conectar_evolution("sb-ana", "18495551111")
    integraciones.marcar_desconectado("sb-ana", "x")          # Gmail
    monkeypatch.setattr(evolution_wa, "asegurar_eventos", lambda inst, url: None)
    r = con_panel.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "whatsapp": ["8095551234"], "correos": ["a@b.com"]})
    assert r.status_code == 409 and r.json()["falta"] == "correo"


def test_limites_y_datos_malos(con_cuentas):
    cliente, vistos = con_cuentas
    enviar = lambda **d: cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL,  # noqa: E731
                                      json={"html": HTML_PLAN, **d})
    once = [f"80955500{i:02d}" for i in range(11)]
    assert enviar(whatsapp=once).status_code == 400
    assert enviar(whatsapp=once[:6], correos=[f"p{i}@jh.com" for i in range(5)]).status_code == 400
    assert enviar(whatsapp=once[:10]).status_code == 200
    assert enviar().status_code == 400                                       # nadie
    assert enviar(correos=["no-es-correo"]).status_code == 400
    assert enviar(whatsapp=["123"]).status_code == 400
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": "x" * (3 * 1024 * 1024 + 1), "correos": ["a@b.com"]})
    assert r.status_code == 400
    assert cliente.post("/api/presentacion/master-plan/enviar", json={"html": HTML_PLAN}).status_code in (401, 403)


def test_si_pdfjh_falla_es_502(con_cuentas, monkeypatch):
    cliente, vistos = con_cuentas
    monkeypatch.setattr(envio_plan.httpx, "post", lambda *a, **k: _Http(500, {"error": True, "message": "caido"}))
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "whatsapp": ["8095551234"]})
    assert r.status_code == 502 and not vistos["wa"]


def test_contactos_de_los_dos_lados_y_sin_romper(con_cuentas, monkeypatch):
    cliente, _ = con_cuentas
    monkeypatch.setattr(whatsapp_chats, "contactos_por_nombre",
                        lambda uid, q: [{"nombre": "Pedro Diaz", "numero": "18095551234"}])
    monkeypatch.setattr(google_contactos, "para_el_correo",
                        lambda uid, q, limite=8: [{"nombre": "Pedro D", "correo": "pedro@jh.com"}])
    r = cliente.get("/api/presentacion/envio/contactos?q=pedro", headers=PANEL)
    assert r.json() == {"contactos": [
        {"tipo": "whatsapp", "nombre": "Pedro Diaz", "destino": "18095551234@s.whatsapp.net",
         "detalle": "+1 809 555 1234"},
        {"tipo": "correo", "nombre": "Pedro D", "destino": "pedro@jh.com", "detalle": "pedro@jh.com"}]}
    monkeypatch.setattr(google_contactos, "para_el_correo",
                        lambda *a, **k: (_ for _ in ()).throw(google_contactos.ErrorContactos("sin permiso")))
    monkeypatch.setattr(whatsapp_chats, "contactos_por_nombre",
                        lambda uid, q: [{"nombre": f"P{i}", "numero": f"180955500{i:02d}"} for i in range(20)])
    r = cliente.get("/api/presentacion/envio/contactos?q=pe", headers=PANEL)
    assert r.status_code == 200 and len(r.json()["contactos"]) == 12
    assert cliente.get("/api/presentacion/envio/contactos?q=p", headers=PANEL).json() == {"contactos": []}


def test_por_voz_prepara_y_confirma_con_la_orden(con_cuentas, monkeypatch):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    monkeypatch.setattr(whatsapp_chats, "contactos_por_nombre",
                        lambda uid, q: [{"nombre": "Pedro Diaz", "numero": "18095551234"}] if "pedro" in q.lower() else [])
    # sin plan no se puede
    sin = herramientas.ejecutar("preparar_envio_master_plan", json.dumps({"whatsapp": "Pedro"}), "sb-ana")
    assert "no hay master plan" in sin.lower()
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    texto = herramientas.ejecutar("preparar_envio_master_plan", json.dumps(
        {"whatsapp": "Pedro, 829 555 0000", "correos": "gerencia@jh.com", "mensaje": "Para revisarlo"}), "sb-ana")
    assert "Pedro Diaz (+1 809 555 1234)" in texto and "+1 829 555 0000" in texto and "gerencia@jh.com" in texto
    assert "NO enviado" in texto and "confirmar_envio_master_plan" in texto
    texto, adjuntos = herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")
    assert adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "enviarplan", "esperar_voz": False,
                         "whatsapp": ["18095551234@s.whatsapp.net", "18295550000@s.whatsapp.net"],
                         "correos": ["gerencia@jh.com"], "mensaje": "Para revisarlo"}]
    # no sale de una: la pagina cuenta 10 s y Jarvis dice que se puede cancelar
    assert "NO salio" in texto and "10 segundos" in texto and "cancelar_envio_master_plan" in texto
    assert "«Va. Sale en 10 segundos; si quieres pararlo, di cancela.»" in texto
    # un «si» repetido no manda dos veces
    otra, nada = herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")
    assert nada == [] and "No hay un envio" in otra
    nombres = {e["name"] for e in herramientas.esquemas()}
    assert {"preparar_envio_master_plan", "confirmar_envio_master_plan"} <= nombres
    assert "preparar_envio_master_plan" in presentacion.instruccion("sb-ana")


def test_por_voz_los_nombres_desconocidos_o_dudosos_no_van(con_cuentas, monkeypatch):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})

    def buscar(uid, q):
        if "juan" in q.lower():
            return [{"nombre": "Juan Perez", "numero": "18095550001"}, {"nombre": "Juan Gil", "numero": "18095550002"}]
        if "pedro" in q.lower():
            return [{"nombre": "Pedro Diaz", "numero": "18095551234"}]
        return []

    monkeypatch.setattr(whatsapp_chats, "contactos_por_nombre", buscar)
    texto = herramientas.ejecutar("preparar_envio_master_plan", json.dumps(
        {"whatsapp": "Pedro, Marciano, Juan", "correos": "malo@"}), "sb-ana")
    assert "No encontre a «Marciano»" in texto and "Juan Perez" in texto and "Juan Gil" in texto
    assert "malo@" in texto and "NO va" in texto
    _, adjuntos = herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")
    assert adjuntos[0]["whatsapp"] == ["18095551234@s.whatsapp.net"] and adjuntos[0]["correos"] == []
    # si nadie queda, no se prepara nada
    texto = herramientas.ejecutar("preparar_envio_master_plan", json.dumps({"whatsapp": "Marciano"}), "sb-ana")
    assert "No queda nadie" in texto
    assert herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")[1] == []
    # fuera de la presentacion, nada
    paneles_jh.activar("sb-ana", "cobranzas", "tok")
    assert "solo funciona" in herramientas.ejecutar("preparar_envio_master_plan", json.dumps({"whatsapp": "Pedro"}), "sb-ana")


# --------------------------------------------------------------------------
# Grupos guardados: «manda el master plan al equipo de JH», de una
# --------------------------------------------------------------------------

from backend import basedatos, grupos_envio  # noqa: E402

EQUIPO_JH = ["carlosjhelectroalambres@gmail.com", "lmarte@lmconsultinggroups.com", "eherrera@jhelectroalambres.com",
             "tecnologia@jhelectroalambres.com", "auditoria.interna@jhelectroalambres.com",
             "walmonte@jhelectroalambres.com"]
EQUIPO_NEBO = ["admin@neboaiconsulting.com", "edmond@neboaiconsulting.com", "jorge@neboaiconsulting.com",
               "lucas@neboaiconsulting.com"]


def test_el_equipo_de_jh_viene_sembrado_y_no_vuelve_si_lo_borran(con_panel):
    g, n = grupos_envio.listar()
    assert g["id"] == "equipo-de-jh" and g["nombre"] == "Equipo de JH"
    assert g["correos"] == EQUIPO_JH and g["whatsapp"] == []
    assert n["id"] == "equipo-de-nebo" and n["nombre"] == "Equipo de Nebo"
    assert n["correos"] == EQUIPO_NEBO and n["whatsapp"] == []
    r = con_panel.get("/api/presentacion/grupos", headers=PANEL)
    assert r.status_code == 200 and r.json()["grupos"][0]["correos"] == EQUIPO_JH and r.json()["max_destinos"] == 10
    # la siembra corre una sola vez en la vida de la base: si lo borran, el proximo arranque no lo trae
    assert con_panel.post("/api/presentacion/grupos/borrar", headers=PANEL, json={"id": "equipo-de-jh"}).json() == {"ok": True}
    basedatos._preparadas.clear()
    assert [x["id"] for x in grupos_envio.listar()] == ["equipo-de-nebo"]
    assert con_panel.post("/api/presentacion/grupos/borrar", headers=PANEL, json={"id": "equipo-de-jh"}).status_code == 404


def test_los_grupos_se_editan_desde_la_pantalla(con_panel):
    nuevo = con_panel.post("/api/presentacion/grupos", headers=PANEL, json={
        "nombre": "  Gerencia ", "correos": ["Ana@JH.com", "ana@jh.com", "pedro@jh.com"], "whatsapp": ["809 555 1234"]})
    assert nuevo.status_code == 200, nuevo.text
    g = nuevo.json()
    assert g["nombre"] == "Gerencia" and g["correos"] == ["ana@jh.com", "pedro@jh.com"]
    assert g["whatsapp"] == ["18095551234@s.whatsapp.net"]
    # editar: quitar uno y agregar otro al Equipo de JH
    menos = EQUIPO_JH[1:] + ["nuevo@jh.com"]
    r = con_panel.post("/api/presentacion/grupos", headers=PANEL, json={"id": "equipo-de-jh", "nombre": "Equipo de JH",
                                                                       "correos": menos})
    assert r.status_code == 200 and r.json()["correos"] == menos
    assert [x["nombre"] for x in con_panel.get("/api/presentacion/grupos", headers=PANEL).json()["grupos"]] == [
        "Equipo de JH", "Equipo de Nebo", "Gerencia"]
    # lo que no sirve
    malo = lambda **d: con_panel.post("/api/presentacion/grupos", headers=PANEL, json=d)  # noqa: E731
    assert malo(nombre="", correos=["a@b.com"]).status_code == 400
    assert malo(nombre="equipo de jh", correos=["a@b.com"]).status_code == 400            # nombre repetido
    assert malo(nombre="X", correos=["no-es-correo"]).status_code == 400
    assert malo(nombre="X", correos=[f"p{i}@jh.com" for i in range(11)]).status_code == 400
    assert malo(id="no-existe", nombre="X", correos=["a@b.com"]).status_code == 400
    assert malo(nombre="X", correos="a@b.com").status_code == 400
    # solo desde el panel
    assert TestClient(app).get("/api/presentacion/grupos").status_code in (401, 403)
    assert TestClient(app).post("/api/presentacion/grupos", json={"nombre": "X"}).status_code in (401, 403)


@pytest.mark.parametrize("dicho", ["equipo de JH", "Equipo de JH", "a la gente de JH", "el equipo jh",
                                   "el equipo jota hache", "la gente de J H"])
def test_reconoce_el_grupo_dicho_suelto(con_panel, dicho):
    g, dudas = grupos_envio.buscar(dicho)
    assert g and g["nombre"] == "Equipo de JH" and dudas == []


@pytest.mark.parametrize("dicho", ["equipo de Nebo", "al equipo de nebo", "a la gente de Nebo", "el equipo nebo"])
def test_reconoce_el_equipo_de_nebo(con_panel, dicho):
    g, dudas = grupos_envio.buscar(dicho)
    assert g and g["nombre"] == "Equipo de Nebo" and dudas == []


@pytest.mark.parametrize("dicho", ["al equipo", "equipo"])
def test_al_equipo_sin_mas_pregunta_cual(con_panel, dicho):
    g, dudas = grupos_envio.buscar(dicho)
    assert g is None and {x["nombre"] for x in dudas} == {"Equipo de JH", "Equipo de Nebo"}


def test_con_varios_grupos_pregunta_o_elige_el_que_es(con_panel):
    grupos_envio.guardar({"nombre": "Gerencia", "correos": ["g@jh.com"]})
    assert grupos_envio.buscar("al equipo de jh")[0]["nombre"] == "Equipo de JH"
    assert grupos_envio.buscar("a la gente de Nebo")[0]["nombre"] == "Equipo de Nebo"
    assert grupos_envio.buscar("a gerencia")[0]["nombre"] == "Gerencia"
    g, dudas = grupos_envio.buscar("al equipo")
    assert g is None and {x["nombre"] for x in dudas} == {"Equipo de JH", "Equipo de Nebo"}
    assert grupos_envio.buscar("a los de ventas") == (None, [])


def _al_grupo(grupo, dicho=None, **mas):
    return herramientas.ejecutar_completo("enviar_master_plan_a_grupo", json.dumps(
        {"grupo": grupo, "lo_que_dijo": f"manda el master plan a {grupo}" if dicho is None else dicho, **mas}), "sb-ana")


def test_por_voz_manda_al_grupo_sin_confirmar_pero_con_cuenta(con_cuentas):
    cliente, vistos = con_cuentas
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    texto, adjuntos = _al_grupo("la gente de JH")
    assert adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "enviarplan", "esperar_voz": False,
                         "whatsapp": [], "correos": EQUIPO_JH, "mensaje": "", "grupo": "Equipo de JH", "generar": True}]
    assert "Equipo de JH" in texto and "6 correos" in texto and "NO salio" in texto
    # Jarvis dice a quien va, tal cual: mas de 4, los primeros y «y N mas»
    assert ("«Lo mando al Equipo de JH: carlosjhelectroalambres, lmarte, eherrera y 3 más. "
            "Tienes 10 segundos para cancelar.»") in texto
    assert "tal cual" in texto and "cancelar_envio_master_plan" in texto
    # el servidor no manda nada: lo hace la pagina, con el HTML, por el endpoint de siempre
    assert not vistos["correo"] and not vistos["pdf"]
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=PANEL, json={
        "html": HTML_PLAN, "correos": adjuntos[0]["correos"]})
    assert r.json()["enviados"] == 6 and len(vistos["correo"]) == 6 and len(vistos["pdf"]) == 1
    assert len([x for x in consumo.todos() if x["modo"] == "correo"]) == 6
    # la herramienta esta en el catalogo, dice que no confirma, y Jarvis sabe de los grupos
    (esquema,) = [e for e in herramientas.esquemas() if e["name"] == "enviar_master_plan_a_grupo"]
    assert "10 segundos" in esquema["description"] and "nunca adivines" in esquema["description"]
    assert esquema["parameters"]["required"] == ["grupo", "lo_que_dijo"]
    (cancelar,) = [e for e in herramientas.esquemas() if e["name"] == "cancelar_envio_master_plan"]
    assert "'cancela', 'para', 'no', 'espera', 'no lo mandes', 'detente'" in cancelar["description"]
    instruccion = presentacion.instruccion("sb-ana")
    assert "enviar_master_plan_a_grupo" in instruccion and "Equipo de JH (6 correos)" in instruccion
    assert "lo_que_dijo" in instruccion and "cancelar_envio_master_plan" in instruccion and "pregunta a cual" in instruccion


def test_el_equipo_de_nebo_se_dice_entero(con_cuentas):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    texto, adjuntos = _al_grupo("equipo de Nebo", "Jarvis, manda el master plan al equipo de Nebo")
    assert adjuntos[0]["grupo"] == "Equipo de Nebo" and adjuntos[0]["correos"] == EQUIPO_NEBO
    assert "«Lo mando al Equipo de Nebo: admin, edmond, jorge y lucas. Tienes 10 segundos para cancelar.»" in texto
    # un grupo cuyo nombre no empieza por «equipo»: «al grupo Gerencia»; con un WhatsApp, su numero
    grupos_envio.guardar({"nombre": "Gerencia", "correos": ["ana.perez@jh.com"], "whatsapp": ["8095551234"]})
    texto, adjuntos = _al_grupo("gerencia", "mandaselo a gerencia")
    assert "«Lo mando al grupo Gerencia: ana.perez y +1 809 555 1234. Tienes 10 segundos para cancelar.»" in texto


def test_el_incidente_dijo_nebo_y_eligio_jh_no_sale(con_cuentas):
    """11-dic: «manda el master plan al equipo de Nebo» salio al Equipo de JH."""
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    texto, adjuntos = _al_grupo("Equipo de JH", "manda el master plan al equipo de Nebo")
    assert adjuntos == [] and "No mandaste nada" in texto and "«Equipo de Nebo», no «Equipo de JH»" in texto
    # al reves tambien
    texto, adjuntos = _al_grupo("equipo de Nebo", "mandale el plan a la gente de jota hache")
    assert adjuntos == [] and "«Equipo de JH», no «Equipo de Nebo»" in texto
    # sin nombrar ninguno, con dos grupos: pregunta
    texto, adjuntos = _al_grupo("Equipo de JH", "mandalo al equipo")
    assert adjuntos == [] and "no nombra ningun grupo" in texto and "Pregunta a cual" in texto
    # como lo oye el reconocimiento de voz («Nevo»), vale
    texto, adjuntos = _al_grupo("equipo de Nebo", "manda el master plan al equipo de Nevo")
    assert adjuntos and adjuntos[0]["grupo"] == "Equipo de Nebo"
    # nombra los dos: vale el elegido (la cuenta y la frase dejan corregir)
    texto, adjuntos = _al_grupo("equipo de Nebo", "al equipo de Nebo, no al de JH")
    assert adjuntos and adjuntos[0]["grupo"] == "Equipo de Nebo"
    # con un solo grupo guardado, «al equipo» es ese
    grupos_envio.borrar("equipo-de-jh")
    texto, adjuntos = _al_grupo("equipo", "mandalo al equipo")
    assert adjuntos and adjuntos[0]["grupo"] == "Equipo de Nebo"
    # sin lo_que_dijo no corre (es obligatorio): no sale nada
    texto, adjuntos = herramientas.ejecutar_completo("enviar_master_plan_a_grupo", json.dumps({"grupo": "equipo"}), "sb-ana")
    assert adjuntos == [] and texto.startswith("Error")


@pytest.mark.parametrize("dicho,esperados", [
    ("Jarvis, manda el master plan al equipo de Nebo", {"Equipo de Nebo"}),
    ("mandaselo a la gente de J.H.", {"Equipo de JH"}),
    ("al equipo jotache", {"Equipo de JH"}),
    ("manda el plan al equipo de Nevo", {"Equipo de Nebo"}),
    ("mandalo al equipo", set()),
    ("y manda el plan", set()),                       # «y» no es «jh»
    ("a los de JH y a los de Nebo", {"Equipo de JH", "Equipo de Nebo"}),
])
def test_grupos_nombrados_en_una_frase(con_panel, dicho, esperados):
    assert {g["nombre"] for g in grupos_envio.nombrados(dicho)} == esperados


def test_cancelar_el_envio_por_voz(con_cuentas):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    _al_grupo("equipo de Nebo")
    texto, adjuntos = herramientas.ejecutar_completo("cancelar_envio_master_plan", "{}", "sb-ana")
    assert adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "cancelarenvio", "esperar_voz": False}]
    assert "«Cancelado, no se mandó nada»" in texto and "Equipo de Nebo" in texto
    # otra vez: ya no habia nada en marcha, pero la orden va igual (la pagina no hace nada si no hay cuenta)
    texto, adjuntos = herramientas.ejecutar_completo("cancelar_envio_master_plan", "{}", "sb-ana")
    assert adjuntos[0]["accion"] == "cancelarenvio" and "No habia ningun envio" in texto
    # despues de confirmar uno preparado, tambien se cancela
    herramientas.ejecutar("preparar_envio_master_plan", json.dumps({"correos": "otro@jh.com"}), "sb-ana")
    herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")
    assert "Cancelado" in herramientas.ejecutar("cancelar_envio_master_plan", "{}", "sb-ana")
    # un «no» a un envio preparado (sin confirmar) lo borra: un «si» despues no lo manda
    herramientas.ejecutar("preparar_envio_master_plan", json.dumps({"correos": "otro@jh.com"}), "sb-ana")
    herramientas.ejecutar("cancelar_envio_master_plan", "{}", "sb-ana")
    assert herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")[1] == []
    # fuera de la presentacion, nada
    paneles_jh.activar("sb-ana", "cobranzas", "tok")
    assert "solo funciona" in herramientas.ejecutar("cancelar_envio_master_plan", "{}", "sb-ana")


def test_por_voz_sin_plan_lo_arma_primero_y_sin_grupo_lo_dice(con_cuentas):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    texto, adjuntos = _al_grupo("equipo de JH", mensaje="Lo de hoy")
    assert adjuntos[0]["generar"] is True and adjuntos[0]["mensaje"] == "Lo de hoy"
    assert "se esta armando" in texto and "No inventes" in texto
    assert ("«Primero armo el plan. Después lo mando al Equipo de JH: carlosjhelectroalambres, lmarte, eherrera "
            "y 3 más, con 10 segundos para cancelar.»") in texto and "mientras se arma" in texto
    texto, adjuntos = _al_grupo("los de ventas", "")
    assert adjuntos == [] and "No tengo un grupo «los de ventas»" in texto and "Equipo de JH (6 correos)" in texto
    grupos_envio.guardar({"id": "equipo-de-jh", "nombre": "Equipo de JH", "correos": []})
    texto, adjuntos = _al_grupo("equipo de JH")
    assert adjuntos == [] and "vacio" in texto
    texto, adjuntos = _al_grupo("equipo", "")
    assert adjuntos == [] and "¿A cual grupo" in texto and "No mandaste nada" in texto
    grupos_envio.borrar("equipo-de-jh")
    grupos_envio.borrar("equipo-de-nebo")
    texto, adjuntos = _al_grupo("equipo")
    assert adjuntos == [] and "No hay grupos" in texto
    # fuera de la presentacion, nada
    paneles_jh.activar("sb-ana", "cobranzas", "tok")
    assert "solo funciona" in _al_grupo("equipo")[0]


def test_por_voz_al_grupo_sin_gmail_no_sale_nada(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    for grupo in ("equipo de JH", "equipo de Nebo"):
        texto, adjuntos = _al_grupo(grupo)
        assert adjuntos == [] and "Gmail" in texto


def test_el_grupo_no_se_mezcla_con_un_envio_preparado(con_cuentas, monkeypatch):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar_plan("sb-ana", {"plan": PLAN_PAGINA})
    herramientas.ejecutar("preparar_envio_master_plan", json.dumps({"correos": "otro@jh.com"}), "sb-ana")
    _al_grupo("equipo de jh")
    # un «si» que llega despues no manda el preparado a mano por encima del grupo
    assert herramientas.ejecutar_completo("confirmar_envio_master_plan", "{}", "sb-ana")[1] == []


def test_la_apertura_entra_al_guion_y_se_puede_ir_a_ella():
    con = dict(GUION, apertura=[{"titulo": "JH 2027: la arquitectura de la nueva era", "muestra": "titulo"},
                                {"titulo": "La evidencia", "muestra": "Harvard Business Review 2011: 7 veces"},
                                {"titulo": "JH hoy", "muestra": "Camila responde en segundos"},
                                "no es una lamina"])
    presentacion.guardar("u1", con)
    g = presentacion.guion("u1")
    assert [l["titulo"] for l in g["apertura"]] == ["JH 2027: la arquitectura de la nueva era", "La evidencia", "JH hoy"]
    texto = presentacion.instruccion("u1")
    assert "Apertura (laminas antes de la portada" in texto and "Harvard Business Review 2011: 7 veces" in texto
    assert "accion apertura" in texto
    paneles_jh.activar("u1", "presentacion", "tok")
    r = presentacion.mover("u1", "apertura", pantalla="2")
    assert r.adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "apertura", "esperar_voz": False, "pantalla": 2}]
    assert "La evidencia" in str(r)
    assert presentacion.mover("u1", "apertura", pantalla="9") == "La apertura tiene 3 laminas."
    assert presentacion.mover("u1", "apertura").adjuntos[0]["pantalla"] == 1


def test_un_guion_sin_apertura_sigue_valiendo():
    presentacion.guardar("u1", GUION)
    assert presentacion.guion("u1")["apertura"] == []
    assert "Apertura (laminas" not in presentacion.instruccion("u1")
    paneles_jh.activar("u1", "presentacion", "tok")
    assert presentacion.mover("u1", "apertura") == "Esta presentacion no tiene laminas de apertura."


# --------------------------------------------------------------------------
# Montos ocultos (modo porcentajes): la venta, la meta y los aportes en RD$ no se dicen
# --------------------------------------------------------------------------
GUION_SIN_MONTOS = {**GUION, "montos": False, "cifras": ["Meta de ventas: vender un 20 % mas que en 2026."]}
CONFIDENCIAL = ("RD$", "3,000", "600 M", "600.0 M", "546")


def test_sin_el_campo_el_guion_es_el_de_siempre(con_panel):
    presentacion.guardar("sb-ana", GUION)
    assert presentacion.guion("sb-ana")["montos"] is True and not presentacion.montos_ocultos("sb-ana")
    instr = presentacion.instruccion("sb-ana")
    assert "AHORA LOS MONTOS ESTAN OCULTOS" not in instr and "'unos 40 millones'" in instr
    assert "mostrar_montos_presentacion" in instr      # la regla del marcador y de la herramienta va siempre


def test_con_montos_ocultos_jarvis_habla_en_porcentajes(con_panel):
    presentacion.guardar("sb-ana", GUION_SIN_MONTOS)
    presentacion.guardar_plan("sb-ana", {"plan": {**_plan_con_duenos(), "titulo": "Plan para cerrar RD$ 546 M",
                                                  "resumen": "Cubre unos RD$ 468 M de la brecha.", "cierre": 3000}})
    assert presentacion.montos_ocultos("sb-ana")
    instr = presentacion.instruccion("sb-ana")
    assert "AHORA LOS MONTOS ESTAN OCULTOS" in instr and "cerca del 7 % de la meta" in instr
    plan = instr[instr.index("Master plan generado"):]
    assert not any(c in plan for c in CONFIDENCIAL), plan
    assert "Plan para cerrar 91 % de la meta" in plan and "1. Punta Cana y Este (JH): 18.3 % de la meta" in plan
    assert "Nebo: 14.3 % de la meta" in plan and "JH: 29.7 %" in plan and "sin cubrir: 56.0 %" in plan


def test_sin_montos_pasa_los_montos_a_parte_de_la_meta():
    f = lambda t: presentacion.sin_montos(t, 600, 3000)  # noqa: E731
    assert f("Plan para cerrar RD$ 546 M") == "Plan para cerrar 91 % de la meta"
    assert f("cubrir RD$ 40 M y 600 millones de pesos") == "cubrir 6.7 % de la meta y 100 % de la meta"
    assert f("sobre ventas de RD$ 3,000 M") == "sobre ventas de la venta de 2026"
    assert f("cubrir 546 M de la brecha") == "cubrir 91 % de la meta de la brecha"
    assert f("RD$ 3,000,000,000 en el ano") == "la venta de 2026 en el ano"
    # no es dinero de la venta: queda
    assert f("1.25 millones de consultas, ticket de RD$ 50,000, T1 2027") == "1.25 millones de consultas, ticket de RD$ 50,000, T1 2027"


def test_jarvis_muestra_u_oculta_los_montos(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar("sb-ana", GUION_SIN_MONTOS)
    texto, adjuntos = herramientas.ejecutar_completo("mostrar_montos_presentacion", json.dumps({"mostrar": "mostrar"}), "sb-ana")
    assert adjuntos == [{"tipo": "presentacion", "orden": True, "accion": "montos", "visibles": True, "esperar_voz": False}]
    assert not presentacion.montos_ocultos("sb-ana") and "ya se ven" in texto
    texto, adjuntos = herramientas.ejecutar_completo("mostrar_montos_presentacion", json.dumps({"mostrar": "ocultar"}), "sb-ana")
    assert adjuntos[0]["visibles"] is False and presentacion.montos_ocultos("sb-ana") and "solo en %" in texto
    assert isinstance(presentacion.montos("sb-ana", "quizas"), str)
    assert "mostrar_montos_presentacion" in {e["name"] for e in herramientas.esquemas()}
    paneles_jh._activos.clear()
    assert "presentacion" in presentacion.montos("sb-ana", "mostrar")


def test_con_montos_ocultos_las_herramientas_no_dicen_montos(con_panel):
    paneles_jh.activar("sb-ana", "presentacion", "ana.jwt.firma")
    presentacion.guardar("sb-ana", GUION_SIN_MONTOS)
    presentacion.guardar_plan("sb-ana", {"plan": _plan_con_duenos()})
    r = presentacion.pedir_movimiento("sb-ana", [("lo de punta cana", "Nebo")])
    assert isinstance(r, herramientas.ConAdjuntos) and "RD$" not in r.texto and "32.7 % de la meta" in r.texto
    a = presentacion.ajustar("sb-ana", "Reactivacion en por ciento de la meta", "10")
    assert "sin pesos ni millones" in a.texto and a.adjuntos[0]["valor"] == 10


def test_master_plan_sin_montos_pide_textos_sin_cifras_en_pesos(con_panel, monkeypatch):
    pedidos = []

    class _Cliente:
        class responses:  # noqa: N801
            @staticmethod
            def create(**kw):
                pedidos.append(kw)
                return _RespuestaFalsa(json.dumps({"titulo": "Plan", "resumen": "r", "palancas": [
                    {"nombre": "Punta Cana", "monto": 100, "confianza": "media", "como": ["x"]}]}))

    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente)
    datos = {"meta": 600, "cierre": 3000, "pct": 20, "falta": 546, "aportes": []}
    assert con_panel.post("/api/presentacion/master-plan", headers=PANEL, json=datos).status_code == 200
    assert con_panel.post("/api/presentacion/master-plan", headers=PANEL, json={**datos, "montos": False}).status_code == 200
    assert presentacion.SIN_MONTOS_EN_TEXTOS not in pedidos[0]["input"]
    assert presentacion.SIN_MONTOS_EN_TEXTOS in pedidos[1]["input"]
    assert presentacion.ultimo_plan("sb-ana")["cierre"] == 3000


# --- presentacion a un cliente externo (panel «presentacion_cliente», p. ej. DP World) ---

CLIENTE = {"Authorization": "Bearer ana.jwt.firma", "X-Jarvis-Panel": "presentacion_cliente"}
GUION_CLIENTE = {
    "titulo": "Nebo AI · Propuesta para DP World Logistics",
    "evento": "Reunion inicial con DP World Logistics",
    "cliente": "DP World Logistics",
    "prueba": "lucas.prueba@nebo.com",
    "apertura": [{"titulo": f"Lamina {n}", "muestra": "texto"} for n in range(1, 10)],
    "objetivos": [{"clave": "PILOTO", "titulo": "Un proceso, 6 semanas",
                   "pantallas": [{"titulo": "Impacto del piloto", "muestra": "la calculadora"}],
                   "ya": ["Agentes 24/7"], "viene": ["Politica de IA firmada"], "pregunta": "¿Quien decide?"}],
    "cifras": ["ISO/IEC 42001: 38 controles"],
    "indicaciones": ["Nunca digas que Nebo esta certificado"],
}
EN_EL_CLIENTE = set(presentacion.HERRAMIENTAS_CLIENTE)


def _en_el_cliente(usuario_id="sb-ana", guion=GUION_CLIENTE):
    paneles_jh.activar(usuario_id, "presentacion_cliente", "tok")
    presentacion.guardar(usuario_id, guion)


def test_el_cliente_es_un_panel_sin_consultas_y_su_guion_guarda_cliente_y_prueba(con_panel):
    assert paneles_jh.existe("presentacion_cliente") and paneles_jh.PANELES["presentacion_cliente"]["consultas"] == {}
    r = con_panel.post("/api/presentacion/guion", headers=CLIENTE, json=GUION_CLIENTE)
    assert r.status_code == 200
    g = presentacion.guion("sb-ana")
    assert g["cliente"] == "DP World Logistics" and g["prueba"] == "lucas.prueba@nebo.com"
    assert len(g["apertura"]) == 9                       # mas de las 5 de antes
    assert presentacion.limpiar(dict(GUION_CLIENTE, prueba="no es correo"))["prueba"] == ""
    assert presentacion.limpiar(GUION)["cliente"] == "" and presentacion.limpiar(GUION)["prueba"] == ""


def test_con_el_cliente_jarvis_no_sabe_de_jh(con_panel):
    _en_el_cliente()
    presentacion._planes["sb-ana"] = ({"titulo": "Plan de JH secreto", "palancas": []}, 0)
    texto = paneles_jh.instruccion("presentacion_cliente", "sb-ana")
    assert "DP World Logistics" in texto and "CONFIDENCIALIDAD" in texto and "MODO PRUEBA" in texto
    assert "lucas.prueba@nebo.com" in texto and "Lamina 9" in texto and "Nunca digas que Nebo esta certificado" in texto
    for de_jh in ("equipo de JH", "Plan de JH secreto", "consultar_panel", "Grupos guardados", "Plan 2027",
                  "Cifras base (reales, de los sistemas de JH)", "Aqui eres el Jarvis completo"):
        assert de_jh not in texto, de_jh
    # La de JH sigue igual
    paneles_jh.activar("sb-ana", "presentacion", "tok")
    presentacion.guardar("sb-ana", GUION)
    assert "equipo de JH" in paneles_jh.instruccion("presentacion", "sb-ana")


def test_con_el_cliente_las_instrucciones_son_cortas_y_sin_lo_personal(con_panel, monkeypatch):
    _en_el_cliente()
    ana = acceso.Usuario("sb-ana", "Ana", "usuario")
    monkeypatch.setattr(cerebro, "_donde_quedaron", lambda u: "\n\nDONDE QUEDARON: cotizacion de JH")
    sesion = cerebro.configuracion_de_sesion(ana, paneles_jh.instruccion("presentacion_cliente", "sb-ana"))
    assert sesion["instructions"].startswith("Eres Jarvis, el asistente de inteligencia artificial que construyo y opera Nebo AI")
    assert "DONDE QUEDARON" not in sesion["instructions"] and "DP World Logistics" in sesion["instructions"]
    nombres = {h["name"] for h in sesion["tools"]}
    assert nombres == EN_EL_CLIENTE
    for h in sesion["tools"]:
        assert "JH" not in h["description"] and "Plan 2027" not in h["description"], h["name"]
    # fuera de la presentacion del cliente, el Jarvis de siempre
    paneles_jh.salir("sb-ana")
    assert "DONDE QUEDARON" in cerebro.configuracion_de_sesion(ana)["instructions"]
    assert len(cerebro.catalogo_de_herramientas(usuario=ana)) > len(EN_EL_CLIENTE)


def test_con_el_cliente_otra_herramienta_no_corre():
    _en_el_cliente("u1")
    texto, adjuntos = herramientas.ejecutar_completo("consultar_panel", json.dumps({"consulta": "cartera"}), "u1")
    assert "no se usa" in texto and adjuntos == []
    texto, adjuntos = herramientas.ejecutar_completo("mover_presentacion", json.dumps({"accion": "siguiente"}), "u1")
    assert adjuntos[0]["accion"] == "siguiente"
    assert "no existe aqui" in presentacion.mover("u1", "masterplan")
    assert "no existe aqui" in presentacion.mover("u1", "oficina")
    assert presentacion.mover("u1", "apertura", pantalla="9").adjuntos[0]["pantalla"] == 9
    assert presentacion.ajustar("u1", "Consultas de estado de carga al mes", "5,000").adjuntos[0]["valor"] == 5000


def test_el_chat_del_cliente_no_usa_la_conversacion_de_siempre(con_panel, monkeypatch):
    from backend import memoria

    memoria.guardar_conversacion("sb-ana", [{"role": "user", "content": "cuanto nos debe Ferreteria X de JH"}])
    vistos = []

    def responder(mensajes, usuario, extra, dispositivo, guardar=True):
        vistos.append((list(mensajes), guardar))
        mensajes.append({"role": "assistant", "content": "Hola, DP World"})
        yield {"tipo": "texto", "dato": "ok"}

    monkeypatch.setattr(cerebro, "responder", responder)
    con_panel.post("/api/presentacion/guion", headers=CLIENTE, json=GUION_CLIENTE)
    r = con_panel.post("/api/chat", headers=CLIENTE, json={"mensaje": "hola", "panel": "presentacion_cliente"})
    assert r.status_code == 200
    r.read() if hasattr(r, "read") else None
    ((mensajes, guardar),) = vistos
    assert mensajes == [{"role": "user", "content": "hola"}] and guardar is False
    assert [m["content"] for m in presentacion.charla_cliente("sb-ana")] == ["hola", "Hola, DP World"]
    assert memoria.cargar_conversacion("sb-ana")[0]["content"] == "cuanto nos debe Ferreteria X de JH"


def test_la_propuesta_al_cliente_va_con_su_asunto_y_solo_al_correo_de_prueba(con_cuentas):
    import email
    from email import policy

    cliente, vistos = con_cuentas
    cliente.post("/api/presentacion/guion", headers=CLIENTE, json=GUION_CLIENTE)
    malo = cliente.post("/api/presentacion/master-plan/enviar", headers=CLIENTE, json={
        "html": HTML_PLAN, "archivo": "Propuesta Nebo AI · DP World", "correos": ["edward@dpworld.com"]})
    assert malo.status_code == 400 and "correo de prueba" in malo.json()["error"]
    wa = cliente.post("/api/presentacion/master-plan/enviar", headers=CLIENTE, json={
        "html": HTML_PLAN, "whatsapp": ["8095551234"], "correos": ["lucas.prueba@nebo.com"]})
    assert wa.status_code == 400 and "solo por correo" in wa.json()["error"]
    assert vistos["pdf"] == [] and vistos["correo"] == []

    r = cliente.post("/api/presentacion/master-plan/enviar", headers=CLIENTE, json={
        "html": HTML_PLAN, "archivo": "Propuesta Nebo AI · DP World", "correos": ["lucas.prueba@nebo.com"]})
    assert r.status_code == 200, r.text and r.json()["enviados"] == 1
    ((_, crudo),) = vistos["correo"]
    correo = email.message_from_bytes(crudo, policy=policy.default)
    assert correo["Subject"] == "[PRUEBA] Propuesta de piloto · Nebo AI × DP World Logistics"
    cuerpo = correo.get_body(("html",)).get_content()
    assert "DP World Logistics" in cuerpo and "JH" not in cuerpo and "master plan" not in cuerpo.lower()
    (adjunto,) = list(correo.iter_attachments())
    assert adjunto.get_filename() == "Propuesta Nebo AI · DP World.pdf"

    # sin correo de prueba: sale al que digan, sin «[PRUEBA]»
    cliente.post("/api/presentacion/guion", headers=CLIENTE, json=dict(GUION_CLIENTE, prueba=""))
    vistos["correo"].clear()
    r = cliente.post("/api/presentacion/master-plan/enviar", headers=CLIENTE, json={
        "html": HTML_PLAN, "correos": ["edward@dpworld.com"]})
    assert r.json()["enviados"] == 1
    correo = email.message_from_bytes(vistos["correo"][0][1], policy=policy.default)
    assert correo["Subject"] == "Propuesta de piloto · Nebo AI × DP World Logistics"


def test_por_voz_con_el_cliente_va_al_correo_de_prueba_y_sin_grupos(con_cuentas):
    cliente, _ = con_cuentas
    cliente.post("/api/presentacion/guion", headers=CLIENTE, json=GUION_CLIENTE)
    paneles_jh.activar("sb-ana", "presentacion_cliente", "tok")
    texto = envio_plan.preparar("sb-ana", whatsapp="Pedro", correos="edward@dpworld.com")
    assert "la propuesta" in texto and "master plan" not in texto
    assert "por correo a lucas.prueba@nebo.com" in texto and "edward" not in texto.split("Problemas")[0]
    assert "modo prueba" in texto and "solo por correo" in texto
    hecho = envio_plan.confirmar("sb-ana")
    assert hecho.adjuntos[0]["correos"] == ["lucas.prueba@nebo.com"] and hecho.adjuntos[0]["whatsapp"] == []
    assert "grupos" in envio_plan.enviar_a_grupo("sb-ana", "equipo de JH", "mandalo al equipo de JH")
    assert "la propuesta" in envio_plan.cancelar("sb-ana").texto


def test_con_el_cliente_jarvis_hace_clic_y_escribe_en_la_pantalla():
    _en_el_cliente("u2")
    assert "manejar_panel" in EN_EL_CLIENTE and "confirmar_en_panel" not in EN_EL_CLIENTE
    texto, adjuntos = herramientas.ejecutar_completo(
        "manejar_panel", json.dumps({"accion": "pulsar", "argumentos": json.dumps({"boton": "Ver el PDF"})}), "u2")
    assert adjuntos == [{"tipo": "pantalla", "orden": {"accion": "pulsar", "boton": "Ver el PDF"}}]
    assert "Ultima orden" in texto and "JH" not in texto
    r = presentacion.manejar_pantalla("u2", "escribir", {"campo": "Correo de prueba", "texto": "ana@nebo.com"})
    assert r.adjuntos[0]["orden"] == {"accion": "escribir", "campo": "Correo de prueba", "texto": "ana@nebo.com"}
    # El boton que manda el correo no se pulsa con clic: el envio va por preparar y confirmar.
    for manda in ("Enviar", "enviar ahora", "Mandar"):
        assert "preparar_envio_master_plan" in presentacion.manejar_pantalla("u2", "pulsar", {"boton": manda})
    assert presentacion.manejar_pantalla("u2", "pulsar", {"boton": "Enviar la propuesta"}).adjuntos   # solo abre la ventana
    assert "Falta boton" in presentacion.manejar_pantalla("u2", "pulsar", "{}")
    assert "solo se puede pulsar, escribir" in presentacion.manejar_pantalla("u2", "abrir", {"destino": "x"})
    assert "JSON" in presentacion.manejar_pantalla("u2", "pulsar", "no es json")
    assert "manejar_panel" in paneles_jh.instruccion("presentacion_cliente", "u2")
    # Fuera de la presentacion del cliente, manejar_panel sigue siendo el de los paneles de JH.
    paneles_jh.salir("u2")
    assert "solo sirve con la presentacion" in presentacion.manejar_pantalla("u2", "pulsar", {"boton": "Ver el PDF"})
    texto, _ = herramientas.ejecutar_completo("manejar_panel", json.dumps({"accion": "pulsar", "argumentos": "{}"}), "u2")
    assert "panel de JH" in texto


def test_en_vivo_jarvis_edita_la_lamina_anota_y_deshace():
    _en_el_cliente("u3")
    r = presentacion.manejar_pantalla("u3", "cambiar", {"bloque": "T3", "texto": "En Caucedo ya usan CARGOES Flow."})
    assert r.adjuntos == [{"tipo": "pantalla", "orden": {"accion": "cambiar", "bloque": "T3",
                                                         "texto": "En Caucedo ya usan CARGOES Flow."}}]
    for accion in ("agregar", "anotar"):
        r = presentacion.manejar_pantalla("u3", accion, {"texto": "Usan Copilot en servicio al cliente"})
        assert r.adjuntos[0]["orden"] == {"accion": accion, "texto": "Usan Copilot en servicio al cliente"}
    assert presentacion.manejar_pantalla("u3", "deshacer", "{}").adjuntos[0]["orden"] == {"accion": "deshacer"}
    assert presentacion.manejar_pantalla("u3", "deshacer", "").adjuntos   # sin argumentos tambien vale
    assert "Falta texto" in presentacion.manejar_pantalla("u3", "agregar", {})
    assert "Falta bloque" in presentacion.manejar_pantalla("u3", "cambiar", {"texto": "x"})
    instruccion = paneles_jh.instruccion("presentacion_cliente", "u3")
    assert "cambiar {bloque, texto}" in instruccion and "Nunca te quedes callado" in instruccion
    assert "solo te toca hablar cuando te llaman" not in instruccion   # el modo reunion lo pone la voz, no el modelo
    assert "Una frase corta" in instruccion and "20 a 40 segundos" not in instruccion


def test_lo_definido_en_la_reunion_va_primero_y_no_se_cortan_las_indicaciones_ni_la_apertura():
    guion = dict(GUION_CLIENTE,
                 apertura=[{"titulo": f"Lamina {n}", "muestra": "texto"} for n in range(1, 14)],
                 indicaciones=[f"Regla {n}: " + "x" * 500 for n in range(1, 21)],
                 reunion=["Usan Copilot en servicio al cliente", "El responsable del diagnostico es Edward"])
    _en_el_cliente("u4", guion)
    g = presentacion.guion("u4")
    assert len(g["apertura"]) == 13 and len(g["indicaciones"]) == 20 and len(g["indicaciones"][0]) > 400
    assert g["reunion"] == ["Usan Copilot en servicio al cliente", "El responsable del diagnostico es Edward"]
    texto = presentacion._guion_en_texto(g)
    assert texto.index("Definido en esta reunion") < texto.index("Como contarlo")
    assert "Lamina 13" in texto and "Regla 20" in texto
    # Un guion sin reunion (o guardado antes de este cambio) sigue armandose igual.
    viejo = dict(g); viejo.pop("reunion")
    assert "Definido en esta reunion" not in presentacion._guion_en_texto(viejo)


def test_quien_presenta_las_referencias_y_el_correo_vienen_del_guion(con_cuentas):
    """LM Consulting Group y Nebo AI presentan; JH autorizo que se le nombre; el correo sale con su asunto y firma."""
    import email
    from email import policy

    cliente, vistos = con_cuentas
    marca = dict(GUION_CLIENTE, quienes="LM Consulting Group y Nebo AI",
                 jarvis_de="que construyo LM Consulting Group y opera Nebo AI",
                 presenta="Lucas Marte, fundador y CEO de LM Consulting Group",
                 referencias=["JH: cliente de DP World y nuestro; usa el agente de WhatsApp. Sin cifras ni datos."],
                 asunto="Propuesta · LM Consulting Group y Nebo AI × DP World Logistics",
                 firma="Lucas Marte · Fundador y CEO, LM Consulting Group (Miami)")
    assert cliente.post("/api/presentacion/guion", headers=CLIENTE, json=marca).status_code == 200
    texto = paneles_jh.instruccion("presentacion_cliente", "sb-ana")
    assert "reunion de LM Consulting Group y Nebo AI con DP World Logistics" in texto
    assert "Lucas Marte, fundador y CEO de LM Consulting Group" in texto and "Socio Director" not in texto
    assert "Referencias autorizadas: JH: cliente de DP World" in texto and "De cualquier otro cliente, nada" in texto
    ana = acceso.Usuario("sb-ana", "Ana", "usuario")
    assert cerebro.instrucciones(ana).startswith(
        "Eres Jarvis, el asistente de inteligencia artificial que construyo LM Consulting Group y opera Nebo AI")

    r = cliente.post("/api/presentacion/master-plan/enviar", headers=CLIENTE, json={
        "html": HTML_PLAN, "correos": ["lucas.prueba@nebo.com"]})
    assert r.status_code == 200, r.text
    correo = email.message_from_bytes(vistos["correo"][-1][1], policy=policy.default)
    assert correo["Subject"] == "[PRUEBA] Propuesta · LM Consulting Group y Nebo AI × DP World Logistics"
    cuerpo = correo.get_body(("html",)).get_content()
    assert "LM Consulting Group (Miami)" in cuerpo and "neboaiconsulting.com" not in cuerpo

    # sin esos campos, como siempre: Nebo AI y nadie autorizado
    cliente.post("/api/presentacion/guion", headers=CLIENTE, json=GUION_CLIENTE)
    texto = paneles_jh.instruccion("presentacion_cliente", "sb-ana")
    assert "reunion de Nebo AI con" in texto and "Referencias autorizadas" not in texto
