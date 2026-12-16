"""Actualizar el reloj sin un APK nuevo del telefono (reloj_version.py, rutas_reloj.py)."""

import hashlib
import json
import zipfile

import pytest

from backend import avisos, basedatos, cuentas, dispositivos, entrega, reloj_version

# El AndroidManifest compilado de la app del reloj que trae el repo: un APK de prueba
# chiquito (un zip con solo ese archivo) alcanza para leer su version.
with zipfile.ZipFile(reloj_version.APK_POR_DEFECTO) as _apk:
    MANIFIESTO = _apk.read("AndroidManifest.xml")
REAL = reloj_version.leer_manifiesto(MANIFIESTO)


@pytest.fixture
def apk(tmp_path, monkeypatch):
    """Un APK de prueba publicado en JARVIS_RELOJ_APK."""
    ruta = tmp_path / "jarvis-reloj.apk"
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("AndroidManifest.xml", MANIFIESTO)
        z.writestr("classes.dex", b"dex de mentira")
    monkeypatch.setenv("JARVIS_RELOJ_APK", str(ruta))
    return ruta


@pytest.fixture
def publicada_7(monkeypatch, apk):
    """Como si Jarvis publicara la 2.4 (versionCode 7)."""
    real = reloj_version.publicada

    def falsa():
        v = real()
        return {**v, "versionCode": 7, "versionName": "2.4"} if v else v

    monkeypatch.setattr(reloj_version, "publicada", falsa)


def _cliente_con_reloj(monkeypatch, tipo="reloj"):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    org = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    _, token = dispositivos.vincular(dispositivos.generar_codigo(org.id, tipo)["codigo"], "Galaxy Watch")
    return TestClient(app), {"Authorization": f"Bearer {token}"}, org


def _con_version(h, code, nombre):
    return {**h, "X-Jarvis-Reloj-Version": str(code), "X-Jarvis-Reloj-Version-Nombre": nombre}


def _avisos_de_reloj(usuario_id):
    return [e for e in entrega.listar(usuario_id) if e["tipo"] == reloj_version.TIPO_ENTREGA]


# --------------------------------------------------------------------------
# La version publicada
# --------------------------------------------------------------------------

def test_lee_la_version_del_apk_del_reloj_que_trae_el_repo():
    assert REAL["package"] == "ai.nebo.jarvisreloj"
    assert REAL["versionCode"] >= 6 and REAL["versionName"]


def test_publicada_trae_version_sha256_y_tamano(apk):
    v = reloj_version.publicada()
    assert (v["versionCode"], v["versionName"]) == (REAL["versionCode"], REAL["versionName"])
    assert v["sha256"] == hashlib.sha256(apk.read_bytes()).hexdigest()
    assert v["tamano"] == apk.stat().st_size
    assert v["notas"] == ""


def test_las_notas_solo_si_son_de_esa_version(apk):
    notas = apk.with_name("jarvis-reloj.json")
    notas.write_text(json.dumps({"versionCode": REAL["versionCode"] - 1, "notas": "viejas"}))
    assert reloj_version.publicada()["notas"] == ""
    notas.write_text(json.dumps({"versionCode": REAL["versionCode"], "notas": "Se actualiza sola."}))
    import os
    os.utime(notas, ns=(notas.stat().st_atime_ns, notas.stat().st_mtime_ns + 1_000_000))   # por si el reloj no avanzo
    assert reloj_version.publicada()["notas"] == "Se actualiza sola."


