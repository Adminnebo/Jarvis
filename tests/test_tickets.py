"""Tickets de soporte al Monitor de Nebo (tickets.py y sus herramientas).

Nada sale a internet: el cliente HTTP es un httpx.MockTransport que guarda lo que le llega.
"""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import acceso, basedatos, cerebro, confirmacion, consumo, cuentas, herramientas, tickets, version
from backend import voz_lentes

CLAVE = "clave-de-pruebas-del-monitor"


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    tickets._pendientes.clear()
    monkeypatch.setattr(version, "actual", lambda: "abc1234def5678")
    yield
    tickets._pendientes.clear()


@pytest.fixture
def monitor(monkeypatch):
    """El Monitor falso. `respuesta` se puede cambiar en la prueba; `pedidos` guarda lo recibido."""
    estado = {"pedidos": [], "respuesta": lambda pedido: httpx.Response(
        201, json={"ok": True, "id": f"T-{len(estado['pedidos'])}", "task": {"id": "tarea-1"}})}

    def responder(pedido: httpx.Request) -> httpx.Response:
        estado["pedidos"].append(pedido)
        return estado["respuesta"](pedido)

    monkeypatch.setenv("JARVIS_TICKETS_CLAVE", CLAVE)
    monkeypatch.delenv("JARVIS_TICKETS_URL", raising=False)
    monkeypatch.setattr(tickets, "_cliente",
                        lambda: httpx.Client(transport=httpx.MockTransport(responder), timeout=tickets.TIEMPO))
    return estado


def _cuerpo(pedido: httpx.Request) -> dict:
    return json.loads(pedido.content)


def _org():
    return cuentas.crear_organizacion("Ferreteria Prueba", "Ana Perez", "ana@ferreteria.com", "una-clave-larga")


def _con_usuario(usuario, funcion, *args, dispositivo="navegador"):
    with consumo.atribuir(usuario, dispositivo):
        return funcion(*args)


def _herramienta(nombre: str, argumentos: dict, usuario, dispositivo="navegador", canal=None) -> str:
    if canal:
        return herramientas.ejecutar_en_canal(canal, nombre, json.dumps(argumentos), usuario.id, usuario,
                                              dispositivo)[0]
    return herramientas.ejecutar_completo(nombre, json.dumps(argumentos), usuario.id, usuario, dispositivo)[0]


# ---------------------------------------------------------------- el webhook

def test_cuerpo_y_cabecera_del_webhook(monitor):
    ana = _org()
    hecho = tickets.crear(ana, "  Camila no responde  en JDL ", "Desde las 9 no contesta a nadie.",
                          "alta", "Camila", "chat (web)")
    assert hecho == {"id_local": hecho["id_local"], "id_monitor": "T-1", "titulo": "Camila no responde en JDL",
                     "prioridad": "high", "duplicado": False}
    [pedido] = monitor["pedidos"]
    assert str(pedido.url) == tickets.URL_POR_DEFECTO
    assert pedido.method == "POST"
    assert pedido.headers["x-api-key"] == CLAVE
    cuerpo = _cuerpo(pedido)
    assert cuerpo["title"] == "Camila no responde en JDL"
    assert cuerpo["priority"] == "high"
    assert cuerpo["category"] == "Camila"
    assert cuerpo["reportedBy"] == "Ana Perez"
    assert cuerpo["email"] == "ana@ferreteria.com"
    assert cuerpo["app"] == "Jarvis"
    assert "fuente" not in cuerpo and "affectedPhone" not in cuerpo
    assert cuerpo["description"].startswith("Desde las 9 no contesta a nadie.\n\n---\nContexto")


def test_la_url_se_puede_cambiar(monitor, monkeypatch):
    monkeypatch.setenv("JARVIS_TICKETS_URL", "https://otro.ejemplo/hooks/tickets")
    tickets.crear(acceso.por_defecto(), "Algo falla", "Detalle")
    assert str(monitor["pedidos"][0].url) == "https://otro.ejemplo/hooks/tickets"


