import time

from backend import acceso, cuentas, dispositivos


def test_un_codigo_recien_generado_vincula():
    codigo_info = dispositivos.generar_codigo("jorge")
    assert len(codigo_info["codigo"]) == 6

    resultado = dispositivos.vincular(codigo_info["codigo"], "Mi reloj")
    assert resultado is not None

    usuario_id, token = resultado
    assert usuario_id == "jorge"
    assert token


def test_el_codigo_es_de_un_solo_uso():
    codigo_info = dispositivos.generar_codigo("jorge")
    assert dispositivos.vincular(codigo_info["codigo"]) is not None
    assert dispositivos.vincular(codigo_info["codigo"]) is None


def test_un_codigo_que_no_existe_no_vincula():
    assert dispositivos.vincular("XXXXXX") is None
    assert dispositivos.vincular("") is None


def test_un_codigo_vencido_no_vincula(monkeypatch):
    monkeypatch.setattr(dispositivos, "VIGENCIA_CODIGO", __import__("datetime").timedelta(seconds=0))
    codigo_info = dispositivos.generar_codigo("jorge")
    time.sleep(0.01)
    assert dispositivos.vincular(codigo_info["codigo"]) is None


def test_pedir_el_codigo_otra_vez_devuelve_el_mismo_si_sigue_vigente():
    primero = dispositivos.generar_codigo("jorge")
    segundo = dispositivos.generar_codigo("jorge")
    assert segundo["codigo"] == primero["codigo"]
    assert 0 < segundo["vence_en"] <= primero["vence_en"]
    assert dispositivos.vincular(primero["codigo"]) is not None


def test_si_el_codigo_vencio_se_pide_uno_nuevo(monkeypatch):
    import datetime as dt
    monkeypatch.setattr(dispositivos, "VIGENCIA_CODIGO", dt.timedelta(seconds=0))
    primero = dispositivos.generar_codigo("jorge")["codigo"]
    time.sleep(0.01)
    monkeypatch.setattr(dispositivos, "VIGENCIA_CODIGO", dt.timedelta(minutes=10))
    segundo = dispositivos.generar_codigo("jorge")
    assert segundo["vence_en"] == 600
    assert dispositivos.vincular(segundo["codigo"]) is not None


def test_despues_de_usar_el_codigo_se_pide_uno_nuevo():
    primero = dispositivos.generar_codigo("jorge")["codigo"]
    assert dispositivos.vincular(primero) is not None
    segundo = dispositivos.generar_codigo("jorge")["codigo"]
    assert dispositivos.vincular(segundo) is not None


def test_el_codigo_de_los_lentes_no_pisa_el_del_reloj():
    reloj = dispositivos.generar_codigo("jorge", "reloj")["codigo"]
    lentes = dispositivos.generar_codigo("jorge", "lentes")["codigo"]
    assert dispositivos.vincular(reloj) is not None
    assert dispositivos.vincular(lentes) is not None


