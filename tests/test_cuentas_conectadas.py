"""Jarvis sabe que cuentas tiene conectadas quien habla (y solo las suyas)."""

import pytest

from backend import acceso, basedatos, cerebro, correo, gmail, integraciones, outlook


@pytest.fixture
def con_apps(monkeypatch):
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "y")
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    monkeypatch.setattr(gmail, "_permisos", {})       # lo que sabe de Google, limpio en cada prueba
    monkeypatch.setattr(gmail, "_cache_tokens", {})
    # Ed: Gmail de Google Workspace, Outlook con direccion @gmail.com y WhatsApp.
    integraciones.guardar_gmail("ed", "ed@nebo.com", "r-ed", "1")
    with basedatos.conexion() as con:
        con.execute("INSERT INTO google_calendario (usuario_id, concedido) VALUES ('ed', 'hoy')")
    integraciones.guardar_outlook("ed", "acc-ed", "ed.personal@gmail.com")
    integraciones.guardar_whatsapp("ed", "wa-ed", "+1 809-555-1234")
    # Otra persona, con sus propias cuentas: nunca deben salir en lo de Ed.
    integraciones.guardar_gmail("ana", "ana@otra.com", "r-ana", "1")
    integraciones.guardar_outlook_microsoft("ana", "ana@contoso.com", "rm-ana")


def _usuario(uid="ed", nombre="Ed"):
    return acceso.Usuario(uid, nombre, "usuario")


def test_lista_las_cuentas_con_su_direccion(con_apps):
    cuentas = {c["app"]: c for c in integraciones.cuentas_conectadas("ed")}
    assert cuentas["gmail"]["cuenta"] == "ed@nebo.com"
    assert "calendario" in cuentas["gmail"]["partes"]
    assert cuentas["outlook"]["cuenta"] == "ed.personal@gmail.com"
    assert cuentas["outlook"]["partes"] == ["correo", "calendario"]   # por Zernio
    assert cuentas["whatsapp"]["cuenta"] == "+1 809-555-1234"


def test_solo_las_de_quien_habla(con_apps):
    texto = " ".join(c["cuenta"] for c in integraciones.cuentas_conectadas("ana"))
    assert "ana@otra.com" in texto and "ana@contoso.com" in texto
    assert "ed@nebo.com" not in texto and "ed.personal" not in texto
    ed = " ".join(c["cuenta"] for c in integraciones.cuentas_conectadas("ed"))
    assert "ana@" not in ed
    # Outlook con la app propia: solo el correo.
    outlook_ana = [c for c in integraciones.cuentas_conectadas("ana") if c["app"] == "outlook"][0]
    assert outlook_ana["partes"] == ["correo"]


def test_solo_las_conectadas(con_apps):
    integraciones.marcar_desconectado("ed", "Google retiro el acceso")
    integraciones.marcar_desconectado("ed", "se cerro la sesion", app="whatsapp")
    apps = [c["app"] for c in integraciones.cuentas_conectadas("ed")]
    assert apps == ["outlook"]
    texto = integraciones.cuentas_para_prompt("ed", "Ed")
    assert "ed@nebo.com" not in texto and "WhatsApp:" not in texto


def test_partes_de_google_solo_si_ya_se_saben(con_apps):
    nombres = [c for c in integraciones.cuentas_conectadas("ed") if c["app"] == "gmail"][0]["partes"]
    assert "Drive" not in nombres   # sin llamar a Google no se sabe: no se inventa
    gmail._guardar_en_cache("r-ed", "acceso", 3600, f"{gmail.LEER} {gmail.ENVIAR} {gmail.DRIVE} {gmail.TAREAS}")
    nombres = [c for c in integraciones.cuentas_conectadas("ed") if c["app"] == "gmail"][0]["partes"]
    assert "Drive" in nombres and "tareas" in nombres and "contactos" not in nombres