def test_prioridad_por_defecto_media(monitor):
    tickets.crear(acceso.por_defecto(), "Algo falla", "Detalle", "")
    assert _cuerpo(monitor["pedidos"][0])["priority"] == "medium"
    assert tickets.prioridad("urgente") == "urgent"
    assert tickets.prioridad("Baja") == "low"
    assert tickets.prioridad("critiquisima") == "medium"
    assert tickets.prioridad(None) == "medium"


def test_contexto_agregado(monitor):
    ana = _org()
    tickets.crear(ana, "El ERP no abre", "Sale pantalla blanca.", canal="voz en vivo (lentes)")
    descripcion = _cuerpo(monitor["pedidos"][0])["description"]
    contexto = descripcion.split("---\n", 1)[1]
    assert "- Reporta: Ana Perez <ana@ferreteria.com>" in contexto
    assert "- Organizacion: Ferreteria Prueba" in contexto
    assert "- Canal: voz en vivo (lentes)" in contexto
    assert "- Version de Jarvis: abc1234" in contexto
    assert "(America/Santo_Domingo)" in contexto
    hora_local = datetime.now(timezone.utc).astimezone(tickets._zona(ana.id))
    assert f"- Fecha y hora: {hora_local:%Y-%m-%d}" in contexto


def test_sin_correo_de_cuenta_usa_el_gmail_conectado(monitor):
    with basedatos.conexion() as con:
        con.execute("INSERT INTO integraciones (usuario_id, app, cuenta, estado, conectado) "
                    "VALUES ('admin', 'gmail', 'ed@gmail.com', 'conectado', '2026-12-16')")
    tickets.crear(acceso.por_defecto(), "Algo falla", "Detalle")
    cuerpo = _cuerpo(monitor["pedidos"][0])
    assert cuerpo["email"] == "ed@gmail.com"
    assert "<ed@gmail.com>" in cuerpo["description"]


def test_sin_correo_no_manda_email(monitor):
    tickets.crear(acceso.por_defecto(), "Algo falla", "Detalle")
    assert "email" not in _cuerpo(monitor["pedidos"][0])


def test_la_descripcion_no_pasa_del_limite(monitor):
    tickets.crear(acceso.por_defecto(), "x" * 500, "y" * 30000)
    cuerpo = _cuerpo(monitor["pedidos"][0])
    assert len(cuerpo["title"]) == tickets.MAX_TITULO
    assert len(cuerpo["description"]) <= tickets.MAX_DESCRIPCION
    assert "Contexto (lo agrega Jarvis)" in cuerpo["description"]


# ---------------------------------------------------------------- sin clave, tope, duplicado, errores

def test_sin_clave_no_manda_nada(monkeypatch):
    monkeypatch.delenv("JARVIS_TICKETS_CLAVE", raising=False)
    llamadas = []
    monkeypatch.setattr(tickets, "_cliente", lambda: llamadas.append(1))
    texto = _herramienta("crear_ticket_soporte", {"titulo": "Algo", "descripcion": "Falla"}, acceso.por_defecto())
    assert "no esta configurado" in texto
    texto = _herramienta("confirmar_ticket_soporte", {}, acceso.por_defecto())
    assert "No hay ningun ticket preparado" in texto or "no esta configurado" in texto
    with pytest.raises(tickets.ErrorTicket, match="no esta configurado"):
        tickets.crear(acceso.por_defecto(), "Algo", "Falla")
    assert llamadas == []
    # Y la herramienta sigue en el catalogo: es ella la que lo explica.
    assert "crear_ticket_soporte" in {h["name"] for h in herramientas.esquemas()}


def test_tope_diario(monitor):
    ed = acceso.por_defecto()
    for i in range(tickets.TOPE_DIARIO):
        tickets.crear(ed, f"Falla numero {i}", "Detalle")
    assert tickets.enviados_hoy(ed.id) == tickets.TOPE_DIARIO
    with pytest.raises(tickets.ErrorTicket, match="tope"):
        tickets.crear(ed, "Una mas", "Detalle")
    texto = _herramienta("crear_ticket_soporte", {"titulo": "Otra mas", "descripcion": "x"}, ed)
    assert "tope" in texto
    assert len(monitor["pedidos"]) == tickets.TOPE_DIARIO
    # Es por persona: otra si puede.
    tickets.crear(_org(), "Una mas", "Detalle")
    assert len(monitor["pedidos"]) == tickets.TOPE_DIARIO + 1


