"""La clave propia de Jarvis y la pestaña Cuentas del superadmin (claves_propias.py).

Toca el login de personas reales: lo primero que se prueba es que, sin marcas, todo
entra igual que antes.
"""

import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import basedatos, claves_propias, cuentas, supabase_sesion
from backend.main import app

ED = "aaaaaaaa-0000-0000-0000-000000000001"
CARLOS = "bbbbbbbb-0000-0000-0000-000000000002"
ANA = "cccccccc-0000-0000-0000-000000000003"

PERSONAS = {
    ED: {"email": "edmond@neboaiconsulting.com", "full_name": "Edmond Constantin",
         "role": "super_admin", "permissions": [], "password": "panel-de-ed"},
    CARLOS: {"email": "carlos@jh.com", "full_name": "Carlos Garcia",
             "role": "agent", "permissions": ["jarvis.usar"], "password": "panel-de-carlos"},
    ANA: {"email": "ana@jh.com", "full_name": "Ana Nueva",
          "role": "agent", "permissions": ["jarvis.usar"], "password": "panel-de-ana"},
}
CLAVE_NUEVA = "mi-clave-secreta-de-jarvis"


class _R:
    def __init__(self, estado, cuerpo):
        self.status_code = estado
        self._cuerpo = cuerpo

    def json(self):
        return self._cuerpo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("mal", request=None, response=self)


def _token(uuid):
    return f"jwt.{uuid}.firma"


@pytest.fixture
def panel(monkeypatch):
    """Supabase de mentira con tres personas. `ocultas` saca perfiles del directorio."""
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setenv("SUPABASE_PROJECT_REF", "abcdefghijklmnopqrst")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service")
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    monkeypatch.setenv("JARVIS_ORGANIZACION_PANELES", "JH Electroalambres")
    supabase_sesion.limpiar_cache()
    cuentas.asegurar_organizacion_de_paneles()
    estado = {"ocultas": set(), "logins": []}

    def perfil(uuid):
        datos = {k: v for k, v in PERSONAS[uuid].items() if k != "password"}
        return {"id": uuid, "platforms": [], **datos}

    def post(url, params=None, json=None, headers=None, timeout=None):
        estado["logins"].append(json.get("email"))
        for uuid, p in PERSONAS.items():
            if json.get("email") == p["email"] and json.get("password") == p["password"]:
                return _R(200, {"access_token": _token(uuid)})
        return _R(400, {"error": "invalid_grant"})

    def get(url, params=None, headers=None, timeout=None):
        if url.endswith("/auth/v1/user"):
            for uuid in PERSONAS:
                if headers.get("Authorization") == f"Bearer {_token(uuid)}":
                    return _R(200, {"id": uuid})
            return _R(401, {})
        if url.endswith("/auth/v1/admin/users"):
            return _R(200, {"users": [{"id": u} for u in PERSONAS] if params["page"] == "1" else []})
        if "/auth/v1/admin/users/" in url:
            return _R(200, {"id": url.rsplit("/", 1)[1]})
        filtro = (params or {}).get("id", "")
        if filtro.startswith("eq."):
            uuid = filtro[3:]
            return _R(200, [perfil(uuid)] if uuid in PERSONAS and uuid not in estado["ocultas"] else [])
        return _R(200, [perfil(u) for u in PERSONAS if u not in estado["ocultas"]])

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", get)
    return estado


def _entrar(email, password):
    cliente = TestClient(app)
    r = cliente.post("/acceso/cuenta", data={"email": email, "password": password}, follow_redirects=False)
    return cliente, r


def _ed(monkeypatch):
    monkeypatch.setenv("JARVIS_SUPERADMINS", f"sb-{ED}")
    cliente, r = _entrar(PERSONAS[ED]["email"], PERSONAS[ED]["password"])
    assert r.status_code == 303
    return cliente


def _fila(uuid):
    return claves_propias.fila(f"sb-{uuid}")


# --------------------------------------------------------------------------
# Con todo apagado, igual que antes
# --------------------------------------------------------------------------

def test_sin_marcas_el_login_del_panel_es_igual(panel):
    cliente, r = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert cliente.get("/api/estado").status_code == 200
    # Sin superadmins configurados nadie ve la pestaña.
    assert cliente.get("/api/cuentas").status_code == 403
    assert cliente.get("/api/estado").json()["es_superadmin"] is False


