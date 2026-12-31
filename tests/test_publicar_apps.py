"""Las apps de Android de todos los asistentes salen juntas y sin pisarse (movil/publicar_apk.py)."""

import importlib.util
import json
from pathlib import Path

import pytest

MOVIL = Path(__file__).resolve().parents[1] / "movil"


@pytest.fixture
def pub(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("publicar_apk", MOVIL / "publicar_apk.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.publicadas, m.ordenes = {}, []
    m.ASISTENTES = [{**a, "publicar": True} for a in m.ASISTENTES]
    m.versiones = {a["id"]: 16 for a in m.ASISTENTES}
    m.existe = False
    paquetes = {a["id"]: a["paquete"] for a in m.ASISTENTES}
    monkeypatch.setattr(m, "leer_apk", lambda apk: {"package": paquetes[apk.stem], "versionName": str(m.versiones[apk.stem]),
                                                    "versionCode": m.versiones[apk.stem]})
    monkeypatch.setattr(m, "publicada", lambda repo, quien: m.publicadas.get(quien, 0))

    def run(orden, **_):
        m.ordenes.append([Path(x).name if "/" in x else x for x in orden])
        return type("R", (), {"returncode": 0 if m.existe or "view" not in orden else 1})()

    monkeypatch.setattr(m.subprocess, "run", run)
    for a in m.ASISTENTES:
        (tmp_path / f"{a['id']}.apk").write_bytes(a["id"].encode())
    m.carpeta = tmp_path
    monkeypatch.setattr(m.sys, "argv", ["publicar_apk.py", str(tmp_path)])
    return m


def subidos(m):
    return [x for o in m.ordenes if o[2] in ("create", "upload") for x in o if x.endswith((".apk", ".json"))]


def test_las_dos_van_en_el_mismo_release(pub):
    pub.publicadas = {"jarvis": 15, "odim": 15}
    pub.main()
    # Los nombres de Jarvis no cambian: los telefonos y el servidor de hoy los buscan asi.
    assert subidos(pub) == ["jarvis.apk", "odim.apk", "jarvis-movil.json", "odim-movil.json"]
    assert [o[3] for o in pub.ordenes if o[2] == "create"] == ["movil-v16"]


def test_un_asistente_nuevo_se_agrega_sin_tocar_a_jarvis(pub):
    pub.versiones = dict.fromkeys(pub.versiones, 15)
    pub.publicadas, pub.existe = {"jarvis": 15}, True
    pub.main()
    assert subidos(pub) == ["odim.apk", "odim-movil.json"]
    assert not any(o[2] == "create" for o in pub.ordenes)


def test_sin_version_nueva_no_se_publica_nada(pub):
    pub.publicadas = {"jarvis": 16, "odim": 16}
    pub.main()
    assert pub.ordenes == []


def test_el_indice_es_el_de_cada_una(pub):
    _, pendientes = pub.revisar(pub.carpeta, "Adminnebo/Jarvis", "abc")
    jarvis, odim = (p["indice"] for p in pendientes)
    assert jarvis["package"] == "com.neboai.jarvis" and jarvis["url"].endswith("/movil-v16/jarvis.apk")
    assert odim["package"] == "com.neboai.odim" and odim["url"].endswith("/movil-v16/odim.apk")
    assert jarvis["sha256"] != odim["sha256"]


def test_falta_una_o_esta_cambiada_y_no_sale_ninguna(pub):
    (pub.carpeta / "odim.apk").rename(pub.carpeta / "otra.apk")
    with pytest.raises(SystemExit):
        pub.main()
    assert pub.ordenes == []


def test_versiones_distintas_no_salen(pub):
    pub.versiones["odim"] = 17
    with pytest.raises(SystemExit):
        pub.main()
    assert pub.ordenes == []


def test_la_ficha_de_jarvis_no_cambia():
    # Con otro paquete, otra direccion u otro esquema, los telefonos de hoy no se actualizarian.
    fichas = {a["id"]: a for a in json.loads((MOVIL / "asistentes.json").read_text(encoding="utf-8"))}
    assert fichas["jarvis"] == {"id": "jarvis", "nombre": "Jarvis", "paquete": "com.neboai.jarvis",
                                "url": "https://asistente.neboaiconsulting.com", "esquema": "jarvisneboai",
                                "lentes": True, "reloj": True}
    for campo in ("id", "nombre", "paquete", "url", "esquema"):
        assert len({a[campo] for a in fichas.values()}) == len(fichas), campo


def test_la_que_no_se_publica_todavia_no_sale_aunque_sea_nueva(pub):
    pub.ASISTENTES = [{**a, "publicar": a["id"] == "jarvis"} for a in pub.ASISTENTES]
    pub.publicadas = {"jarvis": 15}
    pub.main()
    assert subidos(pub) == ["jarvis.apk", "jarvis-movil.json"]


def test_odim_no_se_publica_todavia():
    fichas = {a["id"]: a for a in json.loads((MOVIL / "asistentes.json").read_text(encoding="utf-8"))}
    assert fichas["odim"]["publicar"] is False
