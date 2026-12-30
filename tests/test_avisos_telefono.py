"""Notificaciones del telefono (avisos_telefono.py) y el READ que las quita."""

import asyncio
import json

from backend import avisos, avisos_telefono, basedatos, whatsapp_agenda, whatsapp_chats
from tests.test_whatsapp_evolution import conectado, evo, pendientes, upsert  # noqa: F401 - fixtures

JID = "18097778888@s.whatsapp.net"


def leido(clave, jid=JID, id_="m1", desde_mi=False, estado="READ"):
    return {"event": "messages.update", "instance": "jarvis-u1", "data": {
        "keyId": id_, "remoteJid": jid, "fromMe": desde_mi, "status": estado}}


def aviso(ref="m1", hilo=JID, remitente="Pedro (+18097778888)", usuario="u1", app="whatsapp"):
    avisos.crear(usuario, ref, hilo, remitente, "WhatsApp de Pedro", "Pedro reclama un pedido", app=app)


def test_lista_de_avisos_de_whatsapp_sin_ver():
    aviso()
    aviso(ref="otro", usuario="u2")
    (a,) = avisos_telefono.pendientes("u1")
    assert (a["jid"], a["nombre"], a["texto"]) == (JID, "Pedro", "Pedro reclama un pedido")


def test_los_correos_y_lo_demas_tambien_van_al_telefono():
    aviso(ref="c1", hilo="h1", remitente="Ana <ana@x.com>", app="gmail")
    avisos.crear("u1", "s1", None, "Outlook", "Reconecta tu Outlook", "Se perdió el acceso", tipo="sistema", app="outlook")
    lista = {a["clave"]: a for a in avisos_telefono.pendientes("u1")}
    assert set(lista) == {"gmail:c1", "outlook:s1"}
    assert (lista["gmail:c1"]["nombre"], lista["gmail:c1"]["canal"], lista["gmail:c1"]["jid"]) == ("📧 Ana", "jarvis", "")
    assert lista["outlook:s1"]["nombre"] == "⚠️ Outlook"
    avisos.marcar_visto("u1", lista["gmail:c1"]["id"])
    assert [a["clave"] for a in avisos_telefono.pendientes("u1")] == ["outlook:s1"]
    entrega.guardar_canales("u1", telefono=False)
    assert avisos_telefono.pendientes("u1") == []


def test_los_correos_de_antes_del_cambio_no_salen_de_golpe():
    aviso(ref="c1", hilo="h1", remitente="Ana <ana@x.com>", app="gmail")
    with basedatos.conexion() as con:
        con.execute("UPDATE avisos SET telefono = NULL")
    assert avisos_telefono.pendientes("u1") == []


def test_la_lista_usa_el_nombre_de_la_agenda():
    whatsapp_agenda.guardar("u1", [{"nombre": "Pedro Taller", "numero": "+1 809 777 8888"}])
    aviso()
    assert avisos_telefono.pendientes("u1")[0]["nombre"] == "Pedro Taller"


def test_leido_en_el_telefono_quita_el_aviso(conectado):
    aviso()
    assert whatsapp_chats.recibir_evolution(leido(conectado["clave"]), conectado["clave"]) == "leido"
    assert avisos_telefono.pendientes("u1") == []


def test_que_el_otro_lea_lo_mio_no_quita_nada(conectado):
    aviso()
    whatsapp_chats.recibir_evolution(leido(conectado["clave"], desde_mi=True), conectado["clave"])
    whatsapp_chats.recibir_evolution(leido(conectado["clave"], estado="DELIVERY_ACK"), conectado["clave"])
    assert len(avisos_telefono.pendientes("u1")) == 1


def test_leido_antes_de_clasificar_ya_no_se_clasifica(conectado):
    clave = conectado["clave"]
    whatsapp_chats.recibir_evolution(upsert(clave, id_="m1"), clave)
    whatsapp_chats.recibir_evolution(upsert(clave, id_="m2", texto="otra cosa"), clave)
    whatsapp_chats.recibir_evolution(leido(clave, id_="m1"), clave)
    assert [p["mensaje_id"] for p in pendientes()] == ["m2"]   # lo que llego despues sigue


def test_leer_desde_jarvis_tambien_lo_quita():
    aviso()
    assert avisos_telefono.vistos_del_chat("u1", JID) == 1
    assert avisos_telefono.vistos_del_chat("u1", "") == 0
    assert avisos_telefono.pendientes("u1") == []


