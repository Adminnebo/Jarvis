import pytest

from backend import basedatos, gmail, integraciones, secretos


def _tablas():
    with basedatos.conexion() as con:
        return {f["name"] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_existen_las_tablas_de_integraciones():
    assert {"integraciones", "reglas_aviso", "avisos", "correos_vistos",
            "zernio_cuentas", "zernio_eventos", "whatsapp_pendientes"} <= _tablas()


def test_guardar_y_leer_la_conexion_con_el_token_cifrado():
    assert integraciones.guardar_gmail("u1", "ana@gmail.com", "refresh-1", "100") is None
    with basedatos.conexion() as con:
        crudo = con.execute("SELECT token FROM integraciones").fetchone()["token"]
    assert "refresh-1" not in crudo
    c = integraciones.conexion("u1")
    assert c["cuenta"] == "ana@gmail.com" and c["token"] == "refresh-1"
    assert c["cursor"] == "100" and c["estado"] == "conectado"


def test_reconectar_devuelve_el_token_anterior():
    integraciones.guardar_gmail("u1", "ana@gmail.com", "viejo", "1")
    assert integraciones.guardar_gmail("u1", "ana@gmail.com", "nuevo", "2") == "viejo"
    assert integraciones.conexion("u1")["token"] == "nuevo"


def test_conectados_solo_trae_los_conectados():
    integraciones.guardar_gmail("u1", "a@gmail.com", "r1", "1")
    integraciones.guardar_gmail("u2", "b@gmail.com", "r2", "1")
    integraciones.marcar_desconectado("u2", "Google retiro el acceso")
    assert [c["usuario_id"] for c in integraciones.conectados()] == ["u1"]
    assert integraciones.conexion("u2")["error"] == "Google retiro el acceso"


def test_desconectar_borra_el_token_y_lo_devuelve():
    integraciones.guardar_gmail("u1", "a@gmail.com", "r1", "1")
    assert integraciones.desconectar("u1") == "r1"
    c = integraciones.conexion("u1")
    assert c["estado"] == "desconectado" and c["token"] is None
    assert integraciones.desconectar("u1") is None


def test_mover_cursor():
    integraciones.guardar_gmail("u1", "a@gmail.com", "r1", "1")
    integraciones.mover_cursor("u1", "55")
    assert integraciones.conexion("u1")["cursor"] == "55"


def test_reglas_por_defecto_y_guardadas():
    assert integraciones.reglas("u1") == {"reglas": "", "activo": True, "al_tocar": "voz", "seguimiento_horas": 4, "dedica": ""}
    integraciones.guardar_reglas("u1", "clientes y pagos", True)
    assert integraciones.reglas("u1") == {"reglas": "clientes y pagos", "activo": True, "al_tocar": "voz", "seguimiento_horas": 4, "dedica": ""}
    integraciones.guardar_reglas("u1", "x", False, "abrir")
    integraciones.guardar_reglas("u1", "x", True)            # sin decirlo: queda como estaba
    assert integraciones.reglas("u1")["al_tocar"] == "abrir"


def test_al_tocar_solo_admite_dos_valores():
    with pytest.raises(ValueError):
        integraciones.guardar_reglas("u1", "x", True, "otra")


def test_catalogo_muestra_gmail_con_su_estado(monkeypatch):
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "y")
    monkeypatch.setattr(gmail, "permisos", lambda r: set())   # sin salir a Google
    integraciones.guardar_gmail("u1", "a@gmail.com", "r1", "1")
    app = integraciones.catalogo("u1")[0]
    assert app["app"] == "gmail" and app["disponible"] and app["estado"] == "conectado"
    assert app["cuenta"] == "a@gmail.com" and "token" not in app


def test_conectar_gmail_guarda_y_revoca_el_anterior(monkeypatch):
    revocados = []
    integraciones.guardar_gmail("u1", "a@gmail.com", "viejo", "1")
    monkeypatch.setattr(gmail, "canjear_codigo", lambda c: {"access_token": "a", "refresh_token": "nuevo"})
    monkeypatch.setattr(gmail, "perfil", lambda t: {"email": "ana@gmail.com", "historyId": "500"})
    monkeypatch.setattr(gmail, "revocar", revocados.append)
    assert integraciones.conectar_gmail("u1", "codigo") == "ana@gmail.com"
    assert integraciones.conexion("u1")["cursor"] == "500"
    assert revocados == ["viejo"]


