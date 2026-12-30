"""Manejar el visor de fotos por voz y por chat (backend/visor.py)."""
from types import SimpleNamespace as N

import pytest
from fastapi.testclient import TestClient

from backend import cerebro, herramientas, main, memoria, visor


def _pedir(accion, estado=""):
    with visor.con_estado(estado):
        return herramientas.ejecutar_completo("ver_en_grande", f'{{"accion": "{accion}"}}', "u1")


def test_la_orden_va_a_la_pantalla():
    for accion in ("abrir", "acercar", "alejar", "cerrar", "mostrar"):
        _, adjuntos = _pedir(accion)
        assert adjuntos == [{"tipo": "visor", "orden": {"accion": accion}}]
    assert _pedir("girar")[0].startswith("Error") and _pedir("girar")[1] == []


def test_en_el_chat_dice_si_no_hay():
    texto, adjuntos = _pedir("acercar", "nada")
    assert "no hay ninguna foto" in texto and not adjuntos
    texto, adjuntos = _pedir("cerrar", "hay")
    assert "No hay ninguna foto ni PDF abierto" in texto and not adjuntos
    assert _pedir("cerrar", "abierto")[1]


def test_una_foto_recien_mandada_ya_se_puede_abrir():
    assert visor.despues_de("nada", [{"tipo": "imagen", "url": "https://ejemplo.test/a.png"}]) == "hay"
    assert visor.despues_de("nada", [{"tipo": "meet", "url": "https://ejemplo.test"}]) == "nada"
    assert visor.despues_de("hay", [{"tipo": "visor", "orden": {"accion": "abrir"}}]) == "abierto"
    assert visor.despues_de("abierto", [{"tipo": "visor", "orden": {"accion": "cerrar"}}]) == "hay"
    assert visor.despues_de("", [{"tipo": "visor", "orden": {"accion": "abrir"}}]) == ""   # sin visor


def test_solo_se_ofrece_donde_hay_visor():
    nombres = lambda **k: [h.get("name") for h in cerebro.catalogo_de_herramientas(**k)]  # noqa: E731
    assert visor.NOMBRE not in nombres() and visor.NOMBRE in nombres(con_visor=True)


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    c = TestClient(main.app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return c


def _modelo_falso(monkeypatch, pedidos, llamar="acercar"):
    """Pide ver_en_grande en la primera ronda y contesta en la segunda."""
    def crear(**k):
        pedidos.append(k)
        primera = not any(isinstance(x, dict) and x.get("type") == "function_call_output" for x in k["input"])
        llamada = N(type="function_call", name="ver_en_grande", arguments=f'{{"accion": "{llamar}"}}', call_id="c1")
        if not primera:
            yield N(type="response.output_text.delta", delta="Listo.")
        yield N(type="response.completed", response=N(output=[llamada] if primera else [], usage=None))
    monkeypatch.setattr(cerebro, "cliente", lambda: N(responses=N(create=crear)))
    monkeypatch.setattr(cerebro, "para_reenviar", lambda item: {"type": "function_call", "call_id": "c1"})


def test_chat_con_visor(cliente, monkeypatch):
    pedidos = []
    _modelo_falso(monkeypatch, pedidos)
    r = cliente.post("/api/chat", json={"mensaje": "dale zoom", "visor": "hay"})
    assert '"orden": {"accion": "acercar"}' in r.text
    assert visor.NOMBRE in [h.get("name") for h in pedidos[0]["tools"]]
    assert "ver_en_grande" in pedidos[0]["instructions"]
    # La orden se usa una vez: no queda en el historial.
    guardado = [m for m in memoria.cargar_conversacion("admin") or [] if m.get("adjuntos")]
    assert not guardado


def test_chat_sin_visor_no_la_ve(cliente, monkeypatch):
    pedidos = []
    _modelo_falso(monkeypatch, pedidos)
    for cuerpo in ({"mensaje": "hola"}, {"mensaje": "hola", "visor": "otra cosa"}):
        cliente.post("/api/chat", json=cuerpo)
        assert visor.NOMBRE not in [h.get("name") for h in pedidos[-1]["tools"]]
        assert "ver_en_grande" not in pedidos[-1]["instructions"]


def test_voz_con_y_sin_visor(cliente, monkeypatch):
    visto = []
    monkeypatch.setattr(cerebro, "negociar_webrtc",
                        lambda oferta, usuario, extra="", **k: visto.append((extra, k)) or "sdp")
    cliente.post("/api/voz/sdp?visor=1&apagar=1", content="oferta")
    cliente.post("/api/voz/sdp?apagar=1", content="oferta")
    assert visto[0][0] == visor.INSTRUCCION and visto[0][1] == {"apagable": True, "con_visor": True}
    assert visto[1][0] == "" and visto[1][1] == {"apagable": True}
