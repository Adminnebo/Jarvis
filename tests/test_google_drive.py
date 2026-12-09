"""Google Drive de quien habla, solo lectura (google_drive.py).

Lo que mas importa: Jarvis no escribe nada en el Drive; lo de texto se lee sin IA ni costo; los
PDF y las fotos se leen con IA y el gasto queda anotado en consumo como "drive-archivos" a nombre
de la organizacion (que pone el margen), una sola vez por archivo y pregunta.
"""

import io
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from backend import consumo, cuentas, dispositivos, gmail, google_drive, herramientas, integraciones, whatsapp_medios

PDF = b"%PDF-1.4 /Type /Page " + b"x" * 100


def _xlsx() -> bytes:
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as z:
        z.writestr("xl/sharedStrings.xml", '<sst xmlns="x"><si><t>Codigo</t></si><si><t>Bomba 1HP</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="x"><sheetData>'
                   '<row><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
                   '<row><c><v>101</v></c><c><v>4500</v></c></row></sheetData></worksheet>')
    return salida.getvalue()


ARCHIVOS = {
    "doc1": {"id": "doc1", "name": "Precios Hayward 2027", "mimeType": "application/vnd.google-apps.document",
             "modifiedTime": "2026-12-01T10:00:00Z", "webViewLink": "https://docs.google.com/d/doc1",
             "owners": [{"displayName": "Carlos"}]},
    "hoja1": {"id": "hoja1", "name": "Inventario", "mimeType": "application/vnd.google-apps.spreadsheet",
              "modifiedTime": "2026-12-05T10:00:00Z"},
    "pdf1": {"id": "pdf1", "name": "Cotizacion Telecable.pdf", "mimeType": "application/pdf", "size": "2000",
             "modifiedTime": "2026-11-20T10:00:00Z"},
    "zip1": {"id": "zip1", "name": "fotos.zip", "mimeType": "application/zip", "size": "100"},
    "carpeta": {"id": "carpeta", "name": "JH", "mimeType": "application/vnd.google-apps.folder"},
    "grande": {"id": "grande", "name": "Manual.pdf", "mimeType": "application/pdf", "size": str(20 * 1024 * 1024)},
}


@pytest.fixture
def drive(monkeypatch):
    """Drive API simulada; devuelve la lista de pedidos (para ver que nunca se escribe)."""
    pedidos = []

    def responder(p: httpx.Request) -> httpx.Response:
        pedidos.append(p)
        ruta = p.url.path.removeprefix("/drive/v3")
        if ruta == "/files":
            return httpx.Response(200, json={"files": [ARCHIVOS["pdf1"], ARCHIVOS["doc1"], ARCHIVOS["hoja1"]]})
        partes = ruta.split("/")   # ['', 'files', id, (export)]
        a = ARCHIVOS.get(partes[2])
        if a is None:
            return httpx.Response(404, json={"error": {"code": 404}})
        if len(partes) == 4 and partes[3] == "export":
            if p.url.params["mimeType"] == "text/plain":
                return httpx.Response(200, content="Lista de precios\r\n\r\n\r\n\r\nBomba 1HP: 4,500".encode())
            return httpx.Response(200, content=_xlsx())
        if p.url.params.get("alt") == "media":
            return httpx.Response(200, content=PDF)
        return httpx.Response(200, json=a)

    monkeypatch.setattr(google_drive, "_cliente", httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "acceso")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER, gmail.DRIVE})
    integraciones.guardar_gmail("u1", "carlos@gmail.com", "r1", "1")
    google_drive._cache.clear()
    return pedidos


@pytest.fixture
def acme(monkeypatch):
    """u1 es de una organizacion que paga con 30% de margen."""
    organizacion = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    monkeypatch.setenv(f"JARVIS_MARGEN_{organizacion.organizacion_id}", "30")
    monkeypatch.setenv(f"JARVIS_CREDITOS_CLIENTE_{organizacion.organizacion_id}", "16")   # a quien se le cobra
    usuario = cuentas.entrar("lucas@acme.com", "una-clave-larga")
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: usuario if u == "u1" else None)
    return usuario


@pytest.fixture
def openai(monkeypatch):
    llamadas = []

    def crear(**kw):
        llamadas.append(kw)
        return SimpleNamespace(output_text="Cotización a Telecable por RD$ 85,000",
                               usage=SimpleNamespace(model_dump=lambda: {"input_tokens": 1500, "output_tokens": 60}))

    monkeypatch.setattr(whatsapp_medios.cerebro, "cliente", lambda: SimpleNamespace(responses=SimpleNamespace(create=crear)))
    return llamadas


def _gastos():
    return [r for r in consumo.todos() if r.get("dispositivo") == google_drive.ORIGEN]


