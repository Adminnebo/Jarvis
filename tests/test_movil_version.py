"""La app de Android se actualiza desde la propia app (movil_version.py, rutas_movil.py)."""

import hashlib
import shutil

import pytest

from backend import avisos, entrega, movil_version


@pytest.fixture(autouse=True)
def limpio():
    movil_version.borrar_todo()
    yield
    movil_version.borrar_todo()


class GitHub:
    """Un Release de mentira: jarvis-movil.json + el APK (bytes cualesquiera)."""

    def __init__(self, monkeypatch, tmp_path):
        self.tmp = tmp_path
        self.indice = None
        self.apk = b""
        self.manifiesto = {}
        self.bajadas = 0
        self.falla_indice = False
        monkeypatch.setattr(movil_version, "_leer_indice", self._leer_indice)
        monkeypatch.setattr(movil_version, "_bajar", self._bajar)
        monkeypatch.setattr(movil_version, "manifiesto_de", lambda ruta: dict(self.manifiesto))

    def publicar(self, codigo, notas="", apk=None, **cambios):
        self.apk = apk if apk is not None else f"apk v{codigo} ".encode() * 1000
        self.manifiesto = {"package": "com.neboai.jarvis", "versionCode": codigo, "versionName": str(codigo)}
        self.indice = {
            "package": "com.neboai.jarvis", "versionCode": codigo, "versionName": str(codigo),
            "sha256": hashlib.sha256(self.apk).hexdigest(), "tamano": len(self.apk), "notas": notas,
            "url": f"https://github.com/Adminnebo/Jarvis/releases/download/movil-v{codigo}/jarvis.apk",
            **cambios,
        }

    def _leer_indice(self, url):
        assert url == f"{movil_version.BASE_POR_DEFECTO}/jarvis-movil.json"
        if self.falla_indice or self.indice is None:
            raise OSError("404")
        return dict(self.indice)

    def _bajar(self, url, destino, maximo):
        assert url == self.indice["url"]
        self.bajadas += 1
        destino.write_bytes(self.apk[: maximo + 1])


@pytest.fixture
def github(monkeypatch, tmp_path):
    return GitHub(monkeypatch, tmp_path)


def _sesion(monkeypatch):
    from fastapi.testclient import TestClient

    from backend import acceso
    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return cliente, acceso.por_defecto().id


def _avisos_de_app(usuario_id):
    return [e for e in entrega.listar(usuario_id) if e["tipo"] == movil_version.TIPO_ENTREGA]


# --------------------------------------------------------------------------
# Lo publicado en GitHub
# --------------------------------------------------------------------------

def test_validar_el_indice(github):
    github.publicar(14)
    ok = movil_version.validar(github.indice)
    assert ok["versionCode"] == 14 and ok["url"].startswith("https://github.com/")
    for cambio in ({"package": "ai.nebo.jarvisreloj"}, {"versionCode": 0}, {"versionCode": "14"},
                   {"versionCode": True}, {"sha256": "abc"}, {"tamano": 0}, {"tamano": 10**10},
                   {"url": "http://github.com/x.apk"}):
        with pytest.raises(ValueError):
            movil_version.validar({**github.indice, **cambio})
    assert movil_version.validar({**github.indice, "versionName": "14<script>"})["versionName"] == "14script"


def test_baja_comprueba_y_publica(github):
    assert movil_version.publicada() is None
    github.publicar(14, notas="Se actualiza sola.")
    v = movil_version.refrescar()
    assert (v["versionCode"], v["versionName"], v["notas"]) == (14, "14", "Se actualiza sola.")
    assert movil_version.ruta_apk(v).read_bytes() == github.apk
    # Lo mismo otra vez: no se vuelve a bajar.
    movil_version.refrescar()
    assert github.bajadas == 1


def test_un_apk_danado_no_se_publica(github):
    github.publicar(14)
    github.indice["sha256"] = "0" * 64
    assert movil_version.refrescar() is None
    assert not list(movil_version.carpeta().glob("*.apk"))