def test_sin_marcas_el_boton_del_panel_y_el_widget_son_iguales(panel):
    cliente = TestClient(app)
    r = cliente.post("/acceso/supabase", json={"token": _token(CARLOS)})
    assert r.status_code == 200
    assert cliente.get("/api/estado").status_code == 200
    widget = TestClient(app).get("/api/estado", headers={"Authorization": f"Bearer {_token(CARLOS)}"})
    assert widget.status_code == 200


def test_sin_marcas_las_cuentas_de_organizacion_y_la_clave_del_servidor_entran(panel):
    cuentas.crear_organizacion("Otra", "Pepe", "pepe@otra.com", "clave-de-pepe")
    cliente, r = _entrar("pepe@otra.com", "clave-de-pepe")
    assert r.status_code == 303
    assert cliente.get("/api/estado").status_code == 200
    admin = TestClient(app)
    assert admin.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False).status_code == 303
    assert admin.get("/api/estado").status_code == 200


def test_credenciales_malas_siguen_dando_401(panel):
    _, r = _entrar(PERSONAS[CARLOS]["email"], "otra")
    assert r.status_code == 401


# --------------------------------------------------------------------------
# Solo superadmin
# --------------------------------------------------------------------------

def test_solo_el_superadmin_entra_a_la_pestana_y_sus_apis(panel, monkeypatch):
    monkeypatch.setenv("JARVIS_SUPERADMINS", f"sb-{ED}")
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    admin = TestClient(app)
    admin.post("/acceso", data={"clave": "la-del-admin"})   # rol admin, pero no superadmin

    for cliente in (carlos, admin):
        r = cliente.get("/api/cuentas")
        assert r.status_code == 403 and r.json()["codigo"] == "solo_superadmin"
        for ruta in (f"/api/cuentas/sb-{CARLOS}/forzar-cambio", f"/api/cuentas/sb-{CARLOS}/desactivar",
                     f"/api/cuentas/sb-{CARLOS}/cerrar-sesiones", "/api/cuentas/organizacion/paneles/forzar-cambio"):
            assert cliente.post(ruta).status_code == 403
    assert _fila(CARLOS)["debe_cambiar"] == 0 and _fila(CARLOS)["desactivada"] == 0

    ed = _ed(monkeypatch)
    r = ed.get("/api/cuentas")
    assert r.status_code == 200
    nombres = {c["nombre"] for c in r.json()["cuentas"]}
    assert {"Edmond Constantin", "Carlos Garcia", "Ana Nueva"} <= nombres   # Ana aun no entro: sale del directorio
    assert ed.get("/api/estado").json()["es_superadmin"] is True


# --------------------------------------------------------------------------
# Forzar el cambio en una cuenta
# --------------------------------------------------------------------------

def test_forzar_cierra_sesiones_y_da_403_en_api_hasta_crear_la_clave(panel, monkeypatch):
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert carlos.get("/api/estado").status_code == 200
    ed = _ed(monkeypatch)

    assert ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio").status_code == 200
    assert carlos.get("/api/estado").status_code == 401          # su sesion vieja se cerro

    carlos, r = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert r.status_code == 303                                     # entra con la del panel...
    r = carlos.get("/api/estado")
    assert r.status_code == 403 and r.json()["codigo"] == "debe_cambiar_clave"   # ...pero solo para crearla
    assert carlos.post("/api/chat", json={"mensaje": "hola"}).status_code == 403
    r = carlos.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/acceso/nueva-clave"
    assert "Crea tu clave de Jarvis" in carlos.get("/acceso/nueva-clave").text

    def crear(clave, confirmacion=None):
        return carlos.post("/acceso/nueva-clave", data={"clave": clave, "confirmacion": confirmacion or clave},
                           follow_redirects=False)

    assert crear("corta").status_code == 400
    assert crear(CLAVE_NUEVA, "otra-cosa-distinta").status_code == 400
    r = crear(PERSONAS[CARLOS]["password"])
    assert r.status_code == 400 and "panel" in r.text                # no puede ser la del panel
    r = crear(CLAVE_NUEVA)
    assert r.status_code == 303
    assert carlos.get("/api/estado").status_code == 200              # con la cookie nueva, adentro

    # Desde ahora: la del panel ya no abre Jarvis, la propia si.
    _, r = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert r.status_code == 403 and "propia clave de Jarvis" in r.text
    otro, r = _entrar(PERSONAS[CARLOS]["email"], CLAVE_NUEVA)
    assert r.status_code == 303
    assert otro.get("/api/estado").status_code == 200
    # Ni el boton del panel.
    r = TestClient(app).post("/acceso/supabase", json={"token": _token(CARLOS)})
    assert r.status_code == 403 and r.json()["codigo"] == "usa_tu_clave"