from backend import zernio


def test_catalogo_trae_whatsapp(monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    apps = {a["app"]: a for a in integraciones.catalogo("u1")}
    assert apps["whatsapp"]["disponible"] and apps["whatsapp"]["estado"] == "sin_conectar"


def test_iniciar_whatsapp_crea_el_perfil_una_sola_vez(monkeypatch):
    llamadas = []
    monkeypatch.setattr(zernio, "perfil_de", lambda u, n: llamadas.append((u, n)) or "p1")
    assert integraciones.iniciar_whatsapp("u1", "Ana") == "p1"
    assert integraciones.iniciar_whatsapp("u1", "Ana") == "p1"
    assert llamadas == [("u1", "Ana")]


def test_guardar_y_desconectar_whatsapp(monkeypatch):
    monkeypatch.setattr(zernio, "perfil_de", lambda u, n: "p1")
    integraciones.iniciar_whatsapp("u1", "Ana")
    integraciones.guardar_whatsapp("u1", "acc-1", "+1 809 555 1234")
    assert integraciones.usuario_de_cuenta("acc-1") == "u1"
    c = integraciones.conexion("u1", "whatsapp")
    assert c["estado"] == "conectado" and c["cuenta"] == "+1 809 555 1234"
    assert [x["usuario_id"] for x in integraciones.conectados("whatsapp")] == ["u1"]
    assert integraciones.desconectar_whatsapp("u1") == "acc-1"
    assert integraciones.usuario_de_cuenta("acc-1") is None
    assert integraciones.conexion("u1", "whatsapp")["estado"] == "desconectado"
    assert integraciones.cuenta_zernio("u1")["perfil_id"] == "p1"   # el perfil se conserva
    assert integraciones.desconectar_whatsapp("u1") is None


def test_la_misma_cuenta_en_otra_persona_se_mueve(monkeypatch):
    monkeypatch.setattr(zernio, "perfil_de", lambda u, n: f"p-{u}")
    for u in ("u1", "u2"):
        integraciones.iniciar_whatsapp(u, u)
    integraciones.guardar_whatsapp("u1", "acc-1", "x")
    integraciones.guardar_whatsapp("u2", "acc-1", "x")
    assert integraciones.usuario_de_cuenta("acc-1") == "u2"


from backend import zernio as zernio_mod


def test_existen_las_tablas_de_outlook():
    assert {"outlook_cuentas", "horario_laboral"} <= _tablas()


def test_outlook_guardar_buscar_y_desconectar():
    integraciones.guardar_outlook("u1", "acc-o1", "ana@contoso.com")
    assert integraciones.cuenta_outlook("u1") == "acc-o1"
    assert integraciones.usuario_de_outlook("acc-o1") == "u1"
    fila = integraciones.conexion("u1", "outlook")
    assert fila["cuenta"] == "ana@contoso.com" and fila["estado"] == "conectado" and fila["cursor"]
    assert integraciones.desconectar_outlook("u1") == "acc-o1"
    assert integraciones.cuenta_outlook("u1") is None
    assert integraciones.usuario_de_outlook("acc-o1") is None
    assert integraciones.conexion("u1", "outlook")["estado"] == "desconectado"
    assert integraciones.desconectar_outlook("u1") is None


def test_outlook_marcado_desconectado_sigue_ubicable_para_el_webhook():
    integraciones.guardar_outlook("u1", "acc-o1", "ana@contoso.com")
    integraciones.marcar_desconectado("u1", "permiso", app="outlook")
    assert integraciones.cuenta_outlook("u1") is None
    assert integraciones.usuario_de_outlook("acc-o1") == "u1"


def test_outlook_la_misma_cuenta_en_otra_persona_se_mueve():
    integraciones.guardar_outlook("u1", "acc-o1", "a@x.com")
    integraciones.guardar_outlook("u2", "acc-o1", "a@x.com")
    assert integraciones.usuario_de_outlook("acc-o1") == "u2"
    assert integraciones.cuenta_outlook("u1") is None
    assert integraciones.conexion("u1", "outlook")["estado"] == "desconectado"


def test_catalogo_trae_outlook(monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    apps = {a["app"]: a for a in integraciones.catalogo("u1")}
    assert apps["outlook"]["disponible"] and apps["outlook"]["estado"] == "sin_conectar"


def test_perfil_zernio_es_el_mismo_que_el_de_whatsapp(monkeypatch):
    llamadas = []
    monkeypatch.setattr(zernio_mod, "perfil_de", lambda u, n: llamadas.append(u) or "p1")
    assert integraciones.perfil_zernio("u1", "Ana") == "p1"
    assert integraciones.iniciar_whatsapp("u1", "Ana") == "p1"
    assert llamadas == ["u1"]


def test_horario_por_defecto_y_guardado():
    assert integraciones.horario("u1") == {"inicio": "08:00", "fin": "18:00", "dias": [1, 2, 3, 4, 5],
                                           "zona": "America/Santo_Domingo"}
    h = integraciones.guardar_horario("u1", "09:00", "17:30", [6, 1, 1], "America/New_York")
    assert h == {"inicio": "09:00", "fin": "17:30", "dias": [1, 6], "zona": "America/New_York"}
    assert integraciones.horario("u1") == h


@pytest.mark.parametrize("inicio, fin, dias, zona", [
    ("9", "17:00", [1], ""),
    ("18:00", "08:00", [1], ""),
    ("08:00", "18:00", [], ""),
    ("08:00", "18:00", [8], ""),
    ("08:00", "18:00", [1], "Marte/Olimpo"),
])
def test_horario_malo_es_valueerror(inicio, fin, dias, zona):
    with pytest.raises(ValueError):
        integraciones.guardar_horario("u1", inicio, fin, dias, zona)


def test_conectar_gmail_anota_si_dio_el_calendario(monkeypatch):
    escopo = {"scope": ""}
    monkeypatch.setattr(gmail, "canjear_codigo",
                        lambda c: {"access_token": "a", "refresh_token": "r", **escopo})
    monkeypatch.setattr(gmail, "perfil", lambda t: {"email": "ana@gmail.com", "historyId": "1"})
    monkeypatch.setattr(gmail, "revocar", lambda t: None)
    integraciones.conectar_gmail("u1", "c")
    assert not integraciones.calendario_google("u1")
    escopo["scope"] = "https://www.googleapis.com/auth/calendar.events"
    integraciones.conectar_gmail("u1", "c")
    assert integraciones.calendario_google("u1")
    integraciones.marcar_desconectado("u1", "x")
    assert not integraciones.calendario_google("u1")
    integraciones.conectar_gmail("u1", "c")
    integraciones.desconectar("u1")
    assert not integraciones.calendario_google("u1")


def test_existe_la_tabla_del_calendario_de_google():
    assert "google_calendario" in _tablas()


def test_catalogo_dice_si_gmail_tiene_calendario(monkeypatch):
    monkeypatch.setattr(gmail, "canjear_codigo", lambda c: {"access_token": "a", "refresh_token": "r",
                                                           "scope": gmail.CALENDARIO})
    monkeypatch.setattr(gmail, "perfil", lambda t: {"email": "ana@gmail.com", "historyId": "1"})
    monkeypatch.setattr(gmail, "revocar", lambda t: None)
    apps = {a["app"]: a for a in integraciones.catalogo("u1")}
    assert apps["gmail"]["calendario"] is False and apps["outlook"]["calendario"] is False   # sin Zernio, sin calendario
    integraciones.conectar_gmail("u1", "c")
    assert {a["app"]: a for a in integraciones.catalogo("u1")}["gmail"]["calendario"] is True


# --- WhatsApp por Evolution ---

def test_preparar_evolution_crea_la_fila_una_vez():
    from backend import evolution_wa  # noqa: F401 - asegura que el modulo carga

    primera = integraciones.preparar_evolution("u1")
    assert primera["instancia"] == "jarvis-u1" and len(primera["clave"]) >= 30
    assert integraciones.preparar_evolution("u1") == primera
    assert integraciones.usuario_de_clave(primera["clave"]) == ("u1", "jarvis-u1")
    assert integraciones.usuario_de_clave("otra") is None
    assert integraciones.usuario_de_clave("") is None


def test_conectar_y_borrar_evolution():
    integraciones.preparar_evolution("u1")
    integraciones.conectar_evolution("u1", "18095551234")
    c = integraciones.conexion("u1", "whatsapp")
    assert c["estado"] == "conectado" and c["cuenta"] == "+1 809-555-1234"
    assert integraciones.instancia_evolution("u1")["numero"] == "18095551234"
    assert integraciones.borrar_evolution("u1") == "jarvis-u1"
    assert integraciones.instancia_evolution("u1") is None
    assert integraciones.conexion("u1", "whatsapp")["estado"] == "desconectado"
    assert integraciones.borrar_evolution("u1") is None


def test_catalogo_whatsapp_con_evolution(monkeypatch):
    monkeypatch.delenv("ZERNIO_API_KEY", raising=False)
    monkeypatch.setenv("EVOLUTION_URL", "https://evo")
    monkeypatch.setenv("EVOLUTION_API_KEY", "k")
    wa = {a["app"]: a for a in integraciones.catalogo("u1")}["whatsapp"]
    assert wa["disponible"] and wa["vincular"] and "QR" in wa["descripcion"]


# --- Google: Drive, Tareas y Contactos (se piden ya, las funciones llegan despues) ---

def test_se_piden_drive_tareas_y_contactos():
    from urllib.parse import parse_qs, urlparse
    pedidos = parse_qs(urlparse(gmail.url_de_autorizacion("u1")).query)["scope"][0].split()
    assert not any("drive.file" in p for p in pedidos)   # Drive solo lectura
    for permiso in (gmail.DRIVE, gmail.TAREAS, gmail.CONTACTOS, gmail.OTROS_CONTACTOS,
                    gmail.LEER, gmail.ENVIAR, gmail.MODIFICAR, gmail.CALENDARIO, gmail.CALENDARIOS):
        assert permiso in pedidos


def test_partes_concedidas(monkeypatch):
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER, gmail.ENVIAR, gmail.TAREAS})
    partes = {p["clave"]: p["concedido"] for p in gmail.partes_concedidas("r")}
    assert partes == {"correo": True, "ordenar": False, "calendario": False, "calendarios": False,
                      "drive": False, "tareas": True, "contactos": False}