def test_lo_de_ayer_no_cuenta_para_el_tope(monitor):
    ed = acceso.por_defecto()
    ayer = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        for i in range(tickets.TOPE_DIARIO):
            con.execute("INSERT INTO tickets_enviados (id, usuario_id, id_monitor, titulo, prioridad, creado, estado) "
                        "VALUES (?, 'admin', 'T', ?, 'medium', ?, 'enviado')", (f"v{i}", f"Vieja {i}", ayer))
    assert tickets.crear(ed, "Nueva", "Detalle")["duplicado"] is False


def test_duplicado_devuelve_el_ya_creado(monitor):
    ed = acceso.por_defecto()
    primero = tickets.crear(ed, "Camila no responde", "Detalle")
    segundo = tickets.crear(ed, "camila  no responde", "Otro detalle")
    assert len(monitor["pedidos"]) == 1
    assert segundo["duplicado"] is True and segundo["id_monitor"] == primero["id_monitor"]
    texto = _herramienta("crear_ticket_soporte", {"titulo": "Camila no responde", "descripcion": "x"}, ed)
    assert "ya salio" in texto and tickets.pendiente_de(ed.id) is None


def test_el_mismo_titulo_despues_de_10_minutos_si_sale(monitor):
    ed = acceso.por_defecto()
    hace = (datetime.now(timezone.utc) - timedelta(seconds=tickets.VENTANA_DUPLICADO + 30)).isoformat(
        timespec="seconds")
    with basedatos.conexion() as con:
        con.execute("INSERT INTO tickets_enviados (id, usuario_id, id_monitor, titulo, prioridad, creado, estado) "
                    "VALUES ('v1', 'admin', 'T-viejo', 'Camila no responde', 'medium', ?, 'enviado')", (hace,))
    assert tickets.crear(ed, "Camila no responde", "Otra vez")["duplicado"] is False
    assert len(monitor["pedidos"]) == 1


def test_error_del_monitor(monitor):
    monitor["respuesta"] = lambda p: httpx.Response(400, json={"error": "title es obligatorio"})
    with pytest.raises(tickets.ErrorTicket, match="title es obligatorio"):
        tickets.crear(acceso.por_defecto(), "Algo", "Falla")
    with basedatos.conexion() as con:
        fila = con.execute("SELECT estado, error FROM tickets_enviados").fetchone()
    assert fila["estado"] == "error" and "400" in fila["error"]
    # Un error no cuenta como enviado: ni para el tope ni para «mis tickets».
    assert tickets.enviados_hoy("admin") == 0 and tickets.listar("admin") == []


def test_monitor_caido_o_sin_red(monitor):
    def caido(pedido):
        raise httpx.ConnectError("sin red", request=pedido)
    monitor["respuesta"] = caido
    with pytest.raises(tickets.ErrorTicket, match="No pude comunicarme"):
        tickets.crear(acceso.por_defecto(), "Algo", "Falla")


def test_respuesta_sin_ok_es_error(monitor):
    monitor["respuesta"] = lambda p: httpx.Response(200, json={"ok": False, "error": "clave invalida"})
    with pytest.raises(tickets.ErrorTicket, match="clave invalida"):
        tickets.crear(acceso.por_defecto(), "Algo", "Falla")


# ---------------------------------------------------------------- una sola confirmacion