def test_la_clave_nueva_no_puede_ser_la_anterior(panel, monkeypatch):
    ed = _ed(monkeypatch)
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    carlos.post("/acceso/nueva-clave", data={"clave": CLAVE_NUEVA, "confirmacion": CLAVE_NUEVA})
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    # Con la marca puesta, la clave vieja no abre: se entra con la del panel para crear otra.
    _, r = _entrar(PERSONAS[CARLOS]["email"], CLAVE_NUEVA)
    assert r.status_code == 401
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    r = carlos.post("/acceso/nueva-clave", data={"clave": CLAVE_NUEVA, "confirmacion": CLAVE_NUEVA})
    assert r.status_code == 400 and "distinta de la anterior" in r.text


# --------------------------------------------------------------------------
# El hash: no reversible, nunca devuelto, nadie fija una ajena
# --------------------------------------------------------------------------

def test_la_clave_se_guarda_como_scrypt_y_no_sale_por_ninguna_api(panel, monkeypatch):
    ed = _ed(monkeypatch)
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    carlos.post("/acceso/nueva-clave", data={"clave": CLAVE_NUEVA, "confirmacion": CLAVE_NUEVA})

    guardado = _fila(CARLOS)["clave_hash"]
    assert guardado.startswith("scrypt$32768$8$1$")
    assert CLAVE_NUEVA not in guardado
    assert claves_propias.verificar(CLAVE_NUEVA, guardado)
    assert not claves_propias.verificar("otra", guardado)
    # Dos hashes de la misma clave no se parecen (sal aleatoria).
    assert claves_propias.hashear(CLAVE_NUEVA) != claves_propias.hashear(CLAVE_NUEVA)

    for respuesta in (ed.get("/api/cuentas"), carlos.get("/api/estado")):
        assert respuesta.status_code == 200
        assert "scrypt" not in respuesta.text and CLAVE_NUEVA not in respuesta.text
        assert guardado.split("$")[-1] not in respuesta.text
    # La base guarda el hash y nada mas: ninguna columna con la clave.
    with sqlite3.connect(basedatos.archivo()) as con:
        volcado = "\n".join(con.iterdump())
    assert CLAVE_NUEVA not in volcado