def test_el_token_del_dispositivo_resuelve_al_dueno_por_variable(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_JORGE", "la-de-jorge")

    codigo = dispositivos.generar_codigo("jorge")["codigo"]
    _, token = dispositivos.vincular(codigo)

    usuario = dispositivos.usuario_de_token(token)
    assert usuario is not None
    assert usuario.id == "jorge"
    assert usuario.nombre == "Jorge"


def test_el_token_del_dispositivo_resuelve_al_dueno_de_una_organizacion():
    org = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")

    codigo = dispositivos.generar_codigo(org.id)["codigo"]
    _, token = dispositivos.vincular(codigo)

    usuario = dispositivos.usuario_de_token(token)
    assert usuario is not None
    assert usuario.id == org.id
    assert usuario.organizacion_id == org.organizacion_id


def test_un_token_invalido_no_resuelve_a_nadie():
    assert dispositivos.usuario_de_token("lo-que-sea") is None
    assert dispositivos.usuario_de_token("") is None


def test_si_borran_la_cuenta_el_dispositivo_se_queda_sin_dueno(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_JORGE", "la-de-jorge")

    codigo = dispositivos.generar_codigo("jorge")["codigo"]
    _, token = dispositivos.vincular(codigo)
    assert dispositivos.usuario_de_token(token) is not None

    monkeypatch.delenv("JARVIS_PASSWORD_JORGE")
    assert dispositivos.usuario_de_token(token) is None


def test_listar_y_revocar_dispositivos():
    codigo = dispositivos.generar_codigo("jorge")["codigo"]
    dispositivos.vincular(codigo, "Mi reloj")

    lista = dispositivos.dispositivos_de("jorge")
    assert len(lista) == 1
    assert lista[0]["nombre"] == "Mi reloj"

    assert dispositivos.revocar("jorge", lista[0]["id"]) is True
    assert dispositivos.dispositivos_de("jorge") == []


def test_no_se_puede_revocar_el_dispositivo_de_otro():
    codigo = dispositivos.generar_codigo("jorge")["codigo"]
    dispositivos.vincular(codigo)
    id_dispositivo = dispositivos.dispositivos_de("jorge")[0]["id"]

    assert dispositivos.revocar("admin", id_dispositivo) is False
    assert len(dispositivos.dispositivos_de("jorge")) == 1


def test_una_cuenta_normal_vincula_su_reloj_y_solo_ve_los_suyos(monkeypatch):
    """El reloj ya no es solo del super admin: cualquiera lo vincula desde Ajustes > Reloj."""
    from fastapi.testclient import TestClient

    from backend import acceso, supabase_sesion
    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    ana = acceso.Usuario("sb-ana-reloj", "Ana", "usuario")
    monkeypatch.setattr(supabase_sesion, "entrar", lambda t: ana if t == "ana.jwt.firma" else None)
    monkeypatch.setattr(supabase_sesion, "revalidar", lambda u: u)
    monkeypatch.setattr(dispositivos, "_usuario_para", lambda uid: ana if uid == ana.id else None)
    cliente = TestClient(app)
    ana_h = {"Authorization": "Bearer ana.jwt.firma"}

    dispositivos.generar_codigo("otro-usuario")
    dispositivos.vincular(dispositivos.generar_codigo("otro-usuario")["codigo"], "Reloj ajeno")

    r = cliente.post("/api/dispositivos/codigo", headers=ana_h)
    assert r.status_code == 200
    vinculo = dispositivos.vincular(r.json()["codigo"], "Reloj de Ana")
    assert vinculo is not None
    lista = cliente.get("/api/dispositivos", headers=ana_h).json()["dispositivos"]
    assert [d["nombre"] for d in lista] == ["Reloj de Ana"]


# --------------------------------------------------------------------------
# Reloj y lentes de cada persona (2026-12-10): tipo, rutas que abre y gasto
# --------------------------------------------------------------------------

def _cliente_con_aparato(monkeypatch, tipo="reloj"):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    org = cuentas.crear_organizacion("Acme", "Lucas", "lucas@acme.com", "una-clave-larga")
    _, token = dispositivos.vincular(dispositivos.generar_codigo(org.id, tipo)["codigo"])
    return TestClient(app), {"Authorization": f"Bearer {token}"}, org


def _consumo_de(usuario_id):
    from backend import basedatos

    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute(
            "SELECT modo, modelo, usuario_id, organizacion_id, dispositivo, costo FROM consumo "
            "WHERE usuario_id = ? ORDER BY id", (usuario_id,))]


def test_el_codigo_dice_que_se_vincula_y_el_aparato_queda_con_ese_tipo():
    info = dispositivos.generar_codigo("jorge", "lentes")
    assert info["tipo"] == "lentes"
    dispositivos.vincular(info["codigo"])
    dispositivos.vincular(dispositivos.generar_codigo("jorge")["codigo"], "Galaxy Watch")
    lista = dispositivos.dispositivos_de("jorge")
    assert [(d["nombre"], d["tipo"]) for d in lista] == [("Lentes", "lentes"), ("Galaxy Watch", "reloj")]


def test_no_se_vincula_un_tipo_desconocido():
    import pytest

    with pytest.raises(ValueError):
        dispositivos.generar_codigo("jorge", "tostadora")


def test_un_reloj_de_antes_sin_tipo_sigue_siendo_reloj():
    from backend import basedatos

    _, token = dispositivos.vincular(dispositivos.generar_codigo("jorge")["codigo"])
    with basedatos.conexion() as con:
        con.execute("UPDATE dispositivos SET tipo = NULL")
    assert dispositivos.dispositivos_de("jorge")[0]["tipo"] == "reloj"


def test_el_aparato_sabe_de_quien_es(monkeypatch):
    cliente, h, org = _cliente_con_aparato(monkeypatch, "lentes")
    r = cliente.get("/api/dispositivos/yo", headers=h)
    assert r.status_code == 200
    assert r.json()["tipo"] == "lentes" and r.json()["nombre"] == "Lentes"
    assert r.json()["persona"] == "Lucas"


def test_el_token_del_aparato_solo_abre_lo_de_hablar(monkeypatch):
    cliente, h, _ = _cliente_con_aparato(monkeypatch)
    assert cliente.get("/api/integraciones", headers=h).status_code == 403
    assert cliente.post("/api/dispositivos/codigo", headers=h).status_code == 403   # no vincula otros
    assert cliente.get("/api/dispositivos", headers=h).status_code == 403
    assert cliente.get("/api/voz/config", headers=h).status_code == 200


def test_pedir_codigo_de_lentes_desde_la_app_y_rechazar_otro_tipo(monkeypatch):
    from fastapi.testclient import TestClient

    from backend import acceso, supabase_sesion
    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    ana = acceso.Usuario("sb-ana-lentes", "Ana", "usuario")
    monkeypatch.setattr(supabase_sesion, "entrar", lambda t: ana if t == "ana.jwt.firma" else None)
    monkeypatch.setattr(supabase_sesion, "revalidar", lambda u: u)
    cliente = TestClient(app)
    h = {"Authorization": "Bearer ana.jwt.firma"}
    r = cliente.post("/api/dispositivos/codigo", headers=h, json={"tipo": "lentes"})
    assert r.status_code == 200 and r.json()["tipo"] == "lentes"
    assert cliente.post("/api/dispositivos/codigo", headers=h, json={"tipo": "tostadora"}).status_code == 400
    assert cliente.post("/api/dispositivos/codigo", headers=h).json()["tipo"] == "reloj"   # la web de antes


def test_el_gasto_de_voz_del_reloj_es_de_su_dueno_y_su_organizacion(monkeypatch):
    cliente, h, org = _cliente_con_aparato(monkeypatch)
    uso = {"input_tokens": 100, "output_tokens": 50,
           "input_token_details": {"text_tokens": 20, "audio_tokens": 80},
           "output_token_details": {"text_tokens": 10, "audio_tokens": 40}}
    assert cliente.post("/api/consumo/voz", headers=h, json={"uso": uso}).status_code == 200
    filas = _consumo_de(org.id)
    assert len(filas) == 1
    assert filas[0]["organizacion_id"] == org.organizacion_id
    assert filas[0]["dispositivo"] == "reloj"
    assert filas[0]["costo"] > 0


def test_el_reloj_pide_voz_y_se_anota_a_su_dueno(monkeypatch):
    from backend import cerebro, sala_voz

    cliente, h, org = _cliente_con_aparato(monkeypatch)
    monkeypatch.setattr(cerebro, "clave_openai", lambda: "sk-prueba")
    pedidos = []

    def sintetizar(texto, voz, clave, instrucciones=""):
        pedidos.append((texto, voz))
        return b"ID3mp3", {"input_tokens": 12, "output_tokens": 300, "total_tokens": 312}

    monkeypatch.setattr(sala_voz, "sintetizar", sintetizar)
    r = cliente.post("/api/voz/hablar", headers=h, json={"texto": "  Hola,   Lucas. "})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content == b"ID3mp3"
    assert pedidos == [("Hola, Lucas.", "marin")]
    fila = _consumo_de(org.id)[0]
    assert (fila["modo"], fila["dispositivo"], fila["organizacion_id"]) == ("tts", "reloj", org.organizacion_id)
    assert fila["costo"] > 0

    assert cliente.post("/api/voz/hablar", headers=h, json={"texto": ""}).status_code == 400
    assert cliente.post("/api/voz/hablar", headers=h, json={"texto": "a" * 601}).status_code == 400


def test_el_aparato_se_desvincula_solo_y_su_token_deja_de_valer(monkeypatch):
    cliente, h, org = _cliente_con_aparato(monkeypatch)
    assert len(dispositivos.dispositivos_de(org.id)) == 1
    r = cliente.delete("/api/dispositivos/yo", headers=h)
    assert r.status_code == 200 and r.json()["borrado"] is True
    assert dispositivos.dispositivos_de(org.id) == []
    assert cliente.get("/api/dispositivos/yo", headers=h).status_code == 401


# --------------------------------------------------------------------------
# Medidor de reloj y lentes (2026-12-17): ultimo contacto y quien desvinculo
# --------------------------------------------------------------------------

def _hace(minutos):
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) - timedelta(minutes=minutos)).isoformat()


