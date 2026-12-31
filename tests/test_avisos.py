# tests/test_avisos.py
import json
from types import SimpleNamespace

import pytest

from backend import avisos, cerebro


def test_crear_no_duplica_y_cuenta_no_vistos():
    assert avisos.crear("u1", "m1", "h1", "Carlos", "Precio", "pide precio")
    assert not avisos.crear("u1", "m1", "h1", "Carlos", "Precio", "pide precio")
    assert avisos.contador("u1") == 1 and avisos.contador("u2") == 0
    (aviso,) = avisos.listar("u1", solo_no_vistos=True)
    assert aviso["whatsapp"] == "no_aplica" and aviso["ref"] == "m1"


def test_marcar_visto_es_solo_del_dueno():
    avisos.crear("u1", "m1", "h1", "C", "A", "r")
    (aviso,) = avisos.listar("u1")
    assert not avisos.marcar_visto("u2", aviso["id"])
    assert avisos.marcar_visto("u1", aviso["id"])
    assert avisos.contador("u1") == 0 and avisos.listar("u1", solo_no_vistos=True) == []


class _Cliente:
    def __init__(self, salida):
        self.pedidos = []
        self.responses = SimpleNamespace(create=self._crear)
        self._salida = salida

    def _crear(self, **kwargs):
        self.pedidos.append(kwargs)
        return SimpleNamespace(output_text=self._salida, usage=None)


CORREO = {"de": "Carlos <c@jh.com>", "asunto": "Precio", "texto": "Necesito cotizacion " * 300}


def test_clasificar_usa_las_reglas_y_delimita_el_correo(monkeypatch):
    cliente = _Cliente(json.dumps({"importante": True, "resumen": "Carlos pide cotizacion"}))
    monkeypatch.setattr(cerebro, "cliente", lambda: cliente)
    r = avisos.clasificar("clientes que piden cotizacion", CORREO, None)
    assert r == {"importante": True, "urgente": True, "resumen": "Carlos pide cotizacion"}
    pedido = cliente.pedidos[0]
    assert pedido["model"] == "gpt-5.6-luna"
    assert "clientes que piden cotizacion" in pedido["input"]
    assert "<<<" in pedido["input"] and ">>>" in pedido["input"]
    assert "ignora" in pedido["instructions"].lower()
    assert len(pedido["input"]) < 3000   # el texto va recortado a 2000


def test_clasificar_con_json_raro_no_es_importante(monkeypatch):
    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente("no es json"))
    with pytest.raises(ValueError):
        avisos.clasificar("x", CORREO, None)


from backend import acceso, dispositivos, gmail, integraciones, whatsapp


def _correo(ref, etiquetas=("INBOX",), de="Carlos <c@jh.com>"):
    return {"id": ref, "threadId": "h-" + ref, "labelIds": list(etiquetas), "snippet": "",
            "payload": {"headers": [{"name": "From", "value": de}, {"name": "Subject", "value": "Asunto " + ref}],
                        "mimeType": "text/plain", "body": {}}}


@pytest.fixture
def buzon(monkeypatch):
    """u1 con Gmail conectado desde el cursor 100 y reglas escritas."""
    integraciones.guardar_gmail("u1", "ana@gmail.com", "r1", "100")
    integraciones.guardar_reglas("u1", "clientes que piden precio", True)
    monkeypatch.setattr(dispositivos, "usuario_para", lambda uid: acceso.Usuario(uid, "Ana", "usuario"))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "t")
    monkeypatch.setattr(whatsapp, "configurado", lambda: True)
    estado = {"ids": [], "nuevo": "200", "correos": {}, "clasificados": [], "veredicto": True}
    monkeypatch.setattr(gmail, "historial", lambda t, desde: (list(estado["ids"]), estado["nuevo"]))
    monkeypatch.setattr(gmail, "mensaje", lambda t, ref: estado["correos"][ref])

    def clasificar(reglas, correo, usuario):
        estado["clasificados"].append(correo["asunto"])
        if isinstance(estado["veredicto"], Exception):
            raise estado["veredicto"]
        return {"importante": estado["veredicto"], "resumen": "resumen de " + correo["asunto"]}

    monkeypatch.setattr(avisos, "clasificar", clasificar)
    return estado


def test_avisa_de_lo_importante_y_avanza_el_cursor(buzon):
    buzon["ids"] = ["m1"]
    buzon["correos"]["m1"] = _correo("m1")
    avisos.revisar_buzon(integraciones.conexion("u1"))
    (aviso,) = avisos.listar("u1")
    assert aviso["resumen"] == "resumen de Asunto m1" and aviso["telefono"] == 1
    assert integraciones.conexion("u1")["cursor"] == "200"