def test_el_flujo_manda_la_lista_cuando_cambia():
    class Peticion:
        def __init__(self):
            self.vueltas = 0

        async def is_disconnected(self):
            self.vueltas += 1
            return self.vueltas > 4

    async def correr():
        salida = []
        async for trozo in avisos_telefono.flujo("u1", peticion, revisar=0, latido=0):
            salida.append(trozo)
            if len(salida) == 1:
                aviso()
        return salida

    peticion = Peticion()
    salida = asyncio.run(correr())
    datos = [json.loads(t[6:]) for t in salida if t.startswith("data: ")]
    assert [len(d["avisos"]) for d in datos] == [0, 1]
    assert any(t.startswith(": latido") for t in salida)


# --------------------------------------------------------------------------
# APK v15: consulta de respaldo, cuando se supo del telefono y «Probar aviso»
# --------------------------------------------------------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import entrega  # noqa: E402
from backend.main import app  # noqa: E402


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    c.post("/acceso", data={"clave": "la-del-admin"}, follow_redirects=False)
    return c


def _hace(minutos):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutos)).isoformat(timespec="seconds")


def test_contacto_sin_nada_y_con_cada_forma():
    assert avisos_telefono.contacto("u1")["ultimo"] is None
    avisos_telefono.anotar_contacto("u1", "conectado", 15)
    c = avisos_telefono.contacto("u1")
    assert c["ultimo"] == c["conectado"] and c["minutos"] == 0 and c["version"] == 15 and not c["alerta"]
    avisos_telefono.anotar_contacto("u1", "consulta")   # sin version: se queda la que habia
    c = avisos_telefono.contacto("u1")
    assert c["consulta"] and c["version"] == 15
    avisos_telefono.anotar_contacto("u1", "otra-cosa")   # no se inventa columnas
    assert set(avisos_telefono.contactos()) == {"u1"}


def test_contacto_viejo_es_alerta():
    with basedatos.conexion() as con:
        con.execute("INSERT INTO telefono_contacto (usuario_id, conectado, consulta) VALUES ('u1', ?, ?)",
                    (_hace(300), _hace(200)))
    c = avisos_telefono.contacto("u1")
    assert c["ultimo"] == c["consulta"] and 199 <= c["minutos"] <= 201 and c["alerta"]
    avisos_telefono.anotar_contacto("u1", "consulta")   # el telefono quieto 1-2 h no es alerta
    with basedatos.conexion() as con:
        con.execute("UPDATE telefono_contacto SET consulta = ? WHERE usuario_id = 'u1'", (_hace(90),))
    assert not avisos_telefono.contacto("u1")["alerta"]


def test_el_flujo_anota_en_linea_mientras_sigue_abierto():
    class Peticion:
        vueltas = 0

        async def is_disconnected(self):
            Peticion.vueltas += 1
            return Peticion.vueltas > 3

    async def correr():
        async for _ in avisos_telefono.flujo("u1", Peticion(), revisar=1, latido=100, anotar=1):
            pass

    real = asyncio.sleep

    async def sin_esperar(_):
        await real(0)

    avisos_telefono.asyncio.sleep = sin_esperar
    try:
        asyncio.run(correr())
    finally:
        avisos_telefono.asyncio.sleep = real
    assert avisos_telefono.contacto("u1")["en_linea"]


def test_consulta_de_respaldo_da_la_misma_lista_y_se_anota(cliente):
    aviso(usuario="admin")
    r = cliente.get("/api/avisos/telefono/pendientes", headers={"X-Jarvis-Movil-Version": "15"})
    assert r.status_code == 200
    (a,) = r.json()["avisos"]
    assert a["jid"] == JID
    c = cliente.get("/api/avisos/telefono/contacto").json()
    assert c["consulta"] and c["version"] == 15 and c["minutos"] == 0


def test_sin_sesion_no_hay_lista(cliente):
    for ruta in ("/api/avisos/telefono/pendientes", "/api/avisos/telefono/contacto"):
        assert TestClient(app).get(ruta, follow_redirects=False).status_code in (401, 303, 307)
    assert TestClient(app).post("/api/avisos/telefono/probar", follow_redirects=False).status_code in (401, 303, 307)