def test_no_llama_a_google_ni_a_microsoft(con_apps, monkeypatch):
    def prohibido(*a, **k):
        raise AssertionError("no debe salir a la red")

    monkeypatch.setattr(gmail, "token_de_acceso", prohibido)
    monkeypatch.setattr(gmail, "partes_concedidas", prohibido)
    monkeypatch.setattr(outlook, "token", prohibido)
    assert integraciones.cuentas_para_prompt("ed", "Ed")


def test_sin_direccion_conocida_no_la_inventa(monkeypatch):
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    integraciones.guardar_outlook("ed", "acc-1", "acc-1")   # Zernio sin username: solo el id
    texto = integraciones.cuentas_para_prompt("ed", "Ed")
    assert "acc-1" not in texto and "no tengo la direccion" in texto


def test_esta_en_las_instrucciones_de_texto_y_de_voz(con_apps):
    texto = cerebro.instrucciones(_usuario())
    assert "Cuentas conectadas de Ed" in texto
    assert "ed@nebo.com" in texto and "ed.personal@gmail.com" in texto and "809-555-1234" in texto
    assert "ana@" not in texto
    voz = cerebro.configuracion_de_sesion(_usuario())["instructions"]
    assert "ed@nebo.com" in voz and "ed.personal@gmail.com" in voz and "ana@" not in voz
    otra = cerebro.instrucciones(_usuario("ana", "Ana"))
    assert "ana@otra.com" in otra and "ed@nebo.com" not in otra


def test_sin_cuentas_lo_dice_y_sin_integraciones_no_dice_nada(monkeypatch):
    assert "Cuentas conectadas" not in cerebro.instrucciones(_usuario("nadie", "Luis"))
    monkeypatch.setenv("ZERNIO_API_KEY", "z")
    assert "ninguna" in cerebro.instrucciones(_usuario("nadie", "Luis"))


def test_si_la_base_falla_las_instrucciones_salen_igual(con_apps, monkeypatch):
    def falla(*a):
        raise RuntimeError("base caida")

    monkeypatch.setattr(integraciones, "cuentas_conectadas", falla)
    texto = cerebro.instrucciones(_usuario())
    assert "Cuentas conectadas" not in texto and "Eres" in texto


@pytest.fixture
def envios(con_apps, monkeypatch):
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "t")
    enviados = {"gmail": [], "outlook": []}
    monkeypatch.setattr(gmail, "enviar", lambda *a: enviados["gmail"].append(a) or "nuevo")
    monkeypatch.setattr(outlook, "enviar", lambda *a: enviados["outlook"].append(a))
    correo._borradores.clear()
    return enviados


def test_desde_mi_outlook_a_mi_gmail(envios):
    """El caso de Ed: 'enviame un correo de prueba desde mi outlook a mi gmail'."""
    texto = correo.preparar("ed", "mi gmail", "Prueba", "Hola", desde="mi outlook")
    assert "desde ed.personal@gmail.com para ed@nebo.com" in texto
    correo.confirmar("ed")
    ((usuario, para, *_),) = envios["outlook"]
    assert usuario == "ed" and para == ["ed@nebo.com"] and envios["gmail"] == []


def test_desde_por_direccion_manda_la_direccion_no_el_dominio(envios):
    # El Outlook de Ed es @gmail.com: elegirlo por su direccion debe ir por Outlook.
    texto = correo.preparar("ed", "c@jh.com", "Hola", "x", desde="ed.personal@gmail.com")
    assert "desde ed.personal@gmail.com" in texto
    texto = correo.preparar("ed", "mi outlook", "Hola", "x", desde="ed@nebo.com")
    assert "desde ed@nebo.com para ed.personal@gmail.com" in texto


def test_mi_gmail_de_otro_no_se_resuelve(envios):
    # 'mi gmail' de alguien sin Gmail no toma la direccion de nadie mas.
    integraciones.guardar_outlook("luis", "acc-luis", "luis@contoso.com")
    with pytest.raises(correo.ErrorCorreo, match="no es una direccion"):
        correo.preparar("luis", "mi gmail", "Hola", "x")