def test_solo_se_pide_lectura():
    from urllib.parse import parse_qs, urlparse
    pedidos = parse_qs(urlparse(gmail.url_de_autorizacion("u1")).query)["scope"][0].split()
    assert gmail.DRIVE in pedidos and gmail.DRIVE.endswith("drive.readonly")
    assert not any(p.endswith("/drive") or p.endswith("drive.file") for p in pedidos)


def test_buscar_primero_los_que_lo_tienen_en_el_nombre(drive):
    texto = herramientas.buscar_en_drive("hayward", usuario="u1")
    assert texto.splitlines()[0].startswith("- Precios Hayward 2027 (Documento de Google, modificado 01/12/2026, de Carlos) [id doc1]")
    q = drive[0].url.params["q"]
    assert "name contains 'hayward'" in q and "fullText contains 'hayward'" in q and "trashed = false" in q


def test_buscar_escapa_las_comillas_y_sin_texto_trae_recientes(drive):
    google_drive.buscar("u1", "d'Agostino")
    assert "name contains 'd\\'Agostino'" in drive[-1].url.params["q"]
    google_drive.buscar("u1", "")
    assert drive[-1].url.params["orderBy"] == "modifiedTime desc"


def test_doc_y_hoja_se_leen_sin_ia(drive, openai):
    texto = herramientas.leer_de_drive("doc1", "", usuario="u1")
    assert texto == "«Precios Hayward 2027» (Documento de Google, modificado 01/12/2026)\nLista de precios\n\nBomba 1HP: 4,500"
    hoja = herramientas.leer_de_drive("hoja1", "", usuario="u1")
    assert "Codigo | Bomba 1HP" in hoja and "101 | 4500" in hoja
    assert openai == [] and _gastos() == []


def test_pdf_se_lee_con_ia_y_se_anota_con_margen_una_sola_vez(drive, acme, openai):
    texto = herramientas.leer_de_drive("pdf1", "¿cuánto es el total?", usuario="u1")
    assert "lo leyo la IA para tu pregunta" in texto and "RD$ 85,000" in texto
    pedido = openai[0]["input"][0]["content"]
    assert pedido[0]["type"] == "input_file" and pedido[0]["filename"] == "Cotizacion Telecable.pdf"
    assert pedido[1]["text"] == "Pregunta de la persona: ¿cuánto es el total?"
    (gasto,) = _gastos()
    assert (gasto["usuario_id"], gasto["organizacion_id"]) == (acme.id, acme.organizacion_id) and gasto["costo"] > 0
    (origen,) = [o for o in consumo.agrupar_por_origen(consumo.todos()) if o["origen"] == google_drive.ORIGEN]
    assert origen["cobrado"] == pytest.approx(gasto["costo"] * 1.3, abs=1e-6)
    # La misma pregunta otra vez no se paga de nuevo
    herramientas.leer_de_drive("pdf1", "¿Cuánto es el total?", usuario="u1")
    assert len(openai) == 1 and len(_gastos()) == 1


def test_lo_que_no_se_lee_no_gasta(drive, acme, openai):
    assert "no sé leer" in herramientas.leer_de_drive("zip1", "", usuario="u1")
    assert "carpeta" in herramientas.leer_de_drive("carpeta", "", usuario="u1")
    assert "leo hasta 10 MB" in herramientas.leer_de_drive("grande", "", usuario="u1")
    assert "no existe" in herramientas.leer_de_drive("nadaaqui", "", usuario="u1")
    assert "no es un id" in herramientas.leer_de_drive("../x", "", usuario="u1")
    assert openai == [] and _gastos() == []


def test_sin_usuario_para_cobrar_no_se_lee_con_ia(drive, openai, monkeypatch):
    monkeypatch.setattr(dispositivos, "usuario_para", lambda u: None)
    assert "no la hago" in herramientas.leer_de_drive("pdf1", "", usuario="u1")
    assert openai == []


def test_nunca_escribe_en_el_drive(drive, acme, openai):
    google_drive.buscar("u1", "x")
    for id_ in ("doc1", "hoja1", "pdf1", "zip1"):
        herramientas.leer_de_drive(id_, "", usuario="u1")
    assert drive and all(p.method == "GET" for p in drive)


def test_sin_permiso_y_api_apagada(drive, monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    assert "Agregar permisos" in herramientas._drive(herramientas._buscar_en_drive, "u1", "x")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.DRIVE})

    def apagada(p):
        return httpx.Response(403, json={"error": {"code": 403, "details": [{"reason": "SERVICE_DISABLED"}]}})
    monkeypatch.setattr(google_drive, "_cliente", httpx.Client(transport=httpx.MockTransport(apagada)))
    with pytest.raises(google_drive.ErrorDrive) as error:
        google_drive.buscar("u1", "x")
    assert error.value.apagado


def test_las_herramientas_estan_registradas():
    assert {"buscar_en_drive", "leer_de_drive"} <= set(herramientas.REGISTRO)