def test_probar_aviso_va_solo_al_telefono_de_quien_lo_pide(cliente):
    entrega.guardar_canales("admin", telefono=False)   # aun con el canal apagado: es para probar
    r = cliente.post("/api/avisos/telefono/probar").json()
    assert r["ok"] and r["nueva"] and r["id"].startswith(entrega.PREFIJO)
    (t,) = avisos_telefono.pendientes("admin")
    assert (t["id"], t["canal"], t["tipo"]) == (r["id"], "jarvis", entrega.TIPO_PRUEBA)
    assert avisos.listar("admin") == []          # sin campanita
    assert avisos_telefono.pendientes("u1") == []
    # dos toques seguidos: la misma
    assert cliente.post("/api/avisos/telefono/probar").json()["id"] == r["id"]
    # tocarla la quita
    assert cliente.post(f"/api/avisos/{r['id']}/visto").status_code == 200
    assert avisos_telefono.pendientes("admin") == []


def test_la_prueba_se_quita_sola_a_la_media_hora():
    id_prueba, _ = entrega.prueba_telefono("u1")
    assert len(avisos_telefono.pendientes("u1")) == 1
    with basedatos.conexion() as con:
        con.execute("UPDATE entregas SET creado = ? WHERE id = ?", (_hace(31), id_prueba))
    assert avisos_telefono.pendientes("u1") == []
    # una entrega normal de la misma hora sigue
    entrega.entregar("u1", "al_dia", "Al día", "hola", ref="r1")
    with basedatos.conexion() as con:
        con.execute("UPDATE entregas SET creado = ? WHERE tipo = 'al_dia'", (_hace(31),))
    assert len(avisos_telefono.pendientes("u1")) == 1


APARATO = "3f2b9c1e-aaaa-4bbb-8ccc-1234567890ab"


def test_el_telefono_dice_sus_permisos_y_solo_se_guarda_lo_conocido(cliente):
    datos = {"aparato": APARATO, "avisos": True, "notificaciones": True, "bateria": False, "alarmas_exactas": True,
             "conectado": True,
             "microfono": True, "canal_jarvis": True, "version": 15, "android": 36, "fabricante": "samsung",
             "modelo": "SM-S942B<script>", "imei": "123456789012345", "serial": "X", "notificaciones_extra": 1}
    r = cliente.post("/api/avisos/telefono/estado", json=datos)
    assert r.status_code == 200
    (a,) = cliente.get("/api/avisos/telefono/contacto").json()["aparatos"]
    assert {k: v for k, v in a.items() if k not in ("reportado", "minutos")} == {
        "avisos": True, "notificaciones": True, "bateria": False, "alarmas_exactas": True, "microfono": True,
        "canal_jarvis": True, "version": 15, "android": 36, "fabricante": "samsung", "modelo": "SM-S942Bscript"}
    assert a["minutos"] == 0
    # el mismo aparato otra vez: se reemplaza, no se suma
    cliente.post("/api/avisos/telefono/estado", json={**datos, "bateria": True})
    (a,) = cliente.get("/api/avisos/telefono/contacto").json()["aparatos"]
    assert a["bateria"] is True


def test_estado_con_tipos_malos_o_sin_aparato():
    assert avisos_telefono.limpiar_estado({"bateria": 1, "version": True, "android": 5000, "modelo": 7}) == {
        "modelo": "7"}
    for malo in ("", "corto", "x" * 65, "tiene espacio aqui", None):
        with pytest.raises(ValueError):
            avisos_telefono.guardar_estado("u1", malo, {})
    with pytest.raises(ValueError):
        avisos_telefono.guardar_estado("u1", APARATO, ["no", "dict"])


def test_estado_rechaza_cuerpos_raros(cliente):
    assert cliente.post("/api/avisos/telefono/estado", content=b"no es json",
                        headers={"Content-Type": "application/json"}).status_code == 400
    assert cliente.post("/api/avisos/telefono/estado", json=[1, 2]).status_code == 400
    assert cliente.post("/api/avisos/telefono/estado", json={"aparato": "x"}).status_code == 400


def test_cada_aparato_por_separado_y_solo_los_ultimos_cinco():
    for n in range(7):
        avisos_telefono.guardar_estado("u1", f"aparato-{n:04d}", {"version": 15 + n})
        with basedatos.conexion() as con:   # que se ordenen por cuando reportaron
            con.execute("UPDATE telefono_aparatos SET reportado = ? WHERE aparato = ?", (_hace(100 - n), f"aparato-{n:04d}"))
    avisos_telefono.guardar_estado("u2", APARATO, {"version": 14})
    lista = avisos_telefono.aparatos("u1")
    assert len(lista) == avisos_telefono.MAX_APARATOS
    assert lista[0]["version"] == 21   # el mas reciente primero
    assert [a["version"] for a in avisos_telefono.aparatos("u2")] == [14]


