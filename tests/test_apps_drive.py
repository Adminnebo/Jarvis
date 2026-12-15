"""La pestaña Drive (/apps/drive): navegar, buscar, datos, ruta, miniatura y vista previa,
siempre SOLO LECTURA sobre el Drive de quien pide (google_drive.py + rutas_apps_drive.py)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import gmail, google_drive, integraciones
from backend.main import app

G = "application/vnd.google-apps."
ARCHIVOS = {
    "root": {"id": "raiz-real", "name": "Mi unidad", "mimeType": G + "folder"},
    "c1": {"id": "c1", "name": "Clientes", "mimeType": G + "folder", "parents": ["raiz-real"]},
    "c2": {"id": "c2", "name": "JH", "mimeType": G + "folder", "parents": ["c1"]},
    "doc1": {"id": "doc1", "name": "Precios 2027", "mimeType": G + "document", "parents": ["c2"],
             "modifiedTime": "2026-12-01T10:00:00Z", "webViewLink": "https://docs.google.com/d/doc1",
             "owners": [{"displayName": "Carlos"}], "thumbnailLink": "https://lh3.googleusercontent.com/t/doc1"},
    "pdf1": {"id": "pdf1", "name": "Cotizacion", "mimeType": "application/pdf", "size": "2000", "parents": ["c2"],
             "thumbnailLink": "https://evil.example.com/t.png"},
    "foto1": {"id": "foto1", "name": "logo.svg", "mimeType": "image/svg+xml", "size": "300"},
    "zip1": {"id": "zip1", "name": "fotos.zip", "mimeType": "application/zip", "size": "100"},
    "grande": {"id": "grande", "name": "Video.png", "mimeType": "image/png", "size": str(40 * 1024 * 1024)},
    "atajo": {"id": "atajo", "name": "Atajo a JH", "mimeType": G + "shortcut",
              "shortcutDetails": {"targetId": "c2", "targetMimeType": G + "folder"}},
}
PDF = b"%PDF-1.4 hola"


@pytest.fixture
def drive(monkeypatch):
    """Drive simulado; guarda cada pedido para ver que nunca se escribe."""
    pedidos = []

    def responder(p: httpx.Request) -> httpx.Response:
        pedidos.append(p)
        if p.url.host == "lh3.googleusercontent.com":
            return httpx.Response(200, content=b"\x89PNG mini", headers={"content-type": "image/png"})
        ruta = p.url.path.removeprefix("/drive/v3")
        if ruta == "/files":
            q = p.url.params.get("q", "")
            if "'c2' in parents" in q:
                lista = [ARCHIVOS["doc1"], ARCHIVOS["pdf1"]]
            elif "contains" in q:
                lista = [ARCHIVOS["pdf1"], ARCHIVOS["c2"], ARCHIVOS["doc1"]]
            else:
                lista = [ARCHIVOS["c1"], ARCHIVOS["atajo"], ARCHIVOS["zip1"]]
            return httpx.Response(200, json={"files": lista, "nextPageToken": "pag2"})
        partes = ruta.split("/")   # ['', 'files', id, (export)]
        a = ARCHIVOS.get(partes[2])
        if a is None:
            return httpx.Response(404, json={"error": {"code": 404}})
        if len(partes) == 4 and partes[3] == "export":
            return httpx.Response(200, content=PDF)
        if p.url.params.get("alt") == "media":
            return httpx.Response(200, content=b"\x89PNG grande" if a["mimeType"].startswith("image/") else PDF)
        return httpx.Response(200, json=a)

    monkeypatch.setattr(google_drive, "_cliente", httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "acceso")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER, gmail.DRIVE})
    integraciones.guardar_gmail("u1", "carlos@gmail.com", "r1", "1")
    return pedidos


@pytest.fixture
def cliente(drive, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    integraciones.guardar_gmail("admin", "ed@gmail.com", "r2", "1")
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return c


def test_mi_unidad_es_la_raiz_con_carpetas_primero(drive):
    datos = google_drive.listar("u1")
    q = drive[-1].url.params
    assert q["q"] == "'root' in parents and trashed = false" and q["orderBy"] == "folder,name_natural"
    assert datos["siguiente"] == "pag2"
    carpeta, atajo, zip_ = datos["archivos"]
    assert carpeta["carpeta"] and not zip_["carpeta"] and not zip_["vista"]
    assert atajo["id"] == "c2" and atajo["carpeta"]   # el acceso directo lleva a lo que apunta


def test_compartidos_y_recientes(drive):
    google_drive.listar("u1", "compartidos")
    assert drive[-1].url.params["q"] == "sharedWithMe and trashed = false"
    google_drive.listar("u1", "recientes", pagina="tok")
    assert drive[-1].url.params["orderBy"] == "recency desc" and drive[-1].url.params["pageToken"] == "tok"


def test_buscar_pone_las_carpetas_primero(drive):
    archivos = google_drive.listar("u1", texto="jh")["archivos"]
    assert archivos[0]["id"] == "c2"
    assert "name contains 'jh'" in drive[-1].url.params["q"]


def test_id_raro_no_llega_a_google(drive):
    with pytest.raises(google_drive.ErrorDrive):
        google_drive.listar("u1", carpeta="x' or trashed = true or 'a")
    assert not drive


def test_ruta_hasta_mi_unidad(drive):
    assert google_drive.ruta("u1", "c2") == [{"id": "root", "nombre": "Mi unidad"}, {"id": "c1", "nombre": "Clientes"},
                                             {"id": "c2", "nombre": "JH"}]


def test_vista_previa_de_un_doc_es_su_pdf(drive):
    contenido, mime, nombre = google_drive.vista_previa("u1", "doc1")
    assert (contenido, mime, nombre) == (PDF, "application/pdf", "Precios 2027")
    assert drive[-1].url.path.endswith("/doc1/export") and drive[-1].url.params["mimeType"] == "application/pdf"


@pytest.mark.parametrize("archivo", ["zip1", "foto1", "grande"])
def test_sin_vista_previa_lo_que_no_es_imagen_o_pdf_seguro(drive, archivo):
    """Un zip no se ve; un SVG puede traer scripts; uno muy grande, se abre en Drive."""
    with pytest.raises(google_drive.ErrorDrive):
        google_drive.vista_previa("u1", archivo)
    assert not any(p.url.params.get("alt") == "media" for p in drive)


def test_miniatura_solo_de_google(drive):
    assert google_drive.miniatura("u1", "doc1") == (b"\x89PNG mini", "image/png")
    with pytest.raises(google_drive.ErrorDrive):
        google_drive.miniatura("u1", "pdf1")   # el enlace apunta fuera de Google
    assert not any(p.url.host == "evil.example.com" for p in drive)


def test_nunca_escribe(drive):
    google_drive.listar("u1")
    google_drive.listar("u1", carpeta="c2")
    google_drive.ruta("u1", "c2")
    google_drive.vista_previa("u1", "pdf1")
    google_drive.miniatura("u1", "doc1")
    assert drive and {p.method for p in drive} == {"GET"}


# ---------------------------------------------------------------- rutas

def test_la_pagina_y_la_lista_con_ruta(cliente):
    assert "apps/drive.js" in cliente.get("/apps/drive").text
    datos = cliente.get("/api/apps/drive/archivos?carpeta=c2").json()
    assert [a["id"] for a in datos["archivos"]] == ["doc1", "pdf1"]
    assert [c["nombre"] for c in datos["ruta"]] == ["Mi unidad", "Clientes", "JH"]


def test_vista_previa_inline_y_sin_adivinar_el_tipo(cliente):
    r = cliente.get("/api/apps/drive/archivos/pdf1/vista")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline; filename*=UTF-8''Cotizacion.pdf")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"].startswith("private")


def test_vista_previa_de_un_zip_dice_que_no(cliente):
    r = cliente.get("/api/apps/drive/archivos/zip1/vista")
    assert r.status_code == 502 and "abrelo en Drive" in r.json()["error"]


def test_sin_google_pide_conectar(cliente):
    integraciones.desconectar("admin")
    r = cliente.get("/api/apps/drive/archivos")
    assert r.status_code == 409 and r.json()["conectar"] and not r.json().get("reconectar")


def test_sin_permiso_de_drive_pide_agregarlo(cliente, monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER})
    r = cliente.get("/api/apps/drive/archivos")
    assert r.status_code == 409 and r.json()["reconectar"]


def test_archivo_que_no_existe(cliente):
    assert cliente.get("/api/apps/drive/archivos/nada").status_code == 404


def test_sin_sesion_no_hay_drive(drive, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    assert c.get("/api/apps/drive/archivos", follow_redirects=False).status_code in (302, 303, 307, 401)
