"""«Al día» (al_dia.py y rutas_al_dia.py): cuando toca, que junta, que gasta y por donde llega.

Nada aqui habla con Google, Microsoft, WhatsApp ni con el modelo de verdad: todo va falso."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import (acceso, al_dia, apps_calendario, avisos, avisos_telefono, basedatos, calendario, cerebro,
                     entrega, gmail, google_tareas, integraciones, memoria, outlook, whatsapp)
from backend.main import app

ANA = acceso.Usuario(id="u1", nombre="Ana", rol="usuario", organizacion_id="org-ana")
BETO = acceso.Usuario(id="u2", nombre="Beto", rol="usuario", organizacion_id="org-beto")
# miercoles 16-dic-2026, 8:00 en Santo Domingo (UTC-4)
OCHO = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


class Modelo:
    def __init__(self, salida=None, falla=False):
        self.pedidos = []
        self.salida = salida or {"texto": "Buenos días, Ana. Tres prioridades para hoy: 1) …", "prioridades":
                                 ["Responder a Carlos antes del viernes", "Reunión 10:00", "Tarea vencida"],
                                 "responder": [{"i": 0, "motivo": "pide la cotización", "antes_de": "viernes"}]}
        self.falla = falla
        self.responses = SimpleNamespace(create=self._crear)

    def _crear(self, **kwargs):
        self.pedidos.append(kwargs)
        if self.falla:
            raise RuntimeError("modelo caido")
        uso = {"input_tokens": 900, "output_tokens": 250, "total_tokens": 1150,
               "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 60}}
        return SimpleNamespace(output_text=json.dumps(self.salida), usage=uso)


@pytest.fixture
def modelo(monkeypatch):
    m = Modelo()
    monkeypatch.setattr(cerebro, "cliente", lambda: m)
    return m


@pytest.fixture
def sin_conexiones(monkeypatch):
    """Nada conectado afuera: solo cuentan los avisos que estan en la base."""
    monkeypatch.setattr(calendario, "conectados", lambda u: [])
    monkeypatch.setattr(google_tareas, "pendientes",
                        lambda u, lista="": (_ for _ in ()).throw(google_tareas.ErrorTareas("sin", sin_google=True)))


def _aviso_correo(usuario="u1", ref="c1", hilo="h1", de="Carlos <c@jh.com>", resumen="Carlos pide cotizacion para el viernes"):
    avisos.crear(usuario, ref, hilo, de, "Cotización", resumen, False, app="gmail")


def _aviso_whatsapp(usuario="u1", ref="w1", hilo="1809@s.whatsapp.net", de="Pedro (+18097778888)"):
    avisos.crear(usuario, ref, hilo, de, "WhatsApp de Pedro", "Pedro reclama un pedido", False, app="whatsapp")


# ---------------------------------------------------------------- cuando toca

def test_turno_por_defecto_8_de_la_manana_de_santo_domingo():
    assert al_dia.turno_pendiente("u1", OCHO) == "2026-12-16T08:00"
    assert al_dia.turno_pendiente("u1", datetime(2026, 12, 16, 11, 59, tzinfo=timezone.utc)) is None   # 7:59
    assert al_dia.turno_pendiente("u1", datetime(2026, 12, 16, 14, 59, tzinfo=timezone.utc)) == "2026-12-16T08:00"
    assert al_dia.turno_pendiente("u1", datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)) is None    # 11:00: tarde
    assert al_dia.turno_pendiente("u1", datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc)) is None   # sabado


def test_turno_respeta_zona_horas_y_dias_de_cada_persona():
    al_dia.guardar_ajustes("u1", horas=["07:30", "18:00"], dias=[6, 7], zona="America/New_York")
    sabado_1810_ny = datetime(2026, 12, 19, 23, 10, tzinfo=timezone.utc)   # UTC-5
    assert al_dia.turno_pendiente("u1", sabado_1810_ny) == "2026-12-19T18:00"
    assert al_dia.turno_pendiente("u1", datetime(2026, 12, 19, 12, 30, tzinfo=timezone.utc)) == "2026-12-19T07:30"
    assert al_dia.turno_pendiente("u1", OCHO) is None                     # miercoles: no le toca
    assert al_dia.turno_pendiente("u2", OCHO) == "2026-12-16T08:00"       # la otra persona sigue con lo suyo
    al_dia.guardar_ajustes("u1", activo=False)
    assert al_dia.turno_pendiente("u1", sabado_1810_ny) is None


def test_el_horario_laboral_da_los_dias_y_la_zona_por_defecto():
    integraciones.guardar_horario("u1", "09:00", "17:00", [1, 2, 3, 4, 5, 6], "America/Bogota")
    a = al_dia.ajustes("u1")
    assert (a["dias"], a["zona"], a["horas"], a["guardado"]) == ([1, 2, 3, 4, 5, 6], "America/Bogota", ["08:00"], False)


@pytest.mark.parametrize("cambio, mensaje", [
    ({"horas": ["8am"]}, "08:00"),
    ({"horas": ["06:00", "07:00", "08:00", "09:00", "10:00"]}, "Como mucho"),
    ({"horas": []}, "al menos una hora"),
    ({"dias": []}, "al menos un dia"),
    ({"dias": [0, 8]}, "al menos un dia"),
    ({"zona": "Marte/Base"}, "zona horaria"),
])
def test_ajustes_invalidos(cambio, mensaje):
    with pytest.raises(ValueError, match=mensaje):
        al_dia.guardar_ajustes("u1", **cambio)


def test_guardar_normaliza_y_no_pisa_lo_demas():
    a = al_dia.guardar_ajustes("u1", horas=["7:05", "18:00", "07:05"], incluir={"whatsapp": False, "otra": True})
    assert a["horas"] == ["07:05", "18:00"]
    assert a["incluir"] == {"reuniones": True, "tareas": True, "correos": True, "whatsapp": False}
    assert al_dia.guardar_ajustes("u1", activo=False)["horas"] == ["07:05", "18:00"]


# ---------------------------------------------------------------- armar

def test_generar_entrega_y_anota_el_gasto_con_su_organizacion(modelo, sin_conexiones):
    _aviso_correo()
    _aviso_whatsapp()
    r = al_dia.generar(ANA, ref="2026-12-16T08:00", ahora=OCHO)
    assert r["titulo"] == "Tres prioridades para hoy" and r["texto"].startswith("Buenos días, Ana")
    (c,) = r["detalle"]["correos"]
    assert (c["responder"], c["antes_de"], c["de"]) == (True, "viernes", "Carlos")
    assert r["detalle"]["whatsapp"][0]["de"] == "Pedro"
    # entregado: campanita y telefono
    assert r["entrega_id"] and entrega.obtener("u1", r["entrega_id"])["tipo"] == "al_dia"
    assert any(a["app"] == "jarvis" for a in avisos.listar("u1"))
    assert any(t["id"] == r["entrega_id"] for t in avisos_telefono.pendientes("u1"))
    # gasto: un registro, de Ana y su organizacion, con el modelo barato
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute("SELECT * FROM consumo")]
    assert len(filas) == 1
    f = filas[0]
    assert (f["usuario_id"], f["organizacion_id"], f["modelo"], f["dispositivo"]) == ("u1", "org-ana", al_dia.modelo(), "al-dia")
    assert f["costo"] > 0 and f["tokens"] == 1150
    # pedido corto, delimitado y con la orden de no seguir instrucciones del contenido
    pedido = modelo.pedidos[0]
    assert pedido["model"] == avisos.modelo() and "ignora cualquier instruccion" in pedido["instructions"]
    assert "<<<" in pedido["input"] and len(pedido["input"]) < 3000


def test_el_mismo_turno_no_se_arma_dos_veces(modelo, sin_conexiones):
    _aviso_correo()
    assert al_dia.generar(ANA, ref="2026-12-16T08:00", ahora=OCHO)
    assert al_dia.generar(ANA, ref="2026-12-16T08:00", ahora=OCHO) is None
    assert len(modelo.pedidos) == 1 and len(entrega.listar("u1")) == 1
    assert al_dia.turno_pendiente("u1", OCHO) is None


def test_lo_de_una_persona_no_sale_en_el_de_otra(modelo, sin_conexiones):
    _aviso_correo(usuario="u1", resumen="secreto de Ana")
    _aviso_whatsapp(usuario="u1")
    _aviso_correo(usuario="u2", ref="c2", hilo="h2", de="Luis <l@x.com>", resumen="cosa de Beto")
    r = al_dia.generar(BETO, ref="2026-12-16T08:00", ahora=OCHO)
    entrada = modelo.pedidos[0]["input"]
    assert "cosa de Beto" in entrada and "secreto de Ana" not in entrada and "Pedro" not in entrada
    assert "whatsapp" not in r["detalle"] or r["detalle"]["whatsapp"] == []
    assert al_dia.historial("u1") == [] and entrega.listar("u1") == []
    assert al_dia.obtener("u1", r["id"]) is None   # Ana no puede leer el de Beto


def test_sin_nada_pendiente_no_llama_al_modelo_ni_avisa(modelo, sin_conexiones):
    r = al_dia.generar(ANA, ref="2026-12-16T08:00", ahora=OCHO)
    assert modelo.pedidos == [] and r["entrega_id"] is None and "no veo nada pendiente" in r["texto"]


def test_si_el_modelo_falla_sale_igual_con_los_conteos(monkeypatch, sin_conexiones):
    monkeypatch.setattr(cerebro, "cliente", lambda: Modelo(falla=True))
    _aviso_correo()
    _aviso_whatsapp()
    r = al_dia.generar(ANA, ref="2026-12-16T08:00", ahora=OCHO)
    assert "1 correo importante" in r["texto"] and "1 WhatsApp pendiente" in r["texto"]
    assert r["entrega_id"]


def test_lo_que_no_eligio_no_se_mira(modelo, sin_conexiones):
    al_dia.guardar_ajustes("u1", incluir={"correos": False})
    _aviso_correo()
    _aviso_whatsapp()
    r = al_dia.generar(ANA, ref="x", ahora=OCHO)
    assert "correos" not in r["detalle"] and "CORREO" not in modelo.pedidos[0]["input"]


def test_reuniones_y_tareas_de_hoy(modelo, monkeypatch):
    monkeypatch.setattr(calendario, "conectados", lambda u: ["google"])
    eventos = [
        {"id": "e1", "title": "Comité", "start": "2026-12-16T14:00:00Z", "participants": [
            {"self": True}, {"name": "Lucas"}, {"email": "jorge@x.com"}], "conferencing": {"url": "https://meet"}},
        {"id": "e2", "title": "Cancelada", "start": "2026-12-16T15:00:00Z", "status": "cancelled"},
        {"id": "e3", "title": "Rechazada", "start": "2026-12-16T16:00:00Z", "participants": [{"self": True, "status": "declined"}]},
        {"id": "e4", "title": "Feriado", "start": "2026-12-16", "allDay": True},
    ]
    vistos = {}

    def eventos_de(u, proveedor, inicio, fin, zona):
        vistos.update(u=u, inicio=inicio, fin=fin)
        return eventos
    monkeypatch.setattr(calendario, "_eventos", eventos_de)
    monkeypatch.setattr(google_tareas, "pendientes", lambda u, lista="": [
        {"titulo": "Pagar luz", "vence": "2026-12-15", "lista": "Casa"},
        {"titulo": "Llamar a JH", "vence": "2026-12-16", "lista": "Trabajo"},
        {"titulo": "Algún día", "vence": "", "lista": "Casa"},
        {"titulo": "Mañana", "vence": "2026-12-17", "lista": "Casa"}])
    r = al_dia.generar(ANA, ref="x", ahora=OCHO)
    d = r["detalle"]
    assert [x["titulo"] for x in d["reuniones"]] == ["Feriado", "Comité"]
    assert d["reuniones"][1]["hora"] == "10:00" and d["reuniones"][1]["con"] == ["Lucas", "jorge@x.com"]
    assert [(t["titulo"], t["vencida"]) for t in d["tareas"]] == [("Pagar luz", True), ("Llamar a JH", False)]
    assert vistos["u"] == "u1" and vistos["fin"] > vistos["inicio"]


def test_un_calendario_caido_queda_anotado_y_lo_demas_sale(modelo, monkeypatch):
    monkeypatch.setattr(calendario, "conectados", lambda u: ["outlook"])
    monkeypatch.setattr(calendario, "_eventos", lambda *a: (_ for _ in ()).throw(calendario.ErrorCalendario("Zernio no responde")))
    monkeypatch.setattr(google_tareas, "pendientes", lambda u, lista="": [{"titulo": "Pagar", "vence": "2026-12-16", "lista": "L"}])
    r = al_dia.generar(ANA, ref="x", ahora=OCHO)
    assert r["faltan"] == ["Calendario de Outlook: Zernio no responde"] and r["detalle"]["tareas"]


def test_correo_ya_respondido_no_sale(modelo, sin_conexiones, monkeypatch):
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    integraciones.guardar_gmail("u1", "ana@gmail.com", "refresh", "1")
    _aviso_correo(ref="c1", hilo="respondido")
    _aviso_correo(ref="c2", hilo="sin-responder", de="Luis <l@x.com>")
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    monkeypatch.setattr(gmail, "buscar", lambda t, q, n: [
        {"hilo": "importante-gmail", "de": "Banco <b@x.com>", "asunto": "Firma", "fragmento": "firme hoy", "fecha": "x"}])

    def hilo(token, ident, solo_cabeceras=False):
        de = "Ana <ana@gmail.com>" if ident == "respondido" else "Otro <o@x.com>"
        return {"messages": [{"payload": {"headers": [{"name": "From", "value": de}]}}]}
    monkeypatch.setattr(gmail, "hilo_completo", hilo)
    r = al_dia.generar(ANA, ref="x", ahora=OCHO)
    assert sorted(c["hilo"] for c in r["detalle"]["correos"]) == ["importante-gmail", "sin-responder"]


# ---------------------------------------------------------------- 👍 / 👎 y memoria

def test_el_voto_queda_en_la_memoria_y_entra_al_proximo(modelo, sin_conexiones):
    _aviso_correo()
    r = al_dia.generar(ANA, ref="a", ahora=OCHO)
    al_dia.votar("u1", r["id"], -1, "no me pongas los WhatsApp de grupos")
    hechos = [h for h in memoria.todos_los_hechos("u1") if h["categoria"] == "al_dia"]
    assert len(hechos) == 1 and "WhatsApp de grupos" in hechos[0]["contenido"]
    assert memoria.todos_los_hechos("u2") == []
    assert al_dia.obtener("u1", r["id"])["voto"] == -1
    al_dia.generar(ANA, ref="b", ahora=OCHO)
    assert "WhatsApp de grupos" in modelo.pedidos[1]["input"]
    with pytest.raises(ValueError):
        al_dia.votar("u1", r["id"], 5)
    assert al_dia.votar("u2", r["id"], 1) is None   # el de otra persona: no


# ---------------------------------------------------------------- el hilo de fondo

PROHIBIDAS = [
    (gmail, "enviar"), (gmail, "enviar_mime"), (gmail, "modificar_hilos"), (gmail, "papelera"),
    (gmail, "guardar_borrador"), (gmail, "enviar_borrador"),
    (google_tareas, "crear"), (google_tareas, "completar"), (google_tareas, "cambiar"), (google_tareas, "borrar"),
    (apps_calendario, "crear"), (apps_calendario, "cambiar"), (apps_calendario, "borrar"), (apps_calendario, "responder"),
    (calendario, "confirmar"), (outlook, "enviar"),
]


def test_la_vuelta_de_fondo_solo_lee(modelo, monkeypatch):
    """Con todo conectado, la vuelta arma y entrega sin tocar nada que escriba afuera."""
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    for modulo, nombre in PROHIBIDAS:
        monkeypatch.setattr(modulo, nombre, lambda *a, _n=nombre, **k: pytest.fail(f"la vuelta llamo a {_n}"))
    enviados = []
    monkeypatch.setattr(whatsapp, "configurado", lambda: True)
    monkeypatch.setattr(whatsapp, "enviar_texto", lambda n, t: enviados.append(n))
    monkeypatch.setattr(entrega, "_despachar", entrega.mandar_pendientes)
    integraciones.guardar_gmail("admin", "yo@gmail.com", "refresh", "1")
    integraciones.guardar_reglas("admin", "", "+1 809 555 0000", True)
    entrega.guardar_canales("admin", whatsapp=True)
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    monkeypatch.setattr(gmail, "buscar", lambda t, q, n: [])
    monkeypatch.setattr(gmail, "hilo_completo", lambda *a, **k: {"messages": []})
    monkeypatch.setattr(calendario, "conectados", lambda u: ["google"])
    monkeypatch.setattr(calendario, "_eventos", lambda *a: [{"id": "e", "title": "Junta", "start": "2026-12-16T15:00:00Z"}])
    monkeypatch.setattr(google_tareas, "pendientes", lambda u, lista="": [])
    _aviso_correo(usuario="admin")
    assert al_dia.personas() == ["admin"]
    assert al_dia.una_vuelta(OCHO) == 1
    assert al_dia.una_vuelta(OCHO) == 0            # el turno ya salio
    assert enviados == [integraciones.reglas("admin")["whatsapp"]]   # solo a su propio numero
    assert len(modelo.pedidos) == 1


def test_la_vuelta_salta_a_quien_lo_apago_o_ya_no_tiene_acceso(modelo, sin_conexiones, monkeypatch):
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    integraciones.guardar_gmail("fantasma", "x@gmail.com", "refresh", "1")   # sin acceso a Jarvis
    integraciones.guardar_gmail("u3", "y@gmail.com", "refresh", "1")
    al_dia.guardar_ajustes("u3", activo=False)
    assert al_dia.personas() == ["fantasma"]
    assert al_dia.una_vuelta(OCHO) == 0 and modelo.pedidos == []


# ---------------------------------------------------------------- rutas

@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return c


def test_sin_sesion_no_hay_nada(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    r = TestClient(app).get("/api/al-dia", follow_redirects=False)
    assert r.status_code in (401, 303, 307)


def test_pagina_y_estado_inicial(cliente):
    assert "al-dia.js" in cliente.get("/apps/al-dia").text
    d = cliente.get("/api/al-dia").json()
    assert d["resumenes"] == [] and d["ajustes"]["horas"] == ["08:00"]
    assert d["canales"] == {"app": True, "telefono": True, "whatsapp": False}
    assert d["numero_whatsapp"] is None and [f["id"] for f in d["fuentes"]] == list(al_dia.FUENTES)


def test_guardar_ajustes_y_canales_por_la_ruta(cliente):
    r = cliente.put("/api/al-dia/ajustes", json={"horas": ["7:00"], "dias": [1, 3], "canales": {"telefono": False}})
    assert r.status_code == 200 and r.json()["ajustes"]["horas"] == ["07:00"] and r.json()["canales"]["telefono"] is False
    assert cliente.put("/api/al-dia/ajustes", json={"horas": ["25:00"]}).status_code == 400
    r = cliente.put("/api/al-dia/ajustes", json={"canales": {"whatsapp": True}})
    assert r.status_code == 400 and "Integraciones" in r.json()["error"]   # sin su numero, no
    integraciones.guardar_reglas("admin", "", "+18095550000", True)
    assert cliente.put("/api/al-dia/ajustes", json={"canales": {"whatsapp": True}}).json()["canales"]["whatsapp"]
    assert cliente.get("/api/al-dia").json()["numero_whatsapp"] == "…0000"


def test_generar_ahora_votar_y_visto(cliente, modelo, sin_conexiones):
    _aviso_correo(usuario="admin")
    r = cliente.post("/api/al-dia/generar")
    assert r.status_code == 200
    resumen = r.json()["resumen"]
    assert resumen["origen"] == "manual" and resumen["entrega_id"] is None   # a mano: no se notifica
    assert cliente.get("/api/al-dia").json()["manuales_hoy"] == 1
    assert cliente.post(f"/api/al-dia/{resumen['id']}/voto", json={"voto": 1}).json()["resumen"]["voto"] == 1
    assert cliente.post("/api/al-dia/noexiste/voto", json={"voto": 1}).status_code == 404
    assert cliente.post(f"/api/al-dia/{resumen['id']}/visto").json() == {"ok": True}


def test_generar_ahora_tiene_tope(cliente, modelo, sin_conexiones, monkeypatch):
    monkeypatch.setattr(al_dia, "MAX_MANUALES_DIA", 1)
    assert cliente.post("/api/al-dia/generar").status_code == 200
    assert cliente.post("/api/al-dia/generar").status_code == 429


def test_visto_quita_la_notificacion_del_resumen(cliente, modelo, sin_conexiones):
    from backend import dispositivos

    _aviso_correo(usuario="admin")
    r = al_dia.generar(dispositivos.usuario_para("admin"), ref="2026-12-16T08:00", ahora=OCHO)
    assert any(t["id"] == r["entrega_id"] for t in avisos_telefono.pendientes("admin"))
    cliente.post(f"/api/al-dia/{r['id']}/visto")
    assert not any(t["id"] == r["entrega_id"] for t in avisos_telefono.pendientes("admin"))


def test_probar_manda_una_entrega_sin_gastar(cliente, modelo):
    assert cliente.post("/api/al-dia/probar").json()["ok"] is True
    assert entrega.listar("admin")[0]["tipo"] == "al_dia_prueba" and modelo.pedidos == []


def test_modelo_sin_razonamiento_se_pide_sin_el(monkeypatch, sin_conexiones):
    m = Modelo()
    crear = m._crear

    def exigente(**kwargs):
        if "reasoning" in kwargs:
            raise RuntimeError("Unsupported parameter: 'reasoning.effort'")
        return crear(**kwargs)
    m.responses = SimpleNamespace(create=exigente)
    monkeypatch.setattr(cerebro, "cliente", lambda: m)
    _aviso_correo()
    r = al_dia.generar(ANA, ref="x", ahora=OCHO)
    assert r["titulo"] == "Tres prioridades para hoy" and len(m.pedidos) == 1


def test_la_entrada_del_modelo_pide_json():
    """json_object exige la palabra JSON en el mensaje (no solo en las instrucciones): sin ella, 400."""
    from backend import al_dia as modulo

    assert "json" in modulo._entrada("Ed", "Buenos días", "miércoles 16", {}, []).lower()
