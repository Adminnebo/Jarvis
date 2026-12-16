"""Mensajes programados (mensajes_programados.py): «mandale a Lucas en 4 horas que...».

Nada sale a WhatsApp: zernio.enviar / evolution_wa.enviar estan simulados en cada prueba y la
prueba falla si algo intenta mandar sin la simulacion."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import (acceso, basedatos, cerebro, confirmacion, dispositivos, evolution_wa, herramientas, integraciones,
                     mensajes_programados as mp, whatsapp, whatsapp_chats, zernio)


@pytest.fixture(autouse=True)
def sin_borradores():
    """Lo preparado vive en memoria (como en responder_chat): cada prueba empieza sin nada."""
    mp._borradores.clear()   # noqa: SLF001
    yield
    mp._borradores.clear()   # noqa: SLF001


@pytest.fixture
def enviados(monkeypatch):
    """u1 (y u2) con WhatsApp conectado por Zernio; el chat c-lucas es «Lucas Perez». Los envios
    quedan en la lista en vez de salir."""
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    monkeypatch.setattr(zernio, "perfil_de", lambda u, n: "p1")
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: object() if u in ("u1", "u2") else None)
    monkeypatch.setattr(whatsapp, "numeros_propios", lambda: {"18090000000"})
    for usuario, cuenta in (("u1", "acc-1"), ("u2", "acc-2")):
        integraciones.iniciar_whatsapp(usuario, usuario)
        integraciones.guardar_whatsapp(usuario, cuenta, "+1 809 555 1234")

    def conversacion(conv, cuenta):
        if conv != "c-lucas":
            raise zernio.ErrorZernio("not found", 404)
        return {"participantName": "Lucas Perez", "participantId": "+18095550000"}

    monkeypatch.setattr(zernio, "conversacion", conversacion)
    lista = []
    monkeypatch.setattr(zernio, "enviar", lambda conv, cuenta, texto, clave: lista.append(
        {"conv": conv, "cuenta": cuenta, "texto": texto, "clave": clave}) or "wamid.1")
    monkeypatch.setattr(evolution_wa, "enviar", lambda *a, **k: pytest.fail("no deberia ir por Evolution"))
    return lista


def _herramienta(nombre, usuario="u1", **args):
    return herramientas.ejecutar(nombre, json.dumps(args), usuario)


def _ahora():
    return datetime.now(timezone.utc)


def _filas(usuario_id="u1"):
    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute(
            "SELECT * FROM mensajes_programados WHERE usuario_id = ? ORDER BY creado, enviar", (usuario_id,))]


def _entregas(usuario_id="u1"):
    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute(
            "SELECT * FROM entregas WHERE usuario_id = ? AND tipo = ? ORDER BY creado", (usuario_id, mp.TIPO))]


def _programado(usuario="u1", texto="Ya llego el pedido", cuando="en 4 horas") -> dict:
    mp.programar(usuario, "c-lucas", texto, cuando)
    mp.confirmar(usuario)
    return _filas(usuario)[-1]


def _mover(id_msg, **campos):
    asignar = ", ".join(f"{k} = ?" for k in campos)
    with basedatos.conexion() as con:
        con.execute(f"UPDATE mensajes_programados SET {asignar} WHERE id = ?", (*campos.values(), id_msg))


def _iso(momento):
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Programar con una sola confirmacion
# --------------------------------------------------------------------------

def test_programar_muestra_el_borrador_y_no_guarda_hasta_el_si(enviados):
    texto = _herramienta("programar_mensaje", id="c-lucas", texto="Ya llego el pedido", cuando="en 4 horas")
    assert "Lucas Perez" in texto and "Ya llego el pedido" in texto and "en 4 h" in texto
    assert "confirmar_mensaje_programado" in texto
    assert _filas() == [] and enviados == []
    # En el chat de texto el «si» del turno siguiente sabe que hay algo esperando.
    assert any(h == "confirmar_mensaje_programado" for _, h in confirmacion.pendientes("u1"))

    hecho = _herramienta("confirmar_mensaje_programado")
    assert hecho.startswith("Listo: le mando a Lucas Perez") and "[id " in hecho
    (fila,) = _filas()
    assert (fila["conversacion"], fila["destinatario"], fila["estado"]) == ("c-lucas", "Lucas Perez", "pendiente")
    falta = datetime.fromisoformat(fila["enviar"]) - _ahora()
    assert timedelta(hours=3, minutes=58) < falta <= timedelta(hours=4)
    assert enviados == []   # no sale ahora: sale a su hora

    # Un «si» repetido no lo programa dos veces.
    assert "No hay un mensaje programado esperando" in _herramienta("confirmar_mensaje_programado")
    assert len(_filas()) == 1


def test_solo_chats_que_ya_existen(enviados):
    texto = _herramienta("programar_mensaje", id="Lucas", texto="hola", cuando="en 1 hora")
    assert "no empiezo chats nuevos" in texto and "buscar_chats" in texto
    assert _herramienta("confirmar_mensaje_programado").startswith("No hay")


def test_sin_whatsapp_conectado_lo_dice(enviados):
    integraciones.marcar_desconectado("u1", "x", app="whatsapp")
    assert "Integraciones" in _herramienta("programar_mensaje", id="c-lucas", texto="hola", cuando="en 1 hora")


@pytest.mark.parametrize("cuando, error", [
    ("algun dia", "No entendi cuando"),
    ("2020-01-01 10:00", "ya paso"),
    ("en 40 dias", "como mucho 30 dias"),
])
def test_hora_que_no_sirve(enviados, cuando, error):
    assert error in _herramienta("programar_mensaje", id="c-lucas", texto="hola", cuando=cuando)


def test_texto_vacio_o_muy_largo(enviados):
    assert "no tiene texto" in _herramienta("programar_mensaje", id="c-lucas", texto="  ", cuando="en 1 hora")
    assert "muy largo" in _herramienta("programar_mensaje", id="c-lucas", texto="x" * 2001, cuando="en 1 hora")


def test_tope_de_pendientes_por_persona(enviados):
    for i in range(mp.MAX_PENDIENTES):
        _programado(texto=f"mensaje {i}")
    assert "maximo" in _herramienta("programar_mensaje", id="c-lucas", texto="uno mas", cuando="en 1 hora")
    # El tope es por persona: u2 sigue pudiendo.
    _programado(usuario="u2")
    # Cancelado uno, hay lugar otra vez.
    mp.cancelar("u1", _filas()[0]["id"])
    assert "Lucas Perez" in _herramienta("programar_mensaje", id="c-lucas", texto="uno mas", cuando="en 1 hora")


# --------------------------------------------------------------------------
# Mandar a su hora, a lo sumo una vez
# --------------------------------------------------------------------------

def test_sale_a_su_hora_una_sola_vez_y_avisa(enviados):
    fila = _programado(cuando="en 1 hora")
    assert mp.revisar() == 0 and enviados == []   # todavia no toca

    despues = datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=30)
    assert mp.revisar(despues) == 1
    ((envio),) = enviados
    assert (envio["conv"], envio["cuenta"], envio["texto"]) == ("c-lucas", "acc-1", "Ya llego el pedido")
    assert envio["clave"] == fila["clave"]   # la clave de idempotencia de Zernio es la de la fila
    (fila,) = _filas()
    assert fila["estado"] == "enviado" and fila["enviado"]

    (aviso,) = _entregas()
    assert aviso["titulo"].startswith("Le mandé a Lucas Perez: «Ya llego el pedido»")
    assert aviso["enlace"] == "/#recordatorios" and aviso["telefono"] == 1

    assert mp.revisar(despues + timedelta(minutes=1)) == 0   # otra vuelta (o tras reiniciar) no lo repite
    assert len(enviados) == 1 and len(_entregas()) == 1


def test_dos_vueltas_con_la_misma_fila_no_lo_mandan_dos_veces(enviados):
    fila = _programado(cuando="en 1 hora")
    ahora = datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5)
    # Las dos leyeron la fila 'pendiente' antes de que ninguna la tomara.
    assert mp._mandar(dict(fila), ahora) is True   # noqa: SLF001
    assert mp._mandar(dict(fila), ahora) is False   # noqa: SLF001
    assert len(enviados) == 1


def test_cortado_a_mitad_no_se_reintenta_y_avisa_que_revise(enviados):
    fila = _programado(cuando="en 1 hora")
    ahora = datetime.fromisoformat(fila["enviar"]) + timedelta(minutes=10)
    # El proceso la tomo y se cayo antes de anotar si salio.
    _mover(fila["id"], estado="enviando", actualizado=_iso(ahora - timedelta(minutes=mp.ATASCADO_MIN + 1)))
    mp.revisar(ahora)
    assert enviados == []
    (fila,) = _filas()
    assert fila["estado"] == "fallido" and fila["dudoso"] == 1 and "no sé si salió" in fila["error"]
    (aviso,) = _entregas()
    assert aviso["titulo"].startswith("No sé si le llegó") and aviso["urgente"] == 1


def test_uno_que_se_esta_mandando_ahora_no_se_toca(enviados):
    fila = _programado(cuando="en 1 hora")
    ahora = datetime.fromisoformat(fila["enviar"]) + timedelta(minutes=1)
    _mover(fila["id"], estado="enviando", actualizado=_iso(ahora - timedelta(minutes=1)))
    mp.revisar(ahora)
    assert _filas()[0]["estado"] == "enviando" and enviados == [] and _entregas() == []


def test_si_se_paso_un_poco_igual_sale(enviados):
    fila = _programado(cuando="en 1 hora")
    assert mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(minutes=mp.TARDE_MAX_MIN - 5)) == 1
    assert len(enviados) == 1


def test_si_se_paso_mucho_no_sale_y_avisa(enviados):
    fila = _programado(cuando="en 1 hora")
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(minutes=mp.TARDE_MAX_MIN + 15))
    assert enviados == []
    (fila,) = _filas()
    assert fila["estado"] == "vencido" and "pídemelo otra vez" in fila["error"]
    (aviso,) = _entregas()
    assert "se pasó la hora" in aviso["titulo"] and "Ya llego el pedido" in aviso["texto"]


def test_whatsapp_desconectado_falla_y_avisa_con_el_motivo(enviados):
    fila = _programado(cuando="en 1 hora")
    integraciones.marcar_desconectado("u1", "se cayo", app="whatsapp")
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5))
    assert enviados == []
    (fila,) = _filas()
    assert fila["estado"] == "fallido" and fila["dudoso"] == 0 and "No tienes WhatsApp conectado" in fila["error"]
    (aviso,) = _entregas()
    assert aviso["titulo"] == "No le pude mandar el mensaje a Lucas Perez"
    assert "No tienes WhatsApp conectado" in aviso["texto"] and aviso["urgente"] == 1
    assert mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(minutes=2)) == 0   # no se reintenta


def test_fuera_de_la_ventana_de_24h_lo_explica(enviados, monkeypatch):
    def rechaza(*a):
        raise zernio.ErrorZernio("outside the allowed window", 400, "platform_api_error",
                                 {"platformError": {"code": 131047}})

    monkeypatch.setattr(zernio, "enviar", rechaza)
    fila = _programado(cuando="en 1 hora")
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5))
    assert "24 horas" in _filas()[0]["error"] and "24 horas" in _entregas()[0]["texto"]


def test_si_whatsapp_no_contesta_a_tiempo_queda_dudoso(enviados, monkeypatch):
    def lento(*a):
        try:
            raise httpx.ReadTimeout("timed out")
        except httpx.ReadTimeout as error:
            raise zernio.ErrorZernio(f"No se pudo hablar con Zernio: {error}") from error

    monkeypatch.setattr(zernio, "enviar", lento)
    fila = _programado(cuando="en 1 hora")
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5))
    (fila,) = _filas()
    assert fila["estado"] == "fallido" and fila["dudoso"] == 1
    assert _entregas()[0]["titulo"].startswith("No sé si le llegó")


def test_sin_acceso_a_jarvis_no_se_manda(enviados, monkeypatch):
    fila = _programado(cuando="en 1 hora")
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: None)
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5))
    assert enviados == [] and _filas()[0]["estado"] == "fallido" and _entregas() == []


def test_por_evolution_va_por_el_mismo_camino(enviados, monkeypatch):
    por_evolution = []
    monkeypatch.setattr(whatsapp_chats, "_instancia", lambda u: "jarvis-u1")
    monkeypatch.setattr(whatsapp_chats, "_nombre_de_chat_evolution", lambda inst, jid: "Lucas")
    monkeypatch.setattr(evolution_wa, "enviar", lambda inst, jid, texto: por_evolution.append((inst, jid, texto)) or "id")
    mp.programar("u1", "18095550000@s.whatsapp.net", "hola Lucas", "en 1 hora")
    mp.confirmar("u1")
    (fila,) = _filas()
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5))
    assert por_evolution == [("jarvis-u1", "18095550000@s.whatsapp.net", "hola Lucas")] and enviados == []


# --------------------------------------------------------------------------
# Ver, cambiar y cancelar
# --------------------------------------------------------------------------

def test_ver_cambiar_y_cancelar_por_herramientas(enviados):
    fila = _programado(cuando="en 2 horas")
    lista = _herramienta("ver_mensajes_programados")
    assert "a Lucas Perez" in lista and fila["id"] in lista

    cambiado = _herramienta("cambiar_mensaje_programado", id=fila["id"], texto="Llega mañana", cuando="en 3 horas")
    assert cambiado.startswith("Cambiado: le mando a Lucas Perez") and "Llega mañana" in cambiado
    nueva = _filas()[0]
    assert nueva["texto"] == "Llega mañana" and nueva["enviar"] > fila["enviar"]
    assert "Dime que cambio" in _herramienta("cambiar_mensaje_programado", id=fila["id"])

    assert _herramienta("cancelar_mensaje_programado", id=fila["id"]).startswith("Cancelado")
    assert "ya estaba cancelado" in _herramienta("cancelar_mensaje_programado", id=fila["id"])
    assert "No tienes mensajes programados" in _herramienta("ver_mensajes_programados")
    assert "cancelado" in _herramienta("ver_mensajes_programados", cuales="pasados")
    mp.revisar(_ahora() + timedelta(hours=4))
    assert enviados == []   # cancelado no sale


def test_no_se_cambia_ni_cancela_lo_que_ya_salio(enviados):
    fila = _programado(cuando="en 1 hora")
    mp.revisar(datetime.fromisoformat(fila["enviar"]) + timedelta(seconds=5))
    assert "ya salio" in _herramienta("cancelar_mensaje_programado", id=fila["id"])
    assert "ya salio" in _herramienta("cambiar_mensaje_programado", id=fila["id"], texto="otro")


def test_cada_persona_ve_y_toca_solo_lo_suyo(enviados):
    fila = _programado()
    assert "No tienes mensajes" in _herramienta("ver_mensajes_programados", usuario="u2")
    assert "No encontre" in _herramienta("cancelar_mensaje_programado", usuario="u2", id=fila["id"])
    assert _filas()[0]["estado"] == "pendiente"


def test_lo_resuelto_se_borra_al_mes(enviados):
    fila = _programado()
    mp.cancelar("u1", fila["id"])
    pendiente = _programado(texto="otro")
    mp.podar(_ahora() + timedelta(days=mp.GUARDAR_DIAS + 1))
    assert [f["id"] for f in _filas()] == [pendiente["id"]]   # el pendiente no se toca


# --------------------------------------------------------------------------
# Chat, voz y voz en vivo
# --------------------------------------------------------------------------

NOMBRES = {"programar_mensaje", "confirmar_mensaje_programado", "ver_mensajes_programados",
           "cambiar_mensaje_programado", "cancelar_mensaje_programado"}


def test_herramientas_en_chat_voz_y_voz_en_vivo(monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    assert NOMBRES <= {e["name"] for e in herramientas.esquemas()}
    ana = acceso.Usuario("u", "Ana", "usuario")
    sesion = cerebro.configuracion_de_sesion(ana)   # la de la voz en vivo (web, reloj y lentes)
    assert NOMBRES <= {t["name"] for t in sesion["tools"]}
    assert "programar_mensaje" in sesion["instructions"] and "programar_mensaje" in cerebro.instrucciones(ana)
    monkeypatch.delenv("ZERNIO_API_KEY")
    assert not NOMBRES & {e["name"] for e in herramientas.esquemas()}


# --------------------------------------------------------------------------
# La pestaña (Recordatorios › Mensajes)
# --------------------------------------------------------------------------

def test_api_lista_y_cancela_solo_lo_propio(enviados):
    from fastapi.testclient import TestClient

    from backend.main import app

    yo = acceso.por_defecto().id
    ahora = _iso(_ahora())
    with basedatos.conexion() as con:
        for id_msg, usuario in (("m-mio", yo), ("m-ajeno", "u1")):
            con.execute("INSERT INTO mensajes_programados (id, usuario_id, conversacion, destinatario, texto, enviar, "
                        "clave, creado, actualizado) VALUES (?, ?, 'c-lucas', 'Lucas', 'hola', ?, 'k', ?, ?)",
                        (id_msg, usuario, _iso(_ahora() + timedelta(hours=1)), ahora, ahora))
    cliente = TestClient(app)
    (m,) = cliente.get("/api/mensajes-programados").json()["mensajes"]
    assert (m["id"], m["destinatario"], m["estado"]) == ("m-mio", "Lucas", "pendiente")
    assert m["cuando_legible"].startswith(("hoy", "mañana"))
    assert cliente.post("/api/mensajes-programados/m-ajeno/cancelar").status_code == 404
    assert cliente.post("/api/mensajes-programados/m-mio/cancelar").status_code == 200
    assert cliente.post("/api/mensajes-programados/m-mio/cancelar").status_code == 409
    assert cliente.get("/api/mensajes-programados").json()["mensajes"] == []
    (pasado,) = cliente.get("/api/mensajes-programados?cuales=pasados").json()["mensajes"]
    assert pasado["estado"] == "cancelado"
    assert "vista-mensajes" in cliente.get("/apps/recordatorios").text


def test_la_tabla_existe_en_una_base_nueva():
    with basedatos.conexion() as con:
        columnas = {f[1] for f in con.execute("PRAGMA table_info(mensajes_programados)")}
    assert {"usuario_id", "conversacion", "destinatario", "texto", "enviar", "estado", "error", "dudoso",
            "clave", "creado", "actualizado", "enviado"} <= columnas
    with pytest.raises(sqlite3.IntegrityError), basedatos.conexion() as con:
        con.execute("INSERT INTO mensajes_programados (id, usuario_id) VALUES ('x', 'u1')")