def test_confirmacion_unica_prepara_si_manda_una_vez(monitor):
    ed = acceso.por_defecto()
    texto = _herramienta("crear_ticket_soporte", {
        "titulo": "Jarvis no abre la voz", "descripcion": "Desde hoy en la mañana la voz no conecta.",
        "categoria": "Jarvis"}, ed)
    assert "Ticket listo para soporte de Nebo: «Jarvis no abre la voz» · prioridad media · Jarvis." in texto
    assert "pregunta UNA sola vez" in texto and "confirmar_ticket_soporte" in texto
    assert monitor["pedidos"] == []

    # El turno siguiente (chat o voz que abre) sabe que esta esperando el si.
    assert "el ticket de soporte «Jarvis no abre la voz»: lo hace `confirmar_ticket_soporte`." in \
        confirmacion.para_prompt(ed.id, ed.nombre)

    texto = _herramienta("confirmar_ticket_soporte", {}, ed)
    assert "Listo: el ticket «Jarvis no abre la voz» llego al equipo de soporte de Nebo" in texto
    assert len(monitor["pedidos"]) == 1
    assert confirmacion.para_prompt(ed.id, ed.nombre) == ""

    # Un «si» repetido no manda otro.
    texto = _herramienta("confirmar_ticket_soporte", {}, ed)
    assert "No hay ningun ticket preparado" in texto
    assert len(monitor["pedidos"]) == 1


def test_urgente_avisa_al_preparar(monitor):
    texto = _herramienta("crear_ticket_soporte", {"titulo": "Camila caida", "descripcion": "No responde nada.",
                                                  "prioridad": "urgente"}, acceso.por_defecto())
    assert "prioridad urgente" in texto and "aviso critico" in texto


def test_sin_descripcion_pide_lo_que_falta(monitor):
    texto = _herramienta("crear_ticket_soporte", {"titulo": "Algo falla", "descripcion": " "}, acceso.por_defecto())
    assert "Falta la descripcion" in texto and tickets.pendiente_de("admin") is None


def test_si_el_monitor_falla_queda_preparado_para_reintentar(monitor):
    ed = acceso.por_defecto()
    _herramienta("crear_ticket_soporte", {"titulo": "Algo falla", "descripcion": "Detalle"}, ed)
    monitor["respuesta"] = lambda p: httpx.Response(503, text="mantenimiento")
    assert "no acepto el ticket" in _herramienta("confirmar_ticket_soporte", {}, ed)
    assert tickets.pendiente_de(ed.id) is not None
    monitor["respuesta"] = lambda p: httpx.Response(201, json={"ok": True, "id": "T-ok"})
    assert "Listo" in _herramienta("confirmar_ticket_soporte", {}, ed)
    assert len(monitor["pedidos"]) == 2


def test_la_herramienta_de_confirmar_no_pide_un_segundo_si():
    descripcion = herramientas.REGISTRO["confirmar_ticket_soporte"]["esquema"]["description"]
    assert "una sola pregunta" in descripcion and "SOLO despues" not in descripcion


# ---------------------------------------------------------------- el canal

def test_canal_del_chat(monitor):
    ana = _org()
    _herramienta("crear_ticket_soporte", {"titulo": "Algo", "descripcion": "Falla"}, ana)
    _herramienta("confirmar_ticket_soporte", {}, ana)
    assert "- Canal: chat (web)" in _cuerpo(monitor["pedidos"][0])["description"]


def test_canal_del_reloj_y_panel(monitor):
    assert tickets.etiqueta_canal("chat", "reloj-sin-vincular") == "chat (reloj)"
    assert tickets.etiqueta_canal("chat", "panel-conversaciones") == "chat (panel conversaciones)"
    assert tickets.etiqueta_canal("voz en vivo", "navegador") == "voz en vivo (web)"
    assert tickets.etiqueta_canal("voz en vivo (telefono)", "lentes") == "voz en vivo (telefono)"


def test_canal_de_la_voz_en_vivo_de_los_lentes(monitor):
    ana = _org()
    _herramienta("crear_ticket_soporte", {"titulo": "Algo", "descripcion": "Falla"}, ana,
                 dispositivo="lentes", canal="voz en vivo (lentes)")
    _herramienta("confirmar_ticket_soporte", {}, ana, dispositivo="lentes", canal="voz en vivo (lentes)")
    assert "- Canal: voz en vivo (lentes)" in _cuerpo(monitor["pedidos"][0])["description"]


