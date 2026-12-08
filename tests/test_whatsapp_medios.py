"""Leer los archivos de los chats de WhatsApp: audios, fotos y documentos (whatsapp_medios.py).

Lo que mas importa: cada lectura con IA queda anotada en consumo a nombre de la organizacion
(para cobrarla con su margen), se paga una sola vez, y lo que no se debe leer no gasta nada.
"""

import base64
import io
import zipfile
from types import SimpleNamespace

import pytest

from backend import basedatos, consumo, creditos, cuentas, dispositivos, evolution_wa, whatsapp_chats, whatsapp_medios
from tests.test_whatsapp_evolution import conectado, evo, pendientes, upsert  # noqa: F401 - fixtures


class _Respuesta:
    status_code = 201
    text = ""

    def json(self):
        return {"success": True}


@pytest.fixture
def acme(monkeypatch, conectado):  # noqa: F811 - despues de evo, que pone su propio usuario_para
    """u1 (con su WhatsApp conectado) es de una organizacion que paga con 30% de margen."""
    organizacion = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    monkeypatch.setenv(f"JARVIS_MARGEN_{organizacion.organizacion_id}", "30")
    monkeypatch.setenv(f"JARVIS_CREDITOS_CLIENTE_{organizacion.organizacion_id}", "16")
    monkeypatch.setenv("JARVIS_CREDITOS_URL", "https://agentia.ejemplo/api/credits/adjust")
    monkeypatch.setenv("JARVIS_CREDITOS_CALLER_ID", "14")
    monkeypatch.setenv("JARVIS_CREDITOS_API_KEY", "una-llave")
    monkeypatch.setattr(creditos.httpx, "post", lambda url, json, timeout: _Respuesta())
    usuario = cuentas.entrar("lucas@acme.com", "una-clave-larga")
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: usuario if u == "u1" else None)
    return usuario


class _OpenAI:
    """Cuenta las llamadas y devuelve lo que diria OpenAI, con su uso."""

    def __init__(self, uso_audio=True):
        self.llamadas = []
        modelo = self

        class _Transcripciones:
            def create(self, **kw):
                modelo.llamadas.append(("audio", kw))
                uso = SimpleNamespace(model_dump=lambda: {
                    "type": "tokens", "input_tokens": 600, "output_tokens": 40,
                    "input_token_details": {"audio_tokens": 600, "text_tokens": 0}}) if uso_audio else None
                return SimpleNamespace(text="Se paro la bomba, llamame urgente", usage=uso)

        class _Respuestas:
            def create(self, **kw):
                modelo.llamadas.append(("respuesta", kw))
                return SimpleNamespace(output_text="Factura de JH por RD$12,500 del 3 de diciembre",
                                       usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 1500, "output_tokens": 60}))

        self.audio = SimpleNamespace(transcriptions=_Transcripciones())
        self.responses = _Respuestas()


@pytest.fixture
def openai(monkeypatch):
    falso = _OpenAI()
    monkeypatch.setattr(whatsapp_medios.cerebro, "cliente", lambda: falso)
    return falso


@pytest.fixture
def archivo(monkeypatch):
    """Lo que Evolution devuelve al bajar un archivo; se cambia por prueba."""
    bajado = {"mime": "audio/ogg; codecs=opus", "nombre": None, "base64": base64.b64encode(b"x" * 4000).decode()}
    monkeypatch.setattr(evolution_wa, "archivo", lambda instancia, id_: dict(bajado))
    return bajado


def _gastos():
    return [r for r in consumo.todos() if r.get("dispositivo") == whatsapp_medios.ORIGEN]


NOTA = {"tipo": "nota", "mime": "audio/ogg; codecs=opus", "nombre": None, "segundos": 12, "tamano": 4000}


# --- que se lee ---

def test_lo_que_no_se_lee_lo_dice_sin_bajar_nada():
    assert whatsapp_medios.motivo_para_no_leer({"tipo": "video"})
    assert whatsapp_medios.motivo_para_no_leer({"tipo": "nota", "segundos": 601})
    assert whatsapp_medios.motivo_para_no_leer({"tipo": "imagen", "tamano": 6 * 1024 * 1024})
    assert whatsapp_medios.motivo_para_no_leer({"tipo": "documento", "mime": "application/zip", "nombre": "a.zip"})
    assert whatsapp_medios.motivo_para_no_leer({"tipo": "documento", "mime": "application/pdf", "tamano": 11 * 1024 * 1024})
    assert whatsapp_medios.motivo_para_no_leer(NOTA) is None
    assert whatsapp_medios.motivo_para_no_leer({"tipo": "documento", "mime": "application/octet-stream",
                                                 "nombre": "Pedido.XLSX"}) is None


