"""La agenda del telefono: el nombre con que la persona guardo a cada uno manda."""

import pytest

from backend import evolution_wa, integraciones, whatsapp_agenda, whatsapp_chats


@pytest.mark.parametrize("crudo, numero", [
    ("809-889-2024", "18098892024"), ("+1 (829) 555-0000", "18295550000"), ("0057 350 590 3076", "573505903076"),
    ("+573505903076", "573505903076"), ("555-1234", ""), ("3505903076", ""), ("", "")])
def test_normalizar(crudo, numero):
    assert whatsapp_agenda.normalizar(crudo) == numero


def test_guardar_reemplaza_toda_la_agenda():
    assert whatsapp_agenda.guardar("u1", [{"nombre": "Ana", "numero": "8095550002"},
                                          {"nombre": "Ana otra vez", "numero": "+1 809 555 0002"},
                                          {"nombre": "809 555 0003", "numero": "8095550003"}]) == 1
    assert whatsapp_agenda.nombres("u1") == {"18095550002": "Ana"}
    whatsapp_agenda.guardar("u1", [{"nombre": "Beto", "numero": "8295550004"}])
    assert whatsapp_agenda.nombres("u1") == {"18295550004": "Beto"}
    assert whatsapp_agenda.nombres("u2") == {}


@pytest.fixture
def conectado(monkeypatch):
    monkeypatch.setenv("EVOLUTION_URL", "https://evo")
    monkeypatch.setenv("EVOLUTION_API_KEY", "k")
    integraciones.preparar_evolution("u1")
    integraciones.conectar_evolution("u1", "18095551234")


def test_mandar_por_nombre_usa_la_agenda_y_marca_a_los_demas(conectado, monkeypatch):
    whatsapp_agenda.guardar("u1", [{"nombre": "Tulio JH", "numero": "8098892024"}])
    monkeypatch.setattr(evolution_wa, "nombres_de_contactos", lambda inst: {
        "18098892024@s.whatsapp.net": "Jh Tulio Cénen Nuñez", "18295550001@s.whatsapp.net": "Tulio Ramos"})
    monkeypatch.setattr(evolution_wa, "chats", lambda inst, limite=50: [])
    assert whatsapp_chats.contactos_por_nombre("u1", "tulio") == [
        {"nombre": "Tulio JH", "numero": "18098892024"}, {"nombre": "~ Tulio Ramos", "numero": "18295550001"}]
    # tambien por el nombre que se puso el contacto, pero se muestra el de la agenda
    assert whatsapp_chats.contactos_por_nombre("u1", "tulio nunez") == [{"nombre": "Tulio JH", "numero": "18098892024"}]


def test_buscar_chats_muestra_el_de_la_agenda_y_marca_los_demas(conectado, monkeypatch):
    whatsapp_agenda.guardar("u1", [{"nombre": "Tulio JH", "numero": "8098892024"}])
    monkeypatch.setattr(evolution_wa, "chats", lambda inst, limite=50: [
        {"id": "5@lid", "nombre": "Jh Tulio Cénen Nuñez", "telefono": "18098892024", "ultimo": "hola", "no_leidos": 0},
        {"id": "6@lid", "nombre": "Pedro", "telefono": "18097778888", "ultimo": "ok", "no_leidos": 0}])
    todos = whatsapp_chats.buscar("u1", "")
    assert "· Tulio JH (18098892024)" in todos and "· ~ Pedro (18097778888)" in todos
    assert "chat id 5@lid" in whatsapp_chats.buscar("u1", "Cénen")      # por el nombre que se puso


def test_nombre_a_mano_gana_y_sobrevive_a_la_agenda():
    whatsapp_agenda.guardar("u1", [{"nombre": "Ana", "numero": "8095550002"}])
    whatsapp_agenda.renombrar("u1", whatsapp_agenda.clave_de("x@lid", "18095550002"), "  Ana  de   JH ")
    whatsapp_agenda.renombrar("u1", whatsapp_agenda.clave_de("123@lid"), "Sin numero")
    whatsapp_agenda.guardar("u1", [{"nombre": "Ana nueva", "numero": "8095550002"}])   # resincroniza
    agenda = whatsapp_agenda.nombres("u1")
    assert agenda == {"18095550002": "Ana de JH", "123@lid": "Sin numero"}
    assert agenda.de_telefono and agenda.a_mano == {"18095550002", "123@lid"}
    chats = whatsapp_agenda.aplicar([
        {"id": "x@lid", "telefono": "18095550002", "nombre": "Anita"},
        {"id": "123@lid", "telefono": "", "nombre": "Pepe"},
        {"id": "9@lid", "telefono": "18295550009", "nombre": "Otro"}], agenda)
    assert [(c["nombre"], c.get("a_mano"), c.get("propio")) for c in chats] == [
        ("Ana de JH", True, False), ("Sin numero", True, False), ("Otro", None, True)]
    assert chats[0]["nombre_whatsapp"] == "Anita"
    whatsapp_agenda.borrar("u1")       # borrar la agenda no quita lo puesto a mano
    assert whatsapp_agenda.nombres("u1") == {"18095550002": "Ana de JH", "123@lid": "Sin numero"}
    whatsapp_agenda.renombrar("u1", "123@lid", "")   # vacio: lo quita
    assert "123@lid" not in whatsapp_agenda.nombres("u1")


def test_solo_nombres_a_mano_no_marca_a_los_demas():
    whatsapp_agenda.renombrar("u1", "18095550002", "Ana")
    agenda = whatsapp_agenda.nombres("u1")
    assert not agenda.de_telefono
    chats = whatsapp_agenda.aplicar([{"id": "a", "telefono": "18095550002", "nombre": "A"},
                                     {"id": "b", "telefono": "18295550009", "nombre": "B"}], agenda)
    assert [(c["nombre"], c.get("propio")) for c in chats] == [("Ana", False), ("B", None)]


def test_clave_de():
    assert whatsapp_agenda.clave_de("18095550002@s.whatsapp.net") == "18095550002"
    assert whatsapp_agenda.clave_de("55@lid", "+1 809 555 0002") == "18095550002"
    assert whatsapp_agenda.clave_de("55@lid") == "55@lid"
    assert whatsapp_agenda.clave_de("58360166617307@lid", "58360166617307") == "58360166617307@lid"


def test_sin_su_whatsapp_conectado_valen_los_contactos_guardados(monkeypatch):
    # Sin conectar, sale por el WhatsApp de Camila: el nombre guardado tiene que servir igual.
    from backend import whatsapp

    with pytest.raises(whatsapp.ErrorEnvio, match="No encontre a «Marcos»"):
        whatsapp._destino("u1", "Marcos")
    whatsapp_agenda.renombrar("u1", "18095550010", "Marcos Prueba")
    whatsapp_agenda.renombrar("u1", "123@lid", "Marcos sin numero")
    assert whatsapp._destino("u1", "marcos") == ("18095550010", "Marcos Prueba")
    with pytest.raises(whatsapp.ErrorEnvio):
        whatsapp._destino("u2", "Marcos")                    # el contacto es de quien lo guardo
    whatsapp_agenda.renombrar("u1", "18095550011", "Marcos Otro")
    with pytest.raises(whatsapp.ErrorEnvio, match="Hay 2 contactos"):
        whatsapp._destino("u1", "Marcos")