def test_la_voz_en_vivo_de_la_web_pasa_por_api_herramienta(monitor):
    from backend.main import app

    c = TestClient(app)
    r = c.post("/api/herramienta", json={"nombre": "crear_ticket_soporte",
                                         "argumentos": json.dumps({"titulo": "Algo", "descripcion": "Falla"})})
    assert r.status_code == 200 and "Ticket listo" in r.json()["resultado"]
    r = c.post("/api/herramienta", json={"nombre": "confirmar_ticket_soporte", "argumentos": "{}"})
    assert r.status_code == 200 and "Listo" in r.json()["resultado"]
    assert "- Canal: voz en vivo (web)" in _cuerpo(monitor["pedidos"][0])["description"]


# ---------------------------------------------------------------- disponible en todos los canales

NOMBRES = {"crear_ticket_soporte", "confirmar_ticket_soporte", "ver_mis_tickets"}


def test_las_herramientas_estan_en_el_chat_y_en_la_voz_en_vivo(monkeypatch):
    monkeypatch.setattr(cerebro, "_donde_quedaron", lambda usuario: "")
    assert NOMBRES <= {h.get("name") for h in cerebro.catalogo_de_herramientas(con_conectores=False)}
    sesion = cerebro.configuracion_de_sesion(acceso.por_defecto())
    assert NOMBRES <= {h.get("name") for h in sesion["tools"]}
    lentes = voz_lentes.construir_sesion(sesion)
    assert NOMBRES <= {h.get("name") for h in lentes["tools"]}
    telefono = voz_lentes.construir_sesion(sesion, telefono=True)
    assert NOMBRES <= {h.get("name") for h in telefono["tools"]}


def test_el_prompt_dice_cuando_usarlas(monkeypatch):
    monkeypatch.setattr(cerebro, "_donde_quedaron", lambda usuario: "")
    for texto in (cerebro.instrucciones(acceso.por_defecto()),
                  cerebro.configuracion_de_sesion(acceso.por_defecto())["instructions"]):
        assert "Soporte de Nebo (tickets):" in texto
        assert "`crear_ticket_soporte`" in texto and "`confirmar_ticket_soporte`" in texto
        assert "No es para tareas personales" in texto
        assert "Urgente SOLO si" in texto


# ---------------------------------------------------------------- mis tickets

def test_ver_mis_tickets(monitor):
    ed = acceso.por_defecto()
    assert "No has mandado" in _herramienta("ver_mis_tickets", {}, ed)
    tickets.crear(ed, "Primero", "x", "baja")
    tickets.crear(ed, "Segundo", "x", "alta")
    tickets.crear(_org(), "De otra persona", "x")
    texto = _herramienta("ver_mis_tickets", {}, ed)
    assert "«Primero» · prioridad baja · id T-1" in texto
    assert "«Segundo» · prioridad alta · id T-2" in texto
    assert "De otra persona" not in texto


# ---------------------------------------------------------------- por el panel de JH

PANEL_URL = "https://panel.ejemplo/api/tickets/externo"
CLAVE_PANEL = "clave-del-panel-de-pruebas"
CARLOS = acceso.Usuario(id="sb-307feffe-3f24-4704-a32c-efe713cf6073", nombre="Carlos Garcia", rol="usuario")


@pytest.fixture
def panel(monitor, monkeypatch):
    """Panel y Monitor en el mismo transporte falso; cada uno contesta lo suyo."""
    estado = {"respuesta": lambda pedido: httpx.Response(200, json={"ok": True, "id": "57", "externalId": "T88"})}
    del_monitor = monitor["respuesta"]

    def responder(pedido):
        if str(pedido.url) == PANEL_URL:
            return estado["respuesta"](pedido)
        return del_monitor(pedido)

    monitor["respuesta"] = responder
    monkeypatch.setenv("JARVIS_TICKETS_PANEL_URL", PANEL_URL)
    monkeypatch.setenv("JARVIS_TICKETS_PANEL_CLAVE", CLAVE_PANEL)
    monkeypatch.delenv("JARVIS_TICKETS_SIN_PANEL", raising=False)
    estado["pedidos"] = monitor["pedidos"]
    return estado


