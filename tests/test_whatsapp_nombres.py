"""Nombres para los chats sin nombre: barrido de sus mensajes y lo que trae el webhook."""

import time

from backend import evolution_wa, whatsapp_nombres


def chat(jid, nombre=None, telefono="18090000000"):
    return {"id": jid, "nombre": nombre, "telefono": telefono, "ultimo": ""}


def test_barre_los_chats_sin_nombre_una_sola_vez(monkeypatch):
    pedidos = []
    historia = {
        "1@lid": [{"entrante": True, "nombre": "Tulio"}, {"entrante": False, "nombre": "Lucas"}],
        "2@lid": [{"entrante": False, "nombre": "Lucas"}, {"entrante": True, "nombre": "18095551234"}],
    }
    monkeypatch.setattr(evolution_wa, "mensajes", lambda inst, jid, limite=30: pedidos.append(jid) or historia[jid])
    chats = [chat("1@lid"), chat("2@lid"), chat("3@lid", "Ana")]
    whatsapp_nombres.completar("jarvis-u1", chats)
    # el suyo, no el de quien escribe desde la cuenta; un "nombre" que es el numero no cuenta
    assert [c["nombre"] for c in chats] == ["Tulio", None, "Ana"]
    assert pedidos == ["1@lid", "2@lid"]

    otra_vez = [chat("1@lid"), chat("2@lid")]
    whatsapp_nombres.completar("jarvis-u1", otra_vez)
    assert [c["nombre"] for c in otra_vez] == ["Tulio", None]
    assert pedidos == ["1@lid", "2@lid"]   # guardado; el que no tenia, no se mira hasta el dia siguiente

    monkeypatch.setattr(time, "time", lambda: 10**12)
    whatsapp_nombres.completar("jarvis-u1", [chat("2@lid")])
    assert pedidos == ["1@lid", "2@lid", "2@lid"]


def test_barrido_por_tandas_y_tolera_errores(monkeypatch):
    def mensajes(inst, jid, limite=30):
        if jid == "0@lid":
            raise evolution_wa.ErrorEvolution("caido", 500)
        return [{"entrante": True, "nombre": f"N{jid}"}]

    monkeypatch.setattr(evolution_wa, "mensajes", mensajes)
    chats = [chat(f"{i}@lid") for i in range(whatsapp_nombres.MAX_POR_VEZ + 3)]
    whatsapp_nombres.completar("jarvis-u1", chats)
    assert chats[0]["nombre"] is None and chats[1]["nombre"] == "N1@lid"
    assert chats[-1]["nombre"] is None   # en la proxima llamada
    whatsapp_nombres.completar("jarvis-u1", chats)
    assert chats[-1]["nombre"] == f"N{len(chats) - 1}@lid"


def test_lo_que_aprende_el_webhook_no_pide_nada_a_evolution(monkeypatch):
    monkeypatch.setattr(evolution_wa, "mensajes", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no")))
    whatsapp_nombres.aprender("jarvis-u1", "7@lid", "  Jefferson  ")
    whatsapp_nombres.aprender("jarvis-u1", "1203@g.us", "Grupo")
    chats = [chat("7@lid")]
    whatsapp_nombres.completar("jarvis-u1", chats)
    assert chats[0]["nombre"] == "Jefferson"
    assert whatsapp_nombres.completar("jarvis-otra", [chat("7@lid", "X")])[0]["nombre"] == "X"


def test_el_numero_escondido_de_un_chat_lid_se_saca_de_sus_mensajes(monkeypatch):
    pedidos = []
    historia = [{"entrante": True, "nombre": "Jonas", "telefono": ""},
                {"entrante": False, "nombre": None, "telefono": "18098039601"},
                {"entrante": True, "nombre": "Jonas", "telefono": ""}]
    monkeypatch.setattr(evolution_wa, "mensajes", lambda inst, jid, limite=30: pedidos.append(jid) or historia)
    chats = [chat("5@lid", "Jonas", telefono="")]
    whatsapp_nombres.completar("jarvis-u1", chats)
    assert chats[0]["telefono"] == "18098039601"
    otra_vez = [chat("5@lid", "Jonas", telefono="")]
    whatsapp_nombres.completar("jarvis-u1", otra_vez)
    assert otra_vez[0]["telefono"] == "18098039601" and pedidos == ["5@lid"]   # guardado


def test_el_webhook_tambien_aprende_el_numero(monkeypatch):
    monkeypatch.setattr(evolution_wa, "mensajes", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no")))
    whatsapp_nombres.aprender("jarvis-u1", "8@lid", "", "18295550000")
    whatsapp_nombres.aprender("jarvis-u1", "8@lid", "Carla")
    chats = [chat("8@lid", telefono="")]
    whatsapp_nombres.completar("jarvis-u1", chats)
    assert (chats[0]["nombre"], chats[0]["telefono"]) == ("Carla", "18295550000")