# --- el gasto: siempre anotado, a nombre de la organizacion, con su margen ---

def test_transcribir_anota_el_gasto_a_la_organizacion_con_su_margen(acme, openai, archivo):
    creditos.ciclo()   # la primera vuelta solo marca desde donde se cobra
    assert whatsapp_medios.leer("u1", "m1", NOTA) == "Se paro la bomba, llamame urgente"

    (gasto,) = _gastos()
    assert (gasto["modo"], gasto["modelo"], gasto["usuario_id"], gasto["organizacion_id"]) == (
        "transcripcion", "gpt-4o-mini-transcribe", acme.id, acme.organizacion_id)
    assert gasto["costo"] > 0 and gasto["segundos"] == 12
    # El tablero lo cobra con el 30% encima, en su propia fila.
    (origen,) = [o for o in consumo.agrupar_por_origen(consumo.todos()) if o["origen"] == whatsapp_medios.ORIGEN]
    assert origen["cobrado"] == pytest.approx(gasto["costo"] * 1.3, abs=1e-6)
    # Y pasa a lo que se descuenta en agentia, tambien con el margen (menos de un centavo
    # espera a juntar mas, en creditos_pendientes).
    creditos.ciclo()
    with basedatos.conexion() as con:
        pendiente = con.execute("SELECT organizacion_id, pendiente FROM creditos_pendientes").fetchone()
    assert pendiente["organizacion_id"] == acme.organizacion_id
    assert pendiente["pendiente"] == pytest.approx(gasto["costo"] * 1.3)
    # Lo que costo queda tambien junto a lo leido.
    with basedatos.conexion() as con:
        assert con.execute("SELECT costo FROM whatsapp_medios").fetchone()["costo"] == pytest.approx(gasto["costo"])


def test_se_paga_una_sola_vez(acme, openai, archivo):
    whatsapp_medios.leer("u1", "m1", NOTA)
    assert whatsapp_medios.leer("u1", "m1", NOTA) == "Se paro la bomba, llamame urgente"
    assert len(openai.llamadas) == 1 and len(_gastos()) == 1


def test_sin_uso_de_openai_se_cobra_por_duracion(acme, monkeypatch, archivo):
    falso = _OpenAI(uso_audio=False)
    monkeypatch.setattr(whatsapp_medios.cerebro, "cliente", lambda: falso)
    whatsapp_medios.leer("u1", "m1", NOTA)
    (gasto,) = _gastos()
    assert gasto["costo"] == pytest.approx(12 / 60 * 0.003)


def test_un_modelo_sin_precio_no_se_usa(acme, openai, archivo, monkeypatch):
    monkeypatch.setenv("JARVIS_MODELO_AUDIO_WHATSAPP", "modelo-sin-precio")
    assert whatsapp_medios.leer("u1", "m1", NOTA) is None
    assert openai.llamadas == [] and _gastos() == []
    assert "no tiene precio" in whatsapp_medios.leidos("u1", ["m1"])["m1"]["motivo"]


def test_sin_dueno_no_se_gasta(openai, archivo, monkeypatch):
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: None)
    assert whatsapp_medios.leer("u1", "m1", NOTA) is None
    assert openai.llamadas == []


def test_foto_y_pdf_se_leen_con_el_modelo_y_se_anotan(acme, openai, archivo):
    archivo.update(mime="image/jpeg", base64=base64.b64encode(b"\xff\xd8\xff" + b"0" * 100).decode())
    assert "RD$12,500" in whatsapp_medios.leer("u1", "f1", {"tipo": "imagen", "mime": "image/jpeg"})
    archivo.update(mime="application/pdf", nombre="factura.pdf",
                   base64=base64.b64encode(b"%PDF-1.4 /Type /Page /Type /Pages").decode())
    assert whatsapp_medios.leer("u1", "d1", {"tipo": "documento", "mime": "application/pdf", "nombre": "factura.pdf"})
    foto, pdf = [kw for _, kw in openai.llamadas]
    assert foto["input"][0]["content"][0]["type"] == "input_image"
    assert pdf["input"][0]["content"][0]["type"] == "input_file"
    assert [g["modo"] for g in _gastos()] == ["texto", "texto"]
    assert all(g["organizacion_id"] == acme.organizacion_id and g["costo"] > 0 for g in _gastos())


