"""Notificaciones del telefono (avisos_telefono.py) y el READ que las quita."""

import asyncio
import json

from backend import avisos, avisos_telefono, basedatos, whatsapp_agenda, whatsapp_chats
from tests.test_whatsapp_evolution import conectado, evo, pendientes, upsert  # noqa: F401 - fixtures

JID = "18097778888@s.whatsapp.net"


def leido(clave, jid=JID, id_="m1", desde_mi=False, estado="READ"):
    return {"event": "messages.update", "instance": "jarvis-u1", "data": {
        "keyId": id_, "remoteJid": jid, "fromMe": desde_mi, "status": estado}}


def aviso(ref="m1", hilo=JID, remitente="Pedro (+18097778888)", usuario="u1", app="whatsapp"):
    avisos.crear(usuario, ref, hilo, remitente, "WhatsApp de Pedro", "Pedro reclama un pedido", False, app=app)


def test_lista_de_avisos_de_whatsapp_sin_ver():
    aviso()
    aviso(ref="c1", hilo="hilo-correo", remitente="ana@x.com", app="gmail")   # de correo: no va
    aviso(ref="otro", usuario="u2")
    (a,) = avisos_telefono.pendientes("u1")
    assert (a["jid"], a["nombre"], a["texto"]) == (JID, "Pedro", "Pedro reclama un pedido")


def test_la_lista_usa_el_nombre_de_la_agenda():
    whatsapp_agenda.guardar("u1", [{"nombre": "Pedro Taller", "numero": "+1 809 777 8888"}])
    aviso()
    assert avisos_telefono.pendientes("u1")[0]["nombre"] == "Pedro Taller"


def test_leido_en_el_telefono_quita_el_aviso(conectado):
    aviso()
    assert whatsapp_chats.recibir_evolution(leido(conectado["clave"]), conectado["clave"]) == "leido"
    assert avisos_telefono.pendientes("u1") == []


def test_que_el_otro_lea_lo_mio_no_quita_nada(conectado):
    aviso()
    whatsapp_chats.recibir_evolution(leido(conectado["clave"], desde_mi=True), conectado["clave"])
    whatsapp_chats.recibir_evolution(leido(conectado["clave"], estado="DELIVERY_ACK"), conectado["clave"])
    assert len(avisos_telefono.pendientes("u1")) == 1


def test_leido_antes_de_clasificar_ya_no_se_clasifica(conectado):
    clave = conectado["clave"]
    whatsapp_chats.recibir_evolution(upsert(clave, id_="m1"), clave)
    whatsapp_chats.recibir_evolution(upsert(clave, id_="m2", texto="otra cosa"), clave)
    whatsapp_chats.recibir_evolution(leido(clave, id_="m1"), clave)
    assert [p["mensaje_id"] for p in pendientes()] == ["m2"]   # lo que llego despues sigue


def test_leer_desde_jarvis_tambien_lo_quita():
    aviso()
    assert avisos_telefono.vistos_del_chat("u1", JID) == 1
    assert avisos_telefono.vistos_del_chat("u1", "") == 0
    assert avisos_telefono.pendientes("u1") == []


def test_el_flujo_manda_la_lista_cuando_cambia():
    class Peticion:
        def __init__(self):
            self.vueltas = 0

        async def is_disconnected(self):
            self.vueltas += 1
            return self.vueltas > 4

    async def correr():
        salida = []
        async for trozo in avisos_telefono.flujo("u1", peticion, revisar=0, latido=0):
            salida.append(trozo)
            if len(salida) == 1:
                aviso()
        return salida

    peticion = Peticion()
    salida = asyncio.run(correr())
    datos = [json.loads(t[6:]) for t in salida if t.startswith("data: ")]
    assert [len(d["avisos"]) for d in datos] == [0, 1]
    assert any(t.startswith(": latido") for t in salida)


# --------------------------------------------------------------------------
# Reuniones al telefono (2026-12-17): antes solo iban a la campanita
# --------------------------------------------------------------------------

def _reunion(usuario="u1", ref="reunion:e1@2026-12-17T12:30:00Z", app="outlook"):
    return avisos.crear(usuario, ref, None, "Reunión con Lucas", "https://teams.example/x",
                        "08:30 · Reunión con Lucas. Repasar el CRM.\nGrabar: https://jarvis/r/abc",
                        con_whatsapp=False, tipo="reunion", app=app)


def test_la_reunion_que_empieza_va_al_telefono_sin_enlaces():
    assert _reunion()
    lista = avisos_telefono.pendientes("u1")
    assert len(lista) == 1
    r = lista[0]
    assert r["canal"] == "jarvis" and r["tipo"] == "reunion" and r["jid"] == ""
    assert r["nombre"] == "📅 Reunión con Lucas"
    assert "Repasar el CRM" in r["texto"] and "http" not in r["texto"]


def test_la_reunion_vista_o_de_otro_no_va(monkeypatch):
    _reunion(usuario="otro")
    assert avisos_telefono.pendientes("u1") == []
    _reunion()
    [r] = avisos_telefono.pendientes("u1")
    avisos.marcar_visto("u1", r["id"])
    assert avisos_telefono.pendientes("u1") == []


def test_sin_canal_del_telefono_la_reunion_no_va():
    from backend import entrega

    entrega.guardar_canales("u1", telefono=False)
    _reunion(app="gmail")
    assert avisos_telefono.pendientes("u1") == []


def test_la_reunion_sale_por_web_push(monkeypatch):
    from backend import push_web

    mandados = []
    monkeypatch.setattr(push_web, "avisar", lambda uid, carga, urgente=False: mandados.append((uid, carga, urgente)))
    assert _reunion()
    assert not _reunion()   # el mismo aviso dos veces no sale dos veces
    [(uid, carga, urgente)] = mandados
    assert uid == "u1" and urgente and carga["url"] == "/#calendario"
    assert carga["titulo"] == "📅 Reunión con Lucas" and "http" not in carga["texto"]


def test_la_reunion_vieja_no_va_al_telefono():
    _reunion()
    with basedatos.conexion() as con:
        con.execute("UPDATE avisos SET creado = '2026-01-01T00:00:00+00:00' WHERE usuario_id = 'u1'")
    assert avisos_telefono.pendientes("u1") == []