def test_sin_apk_o_con_otro_apk_no_publica_nada(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_RELOJ_APK", str(tmp_path / "no-esta.apk"))
    assert reloj_version.publicada() is None
    roto = tmp_path / "roto.apk"
    roto.write_bytes(b"no soy un zip")
    monkeypatch.setenv("JARVIS_RELOJ_APK", str(roto))
    assert reloj_version.publicada() is None


def test_un_manifiesto_que_no_es_axml_falla():
    with pytest.raises(ValueError):
        reloj_version.leer_manifiesto(b"<manifest/>   ")


def test_las_cabeceras_de_version():
    assert reloj_version.leer_cabeceras({"x-jarvis-reloj-version": "6", "x-jarvis-reloj-version-nombre": "2.3"}) == (6, "2.3")
    assert reloj_version.leer_cabeceras({"x-jarvis-reloj-version": "6"}) == (6, "6")
    assert reloj_version.leer_cabeceras({"x-jarvis-reloj-version": "seis"}) is None
    assert reloj_version.leer_cabeceras({"x-jarvis-reloj-version": "-1"}) is None
    assert reloj_version.leer_cabeceras({}) is None
    # el nombre se limpia: va en un texto que ve la persona
    assert reloj_version.leer_cabeceras({"x-jarvis-reloj-version": "6",
                                         "x-jarvis-reloj-version-nombre": "<b>2.3</b>"}) == (6, "b2.3b")


# --------------------------------------------------------------------------
# Que version tiene cada reloj y el aviso (una vez por version)
# --------------------------------------------------------------------------

def test_el_reloj_dice_su_version_y_se_anota(monkeypatch, apk):
    cliente, h, org = _cliente_con_reloj(monkeypatch)
    assert cliente.get("/api/dispositivos/yo", headers=_con_version(h, REAL["versionCode"], REAL["versionName"])).status_code == 200
    (d,) = dispositivos.dispositivos_de(org.id)
    assert (d["version_code"], d["version_nombre"]) == (REAL["versionCode"], REAL["versionName"])
    assert _avisos_de_reloj(org.id) == []   # tiene la ultima: nada que avisar


def test_un_reloj_viejo_recibe_un_solo_aviso_por_version(monkeypatch, publicada_7):
    cliente, h, org = _cliente_con_reloj(monkeypatch)
    cliente.get("/api/dispositivos/yo", headers=_con_version(h, 5, "2.2"))
    (aviso,) = _avisos_de_reloj(org.id)
    assert aviso["titulo"] == "Hay una actualización para tu reloj"
    assert "tiene la 2.2" in aviso["texto"] and "la 2.4" in aviso["texto"] and "Galaxy Watch" in aviso["texto"]
    assert aviso["enlace"] == "/#integraciones" and aviso["ref"] == "reloj-7"
    # en la campanita, con el enlace a Integraciones
    (campanita,) = [a for a in avisos.listar(org.id) if a["tipo"] == reloj_version.TIPO_ENTREGA]
    assert campanita["hilo"] == "/#integraciones"

    # mas pedidos, otra version vieja, o arrancar Jarvis otra vez: no se repite
    cliente.get("/api/dispositivos/yo", headers=_con_version(h, 5, "2.2"))
    cliente.get("/api/voz/config", headers=_con_version(h, 6, "2.3"))
    assert reloj_version.avisar_a_todos() == 0
    assert len(_avisos_de_reloj(org.id)) == 1


def test_si_ya_tiene_la_ultima_no_se_avisa(monkeypatch, publicada_7):
    cliente, h, org = _cliente_con_reloj(monkeypatch)
    cliente.get("/api/dispositivos/yo", headers=_con_version(h, 7, "2.4"))
    assert _avisos_de_reloj(org.id) == []


def test_al_arrancar_se_avisa_a_los_relojes_viejos_y_a_los_que_no_dicen_version(monkeypatch, publicada_7):
    org = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    dispositivos.vincular(dispositivos.generar_codigo(org.id)["codigo"], "Reloj de antes")   # v2.2: no dice version
    dispositivos.vincular(dispositivos.generar_codigo("ana")["codigo"], "Pixel Watch")
    dispositivos.vincular(dispositivos.generar_codigo("ana", "lentes")["codigo"])           # los lentes no
    dispositivos.vincular(dispositivos.generar_codigo("beto")["codigo"], "Al dia")
    with basedatos.conexion() as con:
        con.execute("UPDATE dispositivos SET version_code = 6, version_nombre = '2.3' WHERE usuario_id = 'ana'")
        con.execute("UPDATE dispositivos SET version_code = 7, version_nombre = '2.4' WHERE usuario_id = 'beto'")

    assert reloj_version.avisar_a_todos() == 2
    (a,) = _avisos_de_reloj(org.id)
    assert "una versión anterior" in a["texto"]
    (b,) = _avisos_de_reloj("ana")
    assert "tiene la 2.3" in b["texto"]
    assert _avisos_de_reloj("beto") == []
    assert reloj_version.avisar_a_todos() == 0   # una vez por version


def test_una_version_nueva_vuelve_a_avisar(monkeypatch, apk):
    dispositivos.vincular(dispositivos.generar_codigo("ana")["codigo"], "Pixel Watch")
    for code in (7, 8):
        monkeypatch.setattr(reloj_version, "publicada",
                            lambda c=code: {"versionCode": c, "versionName": f"2.{c - 3}", "sha256": "x",
                                            "tamano": 1, "notas": ""})
        assert reloj_version.avisar_a_todos() == 1
    assert sorted(e["ref"] for e in _avisos_de_reloj("ana")) == ["reloj-7", "reloj-8"]


def test_sin_version_publicada_no_se_avisa(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_RELOJ_APK", str(tmp_path / "no-esta.apk"))
    dispositivos.vincular(dispositivos.generar_codigo("ana")["codigo"])
    assert reloj_version.avisar_a_todos() == 0


def test_los_lentes_no_anotan_version_del_reloj(monkeypatch, publicada_7):
    cliente, h, org = _cliente_con_reloj(monkeypatch, "lentes")
    cliente.get("/api/dispositivos/yo", headers=_con_version(h, 5, "2.2"))
    (d,) = dispositivos.dispositivos_de(org.id)
    assert d["version_code"] is None
    assert _avisos_de_reloj(org.id) == []


# --------------------------------------------------------------------------
# Las rutas: version y descarga, y quien puede
# --------------------------------------------------------------------------

def test_el_reloj_pregunta_la_version_y_sabe_si_le_toca(monkeypatch, publicada_7):
    cliente, h, _ = _cliente_con_reloj(monkeypatch)
    r = cliente.get("/api/reloj/version", headers=_con_version(h, 6, "2.3"))
    assert r.status_code == 200
    assert (r.json()["versionCode"], r.json()["versionName"], r.json()["actualizar"]) == (7, "2.4", True)
    r = cliente.get("/api/reloj/version", headers=_con_version(h, 7, "2.4"))
    assert r.json()["actualizar"] is False


def test_el_reloj_baja_el_apk_y_el_sha256_cuadra(monkeypatch, apk):
    cliente, h, _ = _cliente_con_reloj(monkeypatch)
    v = cliente.get("/api/reloj/version", headers=h).json()
    r = cliente.get("/api/reloj/apk", headers=h)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert hashlib.sha256(r.content).hexdigest() == v["sha256"] == r.headers["x-jarvis-sha256"]
    assert r.headers["x-jarvis-version-code"] == str(v["versionCode"])
    assert len(r.content) == v["tamano"]


def test_la_app_del_telefono_baja_el_apk_con_la_sesion(monkeypatch, apk):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    cliente = TestClient(app)
    assert cliente.get("/api/reloj/version").status_code == 401   # sin sesion, nada
    assert cliente.get("/api/reloj/apk").status_code == 401
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    v = cliente.get("/api/reloj/version").json()
    assert "actualizar" not in v
    r = cliente.get("/api/reloj/apk")
    assert r.status_code == 200 and hashlib.sha256(r.content).hexdigest() == v["sha256"]


def test_sin_apk_las_rutas_dan_404(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_RELOJ_APK", str(tmp_path / "no-esta.apk"))
    cliente, h, _ = _cliente_con_reloj(monkeypatch)
    assert cliente.get("/api/reloj/version", headers=h).status_code == 404
    assert cliente.get("/api/reloj/apk", headers=h).status_code == 404


def test_el_token_del_reloj_sigue_sin_abrir_lo_demas(monkeypatch, apk):
    cliente, h, _ = _cliente_con_reloj(monkeypatch)
    h = _con_version(h, 5, "2.2")
    assert cliente.get("/api/dispositivos", headers=h).status_code == 403
    assert cliente.get("/api/integraciones", headers=h).status_code == 403
    assert cliente.get("/api/reloj/version", headers={"Authorization": "Bearer otro"}).status_code == 401


def test_integraciones_ve_la_version_de_cada_reloj(monkeypatch, apk):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    from backend import acceso
    admin = acceso.por_defecto()
    _, token = dispositivos.vincular(dispositivos.generar_codigo(admin.id)["codigo"], "Galaxy Watch")
    cliente = TestClient(app)
    cliente.get("/api/dispositivos/yo", headers={"Authorization": f"Bearer {token}",
                                                 "X-Jarvis-Reloj-Version": "5", "X-Jarvis-Reloj-Version-Nombre": "2.2"})
    cliente.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    (d,) = cliente.get("/api/dispositivos").json()["dispositivos"]
    assert (d["nombre"], d["version_code"], d["version_nombre"]) == ("Galaxy Watch", 5, "2.2")
