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