def _poner_ultimo_uso(minutos):
    from backend import basedatos

    with basedatos.conexion() as con:
        con.execute("UPDATE dispositivos SET ultimo_uso = ?", (_hace(minutos),))


def test_el_ultimo_contacto_se_anota_como_mucho_cada_minuto(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_JORGE", "la-de-jorge")
    _, token = dispositivos.vincular(dispositivos.generar_codigo("jorge")["codigo"], "Reloj")
    (d,) = dispositivos.dispositivos_de("jorge")
    assert d["ultimo_uso"] and d["minutos"] == 0 and d["conectado"]   # al vincular ya hubo contacto

    _poner_ultimo_uso(0.5)   # hace 30 s: no se vuelve a escribir
    antes = dispositivos.dispositivos_de("jorge")[0]["ultimo_uso"]
    assert dispositivos.usuario_de_token(token)
    assert dispositivos.dispositivos_de("jorge")[0]["ultimo_uso"] == antes

    _poner_ultimo_uso(25)    # hace 25 min: sin contacto; un pedido lo pone al dia
    (d,) = dispositivos.dispositivos_de("jorge")
    assert d["minutos"] == 25 and not d["conectado"]
    assert dispositivos.usuario_de_token(token)
    (d,) = dispositivos.dispositivos_de("jorge")
    assert d["minutos"] == 0 and d["conectado"]


def test_el_historial_dice_quien_desvinculo():
    dispositivos.vincular(dispositivos.generar_codigo("jorge")["codigo"], "Reloj de Jorge")
    dispositivos.vincular(dispositivos.generar_codigo("jorge", "lentes")["codigo"])
    reloj, lentes = dispositivos.dispositivos_de("jorge")
    assert dispositivos.revocar("jorge", reloj["id"], origen="aparato")
    assert dispositivos.revocar("jorge", lentes["id"], origen="cuentas", actor="sb-ed")
    assert not dispositivos.revocar("jorge", lentes["id"])   # ya no estaba: no se anota otra vez
    h = dispositivos.historial("jorge")
    assert [(e["accion"], e["origen"], e["nombre"]) for e in h] == [
        ("desvinculado", "cuentas", "Lentes"), ("desvinculado", "aparato", "Reloj de Jorge"),
        ("vinculado", "aparato", "Lentes"), ("vinculado", "aparato", "Reloj de Jorge")]
    assert h[0]["actor"] == "sb-ed" and h[0]["tipo"] == "lentes"
    assert dispositivos.historial("otro") == []
    assert len(dispositivos.historiales(limite=2)["jorge"]) == 2


def test_el_reloj_se_desvincula_solo_y_queda_anotado(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    web = TestClient(app)
    web.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    codigo = web.post("/api/dispositivos/codigo", json={"tipo": "reloj"}).json()["codigo"]
    token = TestClient(app).post("/api/dispositivos/vincular", json={"codigo": codigo, "nombre": "Reloj"}).json()["token"]
    reloj = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    assert reloj.delete("/api/dispositivos/yo").json() == {"borrado": True}
    datos = web.get("/api/dispositivos").json()
    assert datos["dispositivos"] == []
    assert [(e["accion"], e["origen"]) for e in datos["historial"]] == [("desvinculado", "aparato"), ("vinculado", "aparato")]