def test_el_ticket_de_alguien_de_jh_sale_por_el_panel(panel):
    hecho = tickets.crear(CARLOS, "No encuentra el 307089", "Lo busque por codigo y no salio.", "alta",
                          "Error / falla", "voz (telefono)")
    assert hecho["id_monitor"] == "T88"
    assert hecho["duplicado"] is False
    [pedido] = panel["pedidos"]
    assert str(pedido.url) == PANEL_URL
    assert pedido.headers["x-api-key"] == CLAVE_PANEL
    cuerpo = _cuerpo(pedido)
    assert cuerpo["userId"] == CARLOS.id
    assert cuerpo["origin"] == "jarvis"
    assert cuerpo["title"] == "No encuentra el 307089"
    assert cuerpo["priority"] == "high"
    assert cuerpo["reportedBy"] == "Carlos Garcia"
    assert "Contexto (lo agrega Jarvis)" in cuerpo["description"]
    assert [t["id_monitor"] for t in tickets.listar(CARLOS.id)] == ["T88"]


def test_si_el_panel_falla_sale_directo_al_monitor(panel):
    panel["respuesta"] = lambda pedido: httpx.Response(502, json={"error": "El gestor de tareas respondió 500"})
    hecho = tickets.crear(CARLOS, "Falla algo", "Detalle.", "media")
    assert hecho["id_monitor"] == "T-2"
    assert [str(p.url) for p in panel["pedidos"]] == [PANEL_URL, tickets.URL_POR_DEFECTO]
    assert "userId" not in _cuerpo(panel["pedidos"][1])


def test_si_el_panel_no_responde_sale_directo_al_monitor(panel):
    def caido(pedido):
        raise httpx.ConnectError("sin red", request=pedido)
    panel["respuesta"] = caido
    hecho = tickets.crear(CARLOS, "Falla algo", "Detalle.", "media")
    assert hecho["id_monitor"] == "T-2"
    assert str(panel["pedidos"][-1].url) == tickets.URL_POR_DEFECTO


def test_el_panel_lo_acepta_aunque_el_gestor_no_de_id_y_no_se_duplica(panel):
    panel["respuesta"] = lambda pedido: httpx.Response(200, json={"ok": True, "id": "58", "externalId": None})
    hecho = tickets.crear(CARLOS, "Sin id", "Detalle.")
    assert hecho["id_monitor"] == ""
    assert [str(p.url) for p in panel["pedidos"]] == [PANEL_URL]


def test_los_de_la_lista_sin_panel_siguen_directo_al_monitor(panel, monkeypatch):
    monkeypatch.setenv("JARVIS_TICKETS_SIN_PANEL", "sb-otro, " + CARLOS.id)
    tickets.crear(CARLOS, "Prueba", "Esto es una prueba.", "baja")
    assert [str(p.url) for p in panel["pedidos"]] == [tickets.URL_POR_DEFECTO]


def test_un_superadmin_que_no_esta_en_la_lista_sale_por_el_panel(panel, monkeypatch):
    monkeypatch.setenv("JARVIS_SUPERADMINS", CARLOS.id)
    tickets.crear(CARLOS, "Prueba", "Esto es una prueba.", "baja")
    assert [str(p.url) for p in panel["pedidos"]] == [PANEL_URL]


def test_las_cuentas_que_no_son_del_panel_van_directo(panel):
    ana = _org()
    tickets.crear(ana, "Otra cosa", "Detalle.")
    assert [str(p.url) for p in panel["pedidos"]] == [tickets.URL_POR_DEFECTO]


def test_sin_el_panel_configurado_va_directo(monitor, monkeypatch):
    monkeypatch.delenv("JARVIS_TICKETS_PANEL_URL", raising=False)
    monkeypatch.setenv("JARVIS_TICKETS_PANEL_CLAVE", CLAVE_PANEL)
    assert tickets.va_por_el_panel(CARLOS) is False
    tickets.crear(CARLOS, "Algo", "Detalle.")
    assert [str(p.url) for p in monitor["pedidos"]] == [tickets.URL_POR_DEFECTO]