def test_un_apk_de_otra_version_o_paquete_no_se_publica(github):
    github.publicar(14)
    github.manifiesto["versionCode"] = 13
    assert movil_version.refrescar() is None
    github.publicar(14)
    github.manifiesto["package"] = "otra.app"
    assert movil_version.refrescar() is None


def test_nunca_baja_de_version_y_guarda_solo_la_ultima(github):
    github.publicar(14)
    movil_version.refrescar()
    github.publicar(15)
    assert movil_version.refrescar()["versionCode"] == 15
    assert sorted(p.name for p in movil_version.carpeta().iterdir()) == ["jarvis-15.apk", "jarvis-15.json"]
    github.publicar(13)
    assert movil_version.refrescar()["versionCode"] == 15
    assert github.bajadas == 2


def test_sin_red_sigue_lo_que_habia(github):
    github.publicar(14)
    movil_version.refrescar()
    github.falla_indice = True
    assert movil_version.refrescar()["versionCode"] == 14


def test_se_puede_apagar(github, monkeypatch):
    monkeypatch.setenv("JARVIS_MOVIL_PUBLICADO", "0")
    github.publicar(14)
    assert movil_version.refrescar() is None
    assert github.bajadas == 0


# --------------------------------------------------------------------------
# Las rutas
# --------------------------------------------------------------------------

def test_las_rutas_piden_sesion_y_bajan_el_apk(github, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    assert TestClient(app).get("/api/movil/version").status_code == 401
    assert TestClient(app).get("/api/movil/apk").status_code == 401

    cliente, _ = _sesion(monkeypatch)
    assert cliente.get("/api/movil/version").status_code == 404   # nada publicado todavia
    assert cliente.get("/api/movil/apk").status_code == 404

    github.publicar(14, notas="Novedad")
    movil_version.refrescar()
    v = cliente.get("/api/movil/version").json()
    assert v["versionCode"] == 14 and v["notas"] == "Novedad" and "actualizar" not in v
    assert v["descarga"] == "/descargar/jarvis.apk" and "url" not in v   # de Jarvis, no de GitHub
    r = cliente.get("/api/movil/apk")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert hashlib.sha256(r.content).hexdigest() == v["sha256"] == r.headers["x-jarvis-sha256"]
    assert r.headers["x-jarvis-version-code"] == "14"
    assert len(r.content) == v["tamano"]


def test_la_descarga_publica_sale_de_jarvis_sin_sesion(github, monkeypatch):
    """Para bajarla con Chrome (sin la cookie del WebView): libre, y nada mas que el APK."""
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    anonimo = TestClient(app)
    assert anonimo.get("/descargar/jarvis.apk").status_code == 404   # nada publicado todavia
    github.publicar(14)
    movil_version.refrescar()
    r = anonimo.get("/descargar/jarvis.apk")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert r.content == movil_version.ruta_apk(movil_version.publicada()).read_bytes()
    assert anonimo.get("/api/movil/version").status_code == 401   # lo demas sigue pidiendo sesion


def test_la_ruta_dice_si_le_toca_actualizar(github, monkeypatch):
    github.publicar(15)
    movil_version.refrescar()
    cliente, _ = _sesion(monkeypatch)
    assert cliente.get("/api/movil/version", headers={"X-Jarvis-Movil-Version": "14"}).json()["actualizar"] is True
    assert cliente.get("/api/movil/version", headers={"X-Jarvis-Movil-Version": "15"}).json()["actualizar"] is False


def test_un_aparato_vinculado_no_abre_las_rutas(github, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import cuentas, dispositivos
    from backend.main import app

    github.publicar(14)
    movil_version.refrescar()
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    org = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    _, token = dispositivos.vincular(dispositivos.generar_codigo(org.id, "reloj")["codigo"], "Galaxy Watch")
    h = {"Authorization": f"Bearer {token}", "X-Jarvis-Movil-Version": "3"}
    assert TestClient(app).get("/api/movil/apk", headers=h).status_code == 403
    assert movil_version.version_de(org.id) is None   # la cabecera de un aparato no se anota


# --------------------------------------------------------------------------
# Anotar la version de cada persona y avisar
# --------------------------------------------------------------------------

def test_la_app_dice_su_version_y_se_anota(github, monkeypatch):
    cliente, yo = _sesion(monkeypatch)
    cliente.get("/api/movil/version", headers={"X-Jarvis-Movil-Version": "14"})
    assert movil_version.version_de(yo) == 14
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "15"})
    assert movil_version.version_de(yo) == 15
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "no"})
    assert movil_version.version_de(yo) == 15