def test_catalogo_dice_que_dio_en_google(monkeypatch):
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "y")
    monkeypatch.setattr(gmail, "permisos", lambda r: {gmail.LEER, gmail.ENVIAR, gmail.DRIVE} if r == "r1" else set())
    apps = {a["app"]: a for a in integraciones.catalogo("u1")}
    assert apps["gmail"]["nombre"] == "Google" and "permisos" not in apps["gmail"]   # sin conectar
    integraciones.guardar_gmail("u1", "a@gmail.com", "r1", "1")
    permisos = {p["clave"]: p["concedido"] for p in {a["app"]: a for a in integraciones.catalogo("u1")}["gmail"]["permisos"]}
    assert permisos["correo"] and permisos["drive"] and not permisos["tareas"] and not permisos["contactos"]


def test_catalogo_sale_aunque_google_no_conteste(monkeypatch):
    def falla(r):
        raise gmail.ErrorGmail("Google retiro el acceso a este Gmail.", revocado=True)
    monkeypatch.setattr(gmail, "permisos", falla)
    integraciones.guardar_gmail("u1", "a@gmail.com", "r1", "1")
    app = {a["app"]: a for a in integraciones.catalogo("u1")}["gmail"]
    assert app["estado"] == "conectado" and app["permisos"] is None