def test_nadie_puede_fijar_la_clave_de_otro(panel, monkeypatch):
    ed = _ed(monkeypatch)
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    antes = _fila(CARLOS)

    # Las rutas de la pestaña no reciben claves: mandarla no hace nada.
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio", json={"clave": "fijada-por-ed-123"})
    ed.post(f"/api/cuentas/sb-{CARLOS}/quitar-obligacion", json={"clave": "fijada-por-ed-123"})
    assert _fila(CARLOS)["clave_hash"] is None
    # /acceso/nueva-clave crea solo la de quien la pide, por su cookie: a Ed lo devuelve al inicio.
    r = ed.post("/acceso/nueva-clave", data={"clave": "fijada-por-ed-123", "confirmacion": "fijada-por-ed-123",
                                             "usuario_id": f"sb-{CARLOS}"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert _fila(CARLOS)["clave_hash"] is None and _fila(ED)["clave_hash"] is None
    assert antes["debe_cambiar"] == 1
    # Y no existe ninguna ruta de la pestaña que hable de claves.
    rutas = {r.path for r in app.routes if getattr(r, "path", "").startswith("/api/cuentas")}
    assert rutas == {
        "/api/cuentas", "/api/cuentas/{id_usuario}/forzar-cambio", "/api/cuentas/{id_usuario}/quitar-obligacion",
        "/api/cuentas/{id_usuario}/desactivar", "/api/cuentas/{id_usuario}/activar",
        "/api/cuentas/{id_usuario}/cerrar-sesiones", "/api/cuentas/{id_usuario}/dispositivos/{id_dispositivo}",
        "/api/cuentas/organizacion/{organizacion_id}/forzar-cambio",
        "/api/cuentas/organizacion/{organizacion_id}/quitar-regla",
    }


# --------------------------------------------------------------------------
# Toda la organizacion
# --------------------------------------------------------------------------

def test_forzar_a_la_organizacion_marca_a_todos_menos_superadmins_y_a_los_que_lleguen(panel, monkeypatch):
    panel["ocultas"].add(ANA)            # Ana todavia no tiene acceso cuando se fuerza
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    ed = _ed(monkeypatch)

    r = ed.post("/api/cuentas/organizacion/paneles/forzar-cambio")
    assert r.status_code == 200 and r.json()["marcadas"] == 1
    assert _fila(CARLOS)["debe_cambiar"] == 1
    assert _fila(ED)["debe_cambiar"] == 0                       # el superadmin no se toca
    assert ed.get("/api/estado").status_code == 200
    assert carlos.get("/api/estado").status_code == 401

    panel["ocultas"].discard(ANA)        # le dan permiso despues: entra por primera vez
    claves_propias.olvidar_sincronizacion()
    ana, r = _entrar(PERSONAS[ANA]["email"], PERSONAS[ANA]["password"])
    assert r.status_code == 303
    assert ana.get("/api/estado").json()["codigo"] == "debe_cambiar_clave"

    # Deshacer: quien no creo su clave vuelve a entrar como antes.
    r = ed.post("/api/cuentas/organizacion/paneles/quitar-regla")
    assert r.status_code == 200 and r.json()["liberadas"] == 2
    assert ana.get("/api/estado").status_code == 200


def test_auditoria_de_cada_accion(panel, monkeypatch):
    ed = _ed(monkeypatch)
    _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    ed.post(f"/api/cuentas/sb-{CARLOS}/cerrar-sesiones")
    ed.post(f"/api/cuentas/sb-{CARLOS}/desactivar")
    ed.post(f"/api/cuentas/sb-{CARLOS}/activar")
    ed.post("/api/cuentas/organizacion/paneles/forzar-cambio")

    registro = ed.get("/api/cuentas").json()["auditoria"]
    acciones = [(a["actor_nombre"], a["accion"]) for a in registro]
    assert acciones[:5] == [
        ("Edmond Constantin", "forzar_cambio_organizacion"), ("Edmond Constantin", "activar"),
        ("Edmond Constantin", "desactivar"), ("Edmond Constantin", "cerrar_sesiones"),
        ("Edmond Constantin", "forzar_cambio"),
    ]
    assert all(a["cuando"] for a in registro)
    assert registro[1]["objetivo_nombre"] == "Carlos Garcia"


def test_no_se_puede_desactivar_a_si_mismo(panel, monkeypatch):
    ed = _ed(monkeypatch)
    r = ed.post(f"/api/cuentas/sb-{ED}/desactivar")
    assert r.status_code == 400
    assert ed.get("/api/estado").status_code == 200


def test_desactivar_quita_el_acceso_y_activar_lo_devuelve(panel, monkeypatch):
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    ed = _ed(monkeypatch)
    ed.post(f"/api/cuentas/sb-{CARLOS}/desactivar")
    assert carlos.get("/api/estado").status_code == 401
    _, r = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert r.status_code == 403 and "desactivado" in r.text
    ed.post(f"/api/cuentas/sb-{CARLOS}/activar")
    carlos, r = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert r.status_code == 303 and carlos.get("/api/estado").status_code == 200


# --------------------------------------------------------------------------
# Aparatos y widget
# --------------------------------------------------------------------------

def _vincular_reloj(cliente):
    codigo = cliente.post("/api/dispositivos/codigo", json={"tipo": "reloj"}).json()["codigo"]
    return TestClient(app).post("/api/dispositivos/vincular", json={"codigo": codigo}).json()["token"]


def test_el_reloj_sigue_andando_con_la_marca_y_se_corta_al_desactivar(panel, monkeypatch):
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    token = _vincular_reloj(carlos)
    reloj = {"Authorization": f"Bearer {token}"}
    ed = _ed(monkeypatch)

    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    assert TestClient(app).get("/api/dispositivos/yo", headers=reloj).status_code == 200

    cuenta = next(c for c in ed.get("/api/cuentas").json()["cuentas"] if c["id"] == f"sb-{CARLOS}")
    assert [d["tipo"] for d in cuenta["dispositivos"]] == ["reloj"]

    ed.post(f"/api/cuentas/sb-{CARLOS}/desactivar")
    r = TestClient(app).get("/api/dispositivos/yo", headers=reloj)
    assert r.status_code == 403 and r.json()["codigo"] == "cuenta_desactivada"
    ed.post(f"/api/cuentas/sb-{CARLOS}/activar")

    r = ed.delete(f"/api/cuentas/sb-{CARLOS}/dispositivos/{cuenta['dispositivos'][0]['id']}")
    assert r.status_code == 200
    assert TestClient(app).get("/api/dispositivos/yo", headers=reloj).status_code == 401
    assert ed.get("/api/cuentas").json()["auditoria"][0]["accion"] == "quitar_dispositivo"


def test_widget_pide_el_pase_de_la_clave_propia(panel, monkeypatch):
    ed = _ed(monkeypatch)
    widget = {"Authorization": f"Bearer {_token(CARLOS)}"}
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    r = TestClient(app).get("/api/estado", headers=widget)
    assert r.status_code == 403 and r.json()["codigo"] == "debe_cambiar_clave"

    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    carlos.post("/acceso/nueva-clave", data={"clave": CLAVE_NUEVA, "confirmacion": CLAVE_NUEVA})

    cliente = TestClient(app)
    r = cliente.get("/api/estado", headers=widget)
    assert r.status_code == 403 and r.json()["codigo"] == "falta_clave_jarvis"
    assert cliente.post("/api/acceso/pase", headers=widget, json={"clave": "mala"}).status_code == 403
    assert cliente.post("/api/acceso/pase", headers=widget, json={"clave": PERSONAS[CARLOS]["password"]}).status_code == 403
    pase = cliente.post("/api/acceso/pase", headers=widget, json={"clave": CLAVE_NUEVA}).json()["pase"]
    assert cliente.get("/api/estado", headers={**widget, "X-Jarvis-Pase": pase}).status_code == 200
    # El pase es de Carlos: con el token de otra persona no sirve.
    otro = {"Authorization": f"Bearer {_token(ED)}", "X-Jarvis-Pase": pase}
    assert claves_propias.pase_valido(pase, f"sb-{ED}") is False
    assert cliente.get("/api/estado", headers=otro).status_code == 200   # Ed no tiene clave propia: entra igual
    # Cerrar sesiones tambien invalida el pase.
    ed.post(f"/api/cuentas/sb-{CARLOS}/cerrar-sesiones")
    assert cliente.get("/api/estado", headers={**widget, "X-Jarvis-Pase": pase}).status_code == 403


# --------------------------------------------------------------------------
# Interruptor de emergencia
# --------------------------------------------------------------------------

def test_el_interruptor_apagado_vuelve_a_como_era(panel, monkeypatch):
    ed = _ed(monkeypatch)
    ed.post(f"/api/cuentas/sb-{CARLOS}/forzar-cambio")
    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    carlos.post("/acceso/nueva-clave", data={"clave": CLAVE_NUEVA, "confirmacion": CLAVE_NUEVA})

    monkeypatch.setenv("JARVIS_CLAVES_PROPIAS", "apagado")
    carlos, r = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    assert r.status_code == 303 and carlos.get("/api/estado").status_code == 200
    assert TestClient(app).get("/api/estado", headers={"Authorization": f"Bearer {_token(CARLOS)}"}).status_code == 200


def test_las_cuentas_de_organizacion_tambien(panel, monkeypatch):
    usuario = cuentas.crear_organizacion("Otra", "Pepe", "pepe@otra.com", "clave-de-pepe")
    ed = _ed(monkeypatch)
    assert ed.post(f"/api/cuentas/{usuario.id}/forzar-cambio").status_code == 200
    pepe, r = _entrar("pepe@otra.com", "clave-de-pepe")
    assert r.status_code == 303
    assert pepe.get("/api/estado").json()["codigo"] == "debe_cambiar_clave"
    r = pepe.post("/acceso/nueva-clave", data={"clave": "clave-de-pepe", "confirmacion": "clave-de-pepe"})
    assert r.status_code == 400                                     # la misma que puso quien la creo
    r = pepe.post("/acceso/nueva-clave", data={"clave": CLAVE_NUEVA, "confirmacion": CLAVE_NUEVA},
                  follow_redirects=False)
    assert r.status_code == 303
    _, r = _entrar("pepe@otra.com", "clave-de-pepe")
    assert r.status_code == 403
    pepe, r = _entrar("pepe@otra.com", CLAVE_NUEVA)
    assert r.status_code == 303 and pepe.get("/api/estado").status_code == 200


def test_las_claves_del_servidor_y_los_puentes_no_se_pueden_forzar(panel, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD_RELOJ", "clave-del-reloj")
    ed = _ed(monkeypatch)
    assert ed.post("/api/cuentas/reloj/forzar-cambio").status_code == 400
    assert ed.post("/api/cuentas/admin/desactivar").status_code == 400
    servidor = ed.get("/api/cuentas").json()["servidor"]
    assert {"reloj", "admin"} <= {s["id"] for s in servidor}


def test_quien_llega_despues_de_la_regla_con_una_cookie_vieja_tiene_que_volver_a_entrar(panel, monkeypatch):
    panel["ocultas"].add(ANA)
    ana, _ = _entrar(PERSONAS[ANA]["email"], PERSONAS[ANA]["password"])   # sin permiso: no entra
    ed = _ed(monkeypatch)
    # Ana entro antes y tiene una cookie de antes, pero el registro todavia no la conoce.
    from backend import acceso
    cookie_vieja = acceso.crear_token(acceso.Usuario(f"sb-{ANA}", "Ana Nueva", "usuario"))
    with basedatos.conexion() as con:
        con.execute("DELETE FROM cuentas_jarvis WHERE usuario_id = ?", (f"sb-{ANA}",))
    ed.post("/api/cuentas/organizacion/paneles/forzar-cambio")
    panel["ocultas"].discard(ANA)
    supabase_sesion.limpiar_cache()

    vieja = TestClient(app)
    vieja.cookies.set(acceso.COOKIE, cookie_vieja)
    r = vieja.get("/api/estado")
    assert r.status_code == 403 and r.json()["codigo"] == "debe_cambiar_clave"
    # ...y esa cookie ya no sirve para crear la clave: hay que entrar con la del panel.
    r = vieja.get("/acceso/nueva-clave", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/acceso"
    ana, r = _entrar(PERSONAS[ANA]["email"], PERSONAS[ANA]["password"])
    assert ana.get("/acceso/nueva-clave").status_code == 200


def test_cuentas_muestra_cuando_se_supo_del_telefono(panel, monkeypatch):
    from backend import avisos_telefono

    carlos, _ = _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    carlos.get("/api/avisos/telefono/pendientes", headers={"X-Jarvis-Movil-Version": "15"})
    carlos.post("/api/avisos/telefono/estado", json={
        "aparato": "aparato-de-carlos-1", "notificaciones": True, "bateria": False, "version": 15,
        "fabricante": "samsung", "modelo": "SM-S942B"})
    ed = _ed(monkeypatch)
    cuentas_ = {c["id"]: c for c in ed.get("/api/cuentas").json()["cuentas"]}
    telefono = cuentas_[f"sb-{CARLOS}"]["telefono"]
    assert telefono["version"] == 15 and telefono["minutos"] == 0
    assert telefono["aparatos"][0]["modelo"] == "SM-S942B" and telefono["aparatos"][0]["bateria"] is False
    assert cuentas_[f"sb-{ED}"]["telefono"] is None
    assert avisos_telefono.contacto(f"sb-{CARLOS}")["consulta"]


def test_cuentas_muestra_el_medidor_y_el_historial_de_aparatos(panel, monkeypatch):
    from backend import dispositivos

    _entrar(PERSONAS[CARLOS]["email"], PERSONAS[CARLOS]["password"])
    dispositivos.vincular(dispositivos.generar_codigo(f"sb-{CARLOS}")["codigo"], "Reloj de Carlos")
    dispositivos.vincular(dispositivos.generar_codigo(f"sb-{CARLOS}")["codigo"], "Reloj viejo")
    viejo = next(d for d in dispositivos.dispositivos_de(f"sb-{CARLOS}") if d["nombre"] == "Reloj viejo")
    dispositivos.revocar(f"sb-{CARLOS}", viejo["id"], origen="aparato")
    ed = _ed(monkeypatch)
    cuenta = next(c for c in ed.get("/api/cuentas").json()["cuentas"] if c["id"] == f"sb-{CARLOS}")
    (reloj,) = cuenta["dispositivos"]
    assert reloj["conectado"] is True and reloj["minutos"] == 0
    assert (cuenta["historial_aparatos"][0]["accion"], cuenta["historial_aparatos"][0]["origen"]) == (
        "desvinculado", "aparato")