def test_un_pdf_muy_largo_no_se_manda(acme, openai, archivo):
    archivo.update(mime="application/pdf", base64=base64.b64encode(b"%PDF " + b"/Type /Page " * 21).decode())
    assert whatsapp_medios.leer("u1", "d1", {"tipo": "documento", "mime": "application/pdf"}) is None
    assert openai.llamadas == [] and _gastos() == []
    assert "21 paginas" in whatsapp_medios.leidos("u1", ["d1"])["d1"]["motivo"]


def _zip(archivos: dict) -> bytes:
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as z:
        for nombre, contenido in archivos.items():
            z.writestr(nombre, contenido)
    return salida.getvalue()


def test_word_y_excel_se_leen_sin_ia(acme, openai, archivo):
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    docx = _zip({"word/document.xml": f'<w:document {w}><w:body><w:p><w:r><w:t>Pedido de </w:t></w:r>'
                                      f'<w:r><w:t>50 bombas</w:t></w:r></w:p><w:p><w:r><w:t>Para el lunes</w:t></w:r></w:p>'
                                      '</w:body></w:document>'})
    archivo.update(mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                   nombre="pedido.docx", base64=base64.b64encode(docx).decode())
    assert whatsapp_medios.leer("u1", "w1", {"tipo": "documento", "nombre": "pedido.docx"}) == "Pedido de 50 bombas Para el lunes"

    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    xlsx = _zip({"xl/sharedStrings.xml": f'<sst {s}><si><t>Codigo</t></si><si><t>Bomba 1HP</t></si></sst>',
                 "xl/worksheets/sheet1.xml": f'<worksheet {s}><sheetData><row><c t="s"><v>0</v></c><c t="s"><v>1</v></c>'
                                             '<c><v>12</v></c></row></sheetData></worksheet>'})
    archivo.update(mime="application/octet-stream", nombre="lista.xlsx", base64=base64.b64encode(xlsx).decode())
    assert whatsapp_medios.leer("u1", "x1", {"tipo": "documento", "nombre": "lista.xlsx"}) == "Codigo | Bomba 1HP | 12"
    assert openai.llamadas == [] and _gastos() == []


# --- avisos: lo leido llega al clasificador ---

def test_la_nota_de_voz_llega_leida_al_clasificador(acme, openai, archivo, conectado, monkeypatch):  # noqa: F811
    monkeypatch.setattr(whatsapp_medios, "en_segundo_plano",
                        lambda u, m, d: (whatsapp_medios.anotar(u, m, d), whatsapp_medios.leer(u, m)))
    evento = upsert(conectado["clave"])
    evento["data"]["message"] = {"audioMessage": {"ptt": True, "seconds": 12, "mimetype": "audio/ogg; codecs=opus"}}
    assert whatsapp_chats.recibir_evolution(evento, conectado["clave"]) == "pendiente"
    assert pendientes()[0]["texto"] == "[nota de voz]"

    visto = {}
    monkeypatch.setattr(whatsapp_chats.avisos, "clasificar",
                        lambda reglas, item, usuario, etiqueta: visto.update(item) or {"importante": False, "resumen": ""})
    whatsapp_chats.clasificar_chat("u1", "18097778888@s.whatsapp.net")
    assert visto["texto"] == "Pedro: [nota de voz] (dice: «Se paro la bomba, llamame urgente»)"


def test_sin_avisos_no_se_lee_solo(openai, archivo, conectado, monkeypatch):  # noqa: F811
    from backend import integraciones

    integraciones.guardar_reglas("u1", "", "8095551234", False)
    evento = upsert(conectado["clave"])
    evento["data"]["message"] = {"audioMessage": {"ptt": True, "seconds": 12}}
    whatsapp_chats.recibir_evolution(evento, conectado["clave"])
    assert whatsapp_medios.leidos("u1", ["m1"]) == {} and openai.llamadas == []


# --- a pedido: el asistente ---

def test_el_asistente_lee_los_ultimos_archivos_del_chat(acme, openai, archivo, monkeypatch):
    mensajes = [{"id": f"n{i}", "tipo": "nota", "entrante": True, "nombre": "Pedro", "momento": 1700000000 + i,
                 "texto": "", "descripcion": "[nota de voz]", "archivo": {"segundos": 5}} for i in range(7)]
    monkeypatch.setattr(evolution_wa, "mensajes", lambda *a, **k: [dict(m) for m in mensajes])
    texto = whatsapp_chats._leer_evolution("u1", "jarvis-u1", "1@s.whatsapp.net")
    assert texto.count("(dice: «Se paro la bomba") == whatsapp_medios.A_PEDIDO
    assert len(_gastos()) == whatsapp_medios.A_PEDIDO