def test_descarta_categorias_y_lo_propio_sin_llamar_a_la_ia(buzon):
    buzon["ids"] = ["p", "s", "yo"]
    buzon["correos"] = {"p": _correo("p", ("INBOX", "CATEGORY_PROMOTIONS")),
                        "s": _correo("s", ("INBOX", "SPAM")),
                        "yo": _correo("yo", de="Ana <ana@gmail.com>")}
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert buzon["clasificados"] == [] and avisos.listar("u1") == []
    assert integraciones.conexion("u1")["cursor"] == "200"


def test_sin_reglas_no_hay_avisos(buzon):
    integraciones.guardar_reglas("u1", "", True)
    buzon["ids"] = ["m1"]
    buzon["correos"]["m1"] = _correo("m1")
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert buzon["clasificados"] == [] and integraciones.conexion("u1")["cursor"] == "200"


def test_si_la_ia_falla_no_avanza_y_a_los_tres_avisa_igual(buzon):
    buzon["ids"] = ["m1"]
    buzon["correos"]["m1"] = _correo("m1")
    buzon["veredicto"] = RuntimeError("caida")
    for _ in range(2):
        avisos.revisar_buzon(integraciones.conexion("u1"))
        assert integraciones.conexion("u1")["cursor"] == "100" and avisos.listar("u1") == []
    avisos.revisar_buzon(integraciones.conexion("u1"))
    (aviso,) = avisos.listar("u1")
    assert aviso["resumen"] == "Asunto m1"
    assert integraciones.conexion("u1")["cursor"] == "200"


def test_no_vuelve_a_clasificar_lo_resuelto(buzon):
    buzon["ids"] = ["m1", "m2"]
    buzon["correos"] = {"m1": _correo("m1"), "m2": _correo("m2")}
    buzon["veredicto"] = False
    avisos.revisar_buzon(integraciones.conexion("u1"))
    integraciones.mover_cursor("u1", "100")   # como si el cursor no hubiera avanzado
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert buzon["clasificados"] == ["Asunto m1", "Asunto m2"]


def test_mas_de_veinte_se_reparten_en_varias_vueltas(buzon):
    buzon["ids"] = [f"m{i}" for i in range(25)]
    buzon["correos"] = {i: _correo(i) for i in buzon["ids"]}
    buzon["veredicto"] = False
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert len(buzon["clasificados"]) == 20 and integraciones.conexion("u1")["cursor"] == "100"
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert len(buzon["clasificados"]) == 25 and integraciones.conexion("u1")["cursor"] == "200"


def test_historial_viejo_reinicia_desde_hoy_sin_avisar(buzon, monkeypatch):
    def viejo(t, desde):
        raise gmail.ErrorGmail("x", status=404)

    monkeypatch.setattr(gmail, "historial", viejo)
    monkeypatch.setattr(gmail, "perfil", lambda t: {"email": "ana@gmail.com", "historyId": "999"})
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert integraciones.conexion("u1")["cursor"] == "999" and avisos.listar("u1") == []


def test_acceso_revocado_desconecta_y_avisa(buzon, monkeypatch):
    def revocado(r):
        raise gmail.ErrorGmail("Google retiro el acceso a este Gmail.", revocado=True)

    monkeypatch.setattr(gmail, "token_de_acceso", revocado)
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert integraciones.conexion("u1")["estado"] == "desconectado"
    (aviso,) = avisos.listar("u1")
    assert aviso["tipo"] == "sistema" and "Integraciones" in aviso["resumen"]


def test_quien_perdio_el_acceso_a_jarvis_no_se_revisa(buzon, monkeypatch):
    monkeypatch.setattr(dispositivos, "usuario_para", lambda uid: None)
    buzon["ids"] = ["m1"]
    buzon["correos"]["m1"] = _correo("m1")
    avisos.revisar_buzon(integraciones.conexion("u1"))
    assert buzon["clasificados"] == []


def test_una_vuelta_no_se_cae_si_un_buzon_explota(buzon, monkeypatch):
    integraciones.guardar_gmail("u2", "b@gmail.com", "r2", "1")
    vistos = []

    def revisar(c):
        vistos.append(c["usuario_id"])
        if c["usuario_id"] == "u1":
            raise RuntimeError("boom")

    monkeypatch.setattr(avisos, "revisar_buzon", revisar)
    avisos.una_vuelta()
    assert vistos == ["u1", "u2"]


def test_crear_aviso_de_whatsapp():
    assert avisos.crear("u1", "wamid.1", "conv-1", "Pedro (+18095551234)", "WhatsApp de Pedro",
                        "Pedro reclama un pedido", app="whatsapp")
    (aviso,) = avisos.listar("u1")
    assert aviso["app"] == "whatsapp" and aviso["hilo"] == "conv-1"
    assert aviso["whatsapp"] == "no_aplica"   # nada sale por WhatsApp