def test_diagnosticos_junta_contacto_y_aparatos():
    avisos_telefono.anotar_contacto("u1", "conectado", 13)   # app vieja: contacto sin aparatos
    avisos_telefono.guardar_estado("u2", APARATO, {"version": 15})   # aparato sin contacto todavia
    todos = avisos_telefono.diagnosticos()
    assert todos["u1"]["aparatos"] == [] and todos["u1"]["version"] == 13
    assert todos["u2"]["ultimo"] is None and todos["u2"]["aparatos"][0]["version"] == 15
    assert "u3" not in todos


# --------------------------------------------------------------------------
# Reuniones al telefono (2026-12-17): antes solo iban a la campanita
# --------------------------------------------------------------------------

def _reunion(usuario="u1", ref="reunion:e1@2026-12-17T12:30:00Z", app="outlook"):
    return avisos.crear(usuario, ref, None, "Reunión con Lucas", "https://teams.example/x",
                        "08:30 · Reunión con Lucas. Repasar el CRM.\nGrabar: https://jarvis/r/abc", tipo="reunion", app=app)


def test_la_reunion_que_empieza_va_al_telefono_sin_enlaces():
    assert _reunion()
    lista = avisos_telefono.pendientes("u1")
    assert len(lista) == 1
    r = lista[0]
    assert r["canal"] == "jarvis" and r["tipo"] == "reunion" and r["jid"] == ""
    assert r["nombre"] == "📅 Reunión con Lucas"
    assert "Repasar el CRM" in r["texto"] and "http" not in r["texto"]


def test_la_reunion_vista_o_de_otro_no_va(monkeypatch):
    _reunion(usuario="otro")
    assert avisos_telefono.pendientes("u1") == []
    _reunion()
    [r] = avisos_telefono.pendientes("u1")
    avisos.marcar_visto("u1", r["id"])
    assert avisos_telefono.pendientes("u1") == []


def test_sin_canal_del_telefono_la_reunion_no_va():
    from backend import entrega

    entrega.guardar_canales("u1", telefono=False)
    _reunion(app="gmail")
    assert avisos_telefono.pendientes("u1") == []


def test_la_reunion_sale_por_web_push(monkeypatch):
    from backend import push_web

    mandados = []
    monkeypatch.setattr(push_web, "avisar", lambda uid, carga, urgente=False: mandados.append((uid, carga, urgente)))
    assert _reunion()
    assert not _reunion()   # el mismo aviso dos veces no sale dos veces
    [(uid, carga, urgente)] = mandados
    assert uid == "u1" and urgente and carga["url"] == "/#calendario"
    assert carga["titulo"] == "📅 Reunión con Lucas" and "http" not in carga["texto"]


def test_la_reunion_vieja_no_va_al_telefono():
    _reunion()
    with basedatos.conexion() as con:
        con.execute("UPDATE avisos SET creado = '2026-01-01T00:00:00+00:00' WHERE usuario_id = 'u1'")
    assert avisos_telefono.pendientes("u1") == []


def test_los_lentes_por_el_telefono_y_cuando_se_vieron():
    avisos_telefono.guardar_estado("u1", APARATO, {"lentes_registro": "registrado", "lentes_cerca": True,
                                                   "lentes_voz": False})
    (a,) = avisos_telefono.aparatos("u1")
    assert a["lentes_registro"] == "registrado" and a["lentes_cerca"] and a["lentes_minutos"] == 0
    visto = a["lentes_visto"]
    # despues sin lentes cerca: se queda cuando se vieron
    avisos_telefono.guardar_estado("u1", APARATO, {"lentes_registro": "registrado", "lentes_cerca": False})
    (a,) = avisos_telefono.aparatos("u1")
    assert a["lentes_cerca"] is False and a["lentes_visto"] == visto
    # un valor inventado no se guarda
    avisos_telefono.guardar_estado("u1", APARATO, {"lentes_registro": "hackeado"})
    assert "lentes_registro" not in avisos_telefono.aparatos("u1")[0]
