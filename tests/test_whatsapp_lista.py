"""Una fila por persona en la vista de WhatsApp y las marcas de entregado / leido al dia."""

from backend import evolution_wa, integraciones, whatsapp_chats, whatsapp_lista
from tests.test_apps_whatsapp_api import cliente, conectado  # noqa: F401

NUMERO, LID = "18095550001@s.whatsapp.net", "777@lid"


def _chat(id_, cuando, **extra):
    return {"id": id_, "nombre": "Ana", "telefono": "18095550001", "ultimo": id_, "ultimo_id": f"m-{cuando}",
            "ultimo_mio": True, "ultimo_estado": "enviado", "ultimo_tipo": "texto", "no_leidos": 0,
            "actualizado": cuando, **extra}


def test_el_numero_y_el_lid_de_una_persona_son_una_fila():
    otra = _chat("888@lid", 5, telefono="18095550002")
    ana, beto = whatsapp_lista.juntar([_chat(NUMERO, 9, no_leidos=2), _chat(LID, 7, nombre=None), otra])
    assert ana["id"] == LID and ana["otros"] == [NUMERO] and ana["nombre"] == "Ana"
    assert (ana["ultimo_id"], ana["actualizado"], ana["no_leidos"]) == ("m-9", 9, 2)
    assert beto is otra


def test_dos_lid_sin_numero_no_se_juntan():
    # A un @lid sin numero la vista le pone de telefono sus propios digitos: no es un numero.
    chats = [_chat("777@lid", 9, telefono="777"), _chat("888@lid", 8, telefono="")]
    assert whatsapp_lista.juntar(chats) == chats


def test_la_marca_solo_avanza():
    whatsapp_lista.anotar("u1", "m-9", "leido")
    whatsapp_lista.anotar("u1", "m-9", "entregado")
    whatsapp_lista.anotar("u2", "m-7", "leido")
    a, b, c = whatsapp_lista.con_marcas("u1", [_chat(LID, 9), _chat("888@lid", 7), _chat("999@lid", 6, ultimo_mio=False)])
    assert (a["ultimo_estado"], b["ultimo_estado"], c["ultimo_estado"]) == ("leido", "enviado", "enviado")


def test_el_webhook_anota_solo_lo_mio(conectado):  # noqa: F811
    fila = integraciones.instancia_evolution("admin")
    for id_, mio in (("m-9", True), ("m-7", False)):
        whatsapp_chats.recibir_evolution({"event": "messages.update", "instance": fila["instancia"], "data": {
            "keyId": id_, "remoteJid": LID, "fromMe": mio, "status": "DELIVERY_ACK"}}, fila["clave"])
    a, b = whatsapp_lista.con_marcas("admin", [_chat(LID, 9), _chat("888@lid", 7)])
    assert (a["ultimo_estado"], b["ultimo_estado"]) == ("entregado", "enviado")


def test_las_rutas_juntan_lista_y_mensajes(conectado, monkeypatch):  # noqa: F811
    monkeypatch.setattr(evolution_wa, "chats", lambda inst, limite=50: [_chat(NUMERO, 9), _chat(LID, 7)])
    whatsapp_lista.anotar("admin", "m-9", "leido")
    (ana,) = conectado.get("/api/apps/whatsapp/chats").json()["chats"]
    assert (ana["id"], ana["otros"], ana["ultimo_estado"]) == (LID, [NUMERO], "leido")

    def mensajes(inst, jid, limite=30, pagina=1):
        if jid == "roto@lid":
            raise evolution_wa.ErrorEvolution("caido")
        return [{"id": i, "jid": jid, "momento": m, "tipo": "texto", "texto": i, "entrante": True}
                for i, m in ({LID: [("b", 2), ("c", 3)], NUMERO: [("a", 1), ("c", 3), ("d", 4)]}[jid])]

    monkeypatch.setattr(evolution_wa, "mensajes", mensajes)
    pide = lambda otros: [m["id"] for m in conectado.get(  # noqa: E731
        f"/api/apps/whatsapp/chats/{LID}/mensajes", params={"otros": otros}).json()["mensajes"]]
    assert pide("") == ["b", "c"]
    assert pide(f"{NUMERO},roto@lid,123@g.us") == ["a", "b", "c", "d"]


def test_un_mensaje_guardado_dos_veces_sale_una(monkeypatch):
    registro = {"key": {"id": "x", "remoteJid": LID, "fromMe": True}, "message": {"conversation": "hola"},
                "messageTimestamp": 5}
    monkeypatch.setattr(evolution_wa, "_llamar", lambda *a, **k: {"messages": {"records": [
        registro, {**registro, "MessageUpdate": [{"status": "READ"}]}]}})
    (m,) = evolution_wa.mensajes("i", LID)
    assert m["estado"] == "leido"