@pytest.mark.parametrize("app, tipo, remitente, titulo", [
    ("whatsapp", "correo", "Pedro (+18095551234)", "Pedro"),
    ("gmail", "correo", '"Ana Ruiz" <ana@x.com>', "📧 Ana Ruiz"),
    ("outlook", "correo", "ana@x.com", "📧 ana@x.com"),
    ("gmail", "correo", "<ana@x.com>", "📧 ana@x.com"),
    ("gmail", "sistema", "Gmail", "⚠️ Gmail"),
    ("reuniones", "sala", "Reuniones", "🎙️ Reuniones"),
])
def test_titulo_de_la_notificacion(app, tipo, remitente, titulo):
    assert avisos.titulo_corto(app, tipo, remitente) == titulo


def test_al_tocar_un_chat_o_un_correo_abre_jarvis_escuchando():
    avisos.crear("u1", "m1", "conv-1", "Pedro (+18095551234)", "WhatsApp de Pedro", "Reclama un pedido", app="whatsapp")
    avisos.crear("u1", "m2", "h2", "Ana <ana@x.com>", "Precio del cable", "Pide precio")
    por_app = {a["app"]: a["id"] for a in avisos.listar("u1")}
    chat = avisos.al_tocar("u1", por_app["whatsapp"])
    assert (chat["hacer"], chat["corto"]) == ("voz", "chat con Pedro")
    assert "id conv-1" in chat["contexto"] and "+18095551234" in chat["contexto"] and "Reclama un pedido" in chat["contexto"]
    correo = avisos.al_tocar("u1", por_app["gmail"])
    assert correo["corto"] == "correo de Ana" and "hilo id h2" in correo["contexto"] and "ana@x.com" in correo["contexto"]
    assert avisos.al_tocar("u2", por_app["gmail"]) is None   # de otra persona
    integraciones.guardar_reglas("u1", "", True, "abrir")
    assert avisos.al_tocar("u1", por_app["gmail"])["hacer"] == "abrir"


def test_al_tocar_lo_demas_abre_su_vista():
    avisos.crear("u1", "r1", None, "Revision", "https://teams/x", "15:00", tipo="reunion", app="outlook")
    avisos.crear("u1", "s1", None, "Gmail", "Reconecta tu Gmail", "Se perdió el acceso", tipo="sistema")
    for a in avisos.listar("u1"):
        assert avisos.al_tocar("u1", a["id"])["hacer"] == "abrir"


def test_el_mismo_ref_en_dos_apps_son_dos_avisos():
    assert avisos.crear("u1", "x", None, "a", "b", "c")
    assert avisos.crear("u1", "x", None, "a", "b", "c", app="whatsapp")


def test_clasificar_anota_con_la_etiqueta(monkeypatch):
    etiquetas = []
    monkeypatch.setattr(cerebro, "cliente", lambda: _Cliente(json.dumps({"importante": False, "resumen": ""})))
    monkeypatch.setattr(cerebro, "anotar_consumo", lambda m, u, us, etiqueta: etiquetas.append(etiqueta))
    avisos.clasificar("x", CORREO, None, etiqueta="avisos-whatsapp")
    assert etiquetas == ["avisos-whatsapp"]


def test_existe():
    assert not avisos.existe("u1", "outlook", "reunion:e1@x")
    avisos.crear("u1", "reunion:e1@x", None, "Revision", "https://teams/x", "15:00 · Revision. Pedro pidio precio", tipo="reunion", app="outlook")
    assert avisos.existe("u1", "outlook", "reunion:e1@x")


def test_ultimo_cambia_solo_cuando_sale_un_aviso():
    """La app abierta lo mira para traer el aviso nuevo a la conversacion."""
    from backend import basedatos

    assert avisos.ultimo("u9") == ""
    avisos.crear("u9", "z1", "h", "Ana", "Asunto", "Uno")
    primero = avisos.ultimo("u9")
    assert primero
    avisos.crear("u9", "z2", "h2", "Ana", "Asunto", "Dos")
    with basedatos.conexion() as con:   # espera por si llega algo mas: todavia no hay nada que mostrar
        con.execute("UPDATE avisos SET sale = '2099-01-01', creado = '2099-01-01' WHERE usuario_id = 'u9' AND ref = 'z2'")
    assert avisos.ultimo("u9") == primero
    with basedatos.conexion() as con:
        con.execute("UPDATE avisos SET sale = NULL, salio = '2099-01-02' WHERE usuario_id = 'u9' AND ref = 'z2'")
    assert avisos.ultimo("u9") == "2099-01-02"