def test_una_app_vieja_recibe_un_solo_aviso_por_version(github, monkeypatch):
    github.publicar(15, notas="Más rápida.")
    movil_version.refrescar()
    cliente, yo = _sesion(monkeypatch)
    for _ in range(3):
        cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "14"})
    (aviso,) = _avisos_de_app(yo)
    assert aviso["titulo"] == "Hay una versión nueva de Jarvis"
    assert "versión 15" in aviso["texto"] and "«Actualizar la app»" in aviso["texto"] and "Más rápida." in aviso["texto"]
    assert aviso["enlace"] == "/#integraciones" and aviso["telefono"] == 1
    assert any(a["id"] == aviso["id"] for a in avisos.listar(yo))   # tambien en la campanita
    # Tras reiniciar Jarvis (memoria vacia) tampoco se repite.
    movil_version._vistas.clear()
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "13"})
    assert len(_avisos_de_app(yo)) == 1


def test_un_apk_de_antes_de_la_14_recibe_como_bajarla(github, monkeypatch):
    github.publicar(14)
    movil_version.refrescar()
    cliente, yo = _sesion(monkeypatch)
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "0"})
    (aviso,) = _avisos_de_app(yo)
    assert "«Bajar la app nueva»" in aviso["texto"]


def test_al_ponerse_al_dia_el_aviso_queda_visto(github, monkeypatch):
    github.publicar(15)
    movil_version.refrescar()
    cliente, yo = _sesion(monkeypatch)
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "14"})
    assert [e["id"] for e in entrega.para_el_telefono(yo)]
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "15"})
    assert all(e["visto"] for e in _avisos_de_app(yo))
    assert not [e for e in entrega.para_el_telefono(yo) if e["tipo"] == movil_version.TIPO_ENTREGA]


def test_al_dia_no_se_avisa(github, monkeypatch):
    github.publicar(14)
    movil_version.refrescar()
    cliente, yo = _sesion(monkeypatch)
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "14"})
    assert _avisos_de_app(yo) == []


def test_sin_version_publicada_no_se_avisa(github, monkeypatch):
    cliente, yo = _sesion(monkeypatch)
    cliente.get("/api/integraciones", headers={"X-Jarvis-Movil-Version": "3"})
    assert movil_version.version_de(yo) == 3 and _avisos_de_app(yo) == []


def test_sin_cabecera_no_se_anota_nada(github, monkeypatch):
    github.publicar(14)
    movil_version.refrescar()
    cliente, yo = _sesion(monkeypatch)
    cliente.get("/api/integraciones")
    assert movil_version.version_de(yo) is None and _avisos_de_app(yo) == []


def test_al_publicarse_una_nueva_se_avisa_a_los_que_estan_atras(github, monkeypatch):
    movil_version.anotar("ana", 14)
    movil_version.anotar("beto", 15)
    movil_version.anotar("vieja", 0)
    github.publicar(15)
    movil_version.una_vuelta()
    assert [len(_avisos_de_app(u)) for u in ("ana", "beto", "vieja")] == [1, 0, 1]
    movil_version.una_vuelta()   # la misma version otra vez: nada nuevo
    assert len(_avisos_de_app("ana")) == 1
    github.publicar(16)
    movil_version.una_vuelta()
    assert [len(_avisos_de_app(u)) for u in ("ana", "beto", "vieja")] == [2, 1, 2]


def test_el_lector_de_manifiestos_lee_un_apk_de_verdad(tmp_path):
    """manifiesto_de usa el mismo lector que el reloj: con el APK del reloj que trae el repo."""
    from backend import reloj_version

    copia = tmp_path / "x.apk"
    shutil.copy(reloj_version.APK_POR_DEFECTO, copia)
    m = movil_version.manifiesto_de(copia)
    assert m["package"] == "ai.nebo.jarvisreloj" and m["versionCode"] >= 6
