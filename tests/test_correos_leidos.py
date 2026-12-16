"""Leido / no leido de los correos dentro de Jarvis (correos_leidos.py, correos_sin_leer.py,
las rutas de /api/apps/correo y las herramientas de correo). Gmail y Outlook de mentira."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend import (al_dia, apps_correo, apps_correo_outlook as aco, basedatos, correos_leidos, correos_sin_leer,
                     gmail, herramientas, integraciones)
from backend.main import app
from tests.test_apps_correo_outlook import CONV, CONV2, corto, graph, mensaje, por_zernio  # noqa: F401 - fixtures

AHORA = int(time.time() * 1000)


# --------------------------------------------------------------------------
# Lo guardado y la regla
# --------------------------------------------------------------------------

def test_marcar_y_leer_las_marcas():
    v0 = correos_leidos.version("u1")
    assert correos_leidos.marcar("u1", "gmail", "h1", ["m1", "m2"], True) == 2
    assert correos_leidos.version("u1") != v0
    marcas = correos_leidos.marcas("u1", "gmail", ["m1", "m2", "m3"])
    assert set(marcas) == {"m1", "m2"} and marcas["m1"][0] is True
    correos_leidos.marcar("u1", "gmail", "h1", ["m2"], False)
    assert correos_leidos.marcas("u1", "gmail", ["m2"])["m2"][0] is False
    assert correos_leidos.hilos_sin_leer("u1", "gmail") == ["h1"]
    assert correos_leidos.leer_marcados("u1", "gmail", ["h1"]) == 1
    assert correos_leidos.hilos_sin_leer("u1", "gmail") == []


def test_cada_persona_tiene_lo_suyo():
    correos_leidos.marcar("u1", "gmail", "h1", ["m1"], True)
    assert correos_leidos.marcas("u2", "gmail", ["m1"]) == {}
    assert correos_leidos.marcas("u1", "outlook", ["m1"]) == {}   # y cada buzon, lo suyo
    assert correos_leidos.version("u2") == "0.0"


def test_buzon_desconocido():
    with pytest.raises(ValueError):
        correos_leidos.marcar("u1", "yahoo", "h1", ["m1"], True)


def test_la_regla():
    viejo = AHORA - 30 * correos_leidos.DIA_MS
    # sin marca: el proveedor; sin proveedor: lo reciente sin leer
    assert correos_leidos.no_leido(True, viejo, None) is True
    assert correos_leidos.no_leido(False, AHORA, None) is False
    assert correos_leidos.no_leido(None, AHORA, None) is True
    assert correos_leidos.no_leido(None, viejo, None) is False
    # con marca de Jarvis, gana la marca
    assert correos_leidos.no_leido(True, AHORA, (True, AHORA)) is False
    assert correos_leidos.no_leido(False, AHORA, (False, AHORA)) is True
    # marca del hilo entero (Zernio): solo vale para lo que habia cuando se marco
    assert correos_leidos.no_leido(True, AHORA - 5000, (True, AHORA), de_hilo=True) is False
    assert correos_leidos.no_leido(True, AHORA + 5000, (True, AHORA), de_hilo=True) is True


def test_aplicar_quita_lo_interno_y_respeta_la_marca():
    filas = [{"id": "h1", "no_leido": True, "_mensajes": [{"id": "h1", "no_leido": False, "fecha": 1},
                                                          {"id": "m2", "no_leido": True, "fecha": 2}]},
             {"id": "h2", "no_leido": False}]
    correos_leidos.marcar("u1", "gmail", "h1", ["h1", "m2"], True)
    salida = correos_leidos.aplicar("u1", "gmail", filas)
    assert salida[0]["no_leido"] is False and "_mensajes" not in salida[0]
    assert salida[1] == {"id": "h2", "no_leido": False}


def test_podar_borra_lo_viejo():
    correos_leidos.marcar("u1", "gmail", "h1", ["m1"], True)
    with basedatos.conexion() as con:
        con.execute("INSERT INTO correos_leidos VALUES ('u1', 'gmail', 'viejo', 'h0', 1, ?)",
                    (AHORA - (correos_leidos.RETENCION_DIAS + 1) * correos_leidos.DIA_MS,))
    assert correos_leidos.podar() == 1
    assert set(correos_leidos.marcas("u1", "gmail", ["m1", "viejo"])) == {"m1"}


# --------------------------------------------------------------------------
# Gmail de mentira
# --------------------------------------------------------------------------

def _m(id_, hilo, etiquetas, fecha, de="Luis <luis@x.com>"):
    return {"id": id_, "threadId": hilo, "labelIds": list(etiquetas), "internalDate": str(fecha), "snippet": "hola",
            "payload": {"headers": [{"name": "From", "value": de}, {"name": "Subject", "value": f"Asunto {hilo}"},
                                    {"name": "To", "value": "yo@gmail.com"}]}}


@pytest.fixture
def buzon_gmail(monkeypatch):
    """h1: dos correos sin leer (segun Gmail). h2: leido. Todo en Recibidos."""
    hilos = {"h1": [_m("h1", "h1", ["INBOX", "UNREAD"], AHORA - 3000), _m("m12", "h1", ["INBOX", "UNREAD"], AHORA - 2000)],
             "h2": [_m("h2", "h2", ["INBOX"], AHORA - 1000)]}
    estado = {"hilos": hilos, "modificados": [], "lote": [], "puede": False, "falla": False}
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_ID", "id")
    monkeypatch.setenv("GOOGLE_JARVIS_CLIENT_SECRET", "secreto")
    monkeypatch.setattr(gmail, "token_de_acceso", lambda r: "tok")
    monkeypatch.setattr(gmail, "puede_modificar", lambda r: estado["puede"])
    monkeypatch.setattr(gmail, "hilos", lambda t, e, q, p, cuantos=50: (
        sorted(hilos, key=lambda h: -int(hilos[h][-1]["internalDate"])), None))
    monkeypatch.setattr(gmail, "hilo_completo", lambda t, i, solo_cabeceras=False: {"id": i, "messages": hilos[i]})

    def ids(t, etiquetas, consulta="", tope=500):
        todos = sorted((m for lista in hilos.values() for m in lista), key=lambda m: -int(m["internalDate"]))
        return [(m["id"], m["threadId"]) for m in todos if set(etiquetas) <= set(m["labelIds"])][:tope]

    monkeypatch.setattr(gmail, "mensajes_ids", ids)
    def modificar_hilos(t, i, agregar=(), quitar=()):
        if estado["falla"]:
            raise gmail.ErrorGmail("Gmail respondio 500")
        estado["modificados"].append((list(i), list(agregar), list(quitar)))

    def modificar_mensajes(t, i, agregar=(), quitar=()):
        """batchModify de mentira: cambia de verdad las etiquetas de estos correos de prueba."""
        if estado["falla"]:
            raise gmail.ErrorGmail("Gmail respondio 500")
        estado["lote"].append((sorted(i), list(agregar), list(quitar)))
        for m in (m for lista in hilos.values() for m in lista if m["id"] in i):
            m["labelIds"] = [e for e in m["labelIds"] if e not in quitar] + [e for e in agregar if e not in m["labelIds"]]

    monkeypatch.setattr(gmail, "modificar_hilos", modificar_hilos)
    monkeypatch.setattr(gmail, "modificar_mensajes", modificar_mensajes)
    monkeypatch.setattr(gmail, "cambios", lambda t, desde: {"historyId": desde, "hilos": []})
    monkeypatch.setattr(gmail, "perfil", lambda t: {"email": "yo@gmail.com", "historyId": "9"})
    monkeypatch.setattr(apps_correo, "mensaje_para_ver", lambda t, m: {
        "id": m["id"], "no_leido": "UNREAD" in m["labelIds"], "fecha": int(m["internalDate"])})
    # para las herramientas (correo.py)
    todos = lambda: {m["id"]: m for lista in hilos.values() for m in lista}  # noqa: E731
    monkeypatch.setattr(gmail, "mensaje", lambda t, i: todos()[i])
    monkeypatch.setattr(gmail, "hilo", lambda t, h: [gmail.resumen_de(m) for m in hilos[h]])
    correos_sin_leer._contadores.clear()
    return estado


def _entrar(monkeypatch, clave="la-del-admin"):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_PASSWORD_ANA", "la-de-ana")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    c.post("/acceso", data={"clave": clave}, follow_redirects=False)
    return c


@pytest.fixture
def cliente(buzon_gmail, monkeypatch):
    integraciones.guardar_gmail("admin", "yo@gmail.com", "refresh-1", "100")
    return _entrar(monkeypatch)


API = "/api/apps/correo"


def _lista(c, extra=""):
    return {h["id"]: h for h in c.get(f"{API}/hilos?etiqueta=INBOX{extra}").json()["hilos"]}


def test_la_lista_trae_lo_de_gmail_sin_lo_interno(cliente):
    filas = _lista(cliente)
    assert filas["h1"]["no_leido"] is True and filas["h2"]["no_leido"] is False
    assert all("_mensajes" not in f for f in filas.values())


def test_abrir_sin_permiso_lo_deja_leido_en_jarvis(cliente, buzon_gmail):
    hilo = cliente.get(f"{API}/hilos/h1").json()
    assert [m["no_leido"] for m in hilo["mensajes"]] == [True, True]   # como estaban al abrirlo
    assert buzon_gmail["modificados"] == []                            # Gmail no se toca
    assert _lista(cliente)["h1"]["no_leido"] is False


def test_una_respuesta_nueva_lo_vuelve_a_no_leido(cliente, buzon_gmail):
    cliente.get(f"{API}/hilos/h1")
    buzon_gmail["hilos"]["h1"].append(_m("m13", "h1", ["INBOX", "UNREAD"], int(time.time() * 1000) + 60000))
    assert _lista(cliente)["h1"]["no_leido"] is True


def test_marcar_sin_permiso_de_ordenar_queda_en_jarvis(cliente, buzon_gmail):
    r = cliente.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "no_leido"})
    assert r.status_code == 200 and r.json() == {"ok": True, "solo_jarvis": True, "no_sincronizados": 0}
    assert _lista(cliente)["h2"]["no_leido"] is True
    cliente.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "leido"})
    assert _lista(cliente)["h2"]["no_leido"] is False
    assert buzon_gmail["modificados"] == []


def test_con_permiso_tambien_cambia_gmail_como_antes(cliente, buzon_gmail):
    buzon_gmail["puede"] = True
    r = cliente.post(f"{API}/acciones", json={"ids": ["h1"], "accion": "leido"})
    assert r.json() == {"ok": True, "solo_jarvis": False, "no_sincronizados": 0}
    assert buzon_gmail["modificados"] == [(["h1"], [], ["UNREAD"])]
    assert _lista(cliente)["h1"]["no_leido"] is False


def test_contador_filtro_y_marcar_todo(cliente):
    assert cliente.get(f"{API}/no-leidos").json() == {"buzones": {"gmail": 1}}
    cliente.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "no_leido"})   # Gmail dice leido
    assert cliente.get(f"{API}/no-leidos").json() == {"buzones": {"gmail": 2}}
    assert set(_lista(cliente, "&no_leidos=1")) == {"h1", "h2"}
    cliente.get(f"{API}/hilos/h1")
    assert set(_lista(cliente, "&no_leidos=1")) == {"h2"}
    assert cliente.get(f"{API}/no-leidos").json() == {"buzones": {"gmail": 1}}
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX", "visibles": ["h2"]}).json()
    assert r["ok"] and "h2" in r["hilos"]
    assert cliente.get(f"{API}/no-leidos").json() == {"buzones": {"gmail": 0}}
    assert _lista(cliente, "&no_leidos=1") == {}
    assert cliente.get("/api/apps/resumen").json()["correo"] == 0   # el globo de la pestaña


def test_marcar_todo_tambien_lo_que_gmail_dice_sin_leer(cliente):
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX"}).json()
    assert r["hilos"] == ["h1"] and r["cuantos"] == 1
    assert _lista(cliente)["h1"]["no_leido"] is False


def test_archivar_olvida_el_no_leido(cliente, buzon_gmail):
    buzon_gmail["puede"] = True
    cliente.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "no_leido"})
    assert correos_leidos.hilos_sin_leer("admin", "gmail") == ["h2"]
    cliente.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "archivar"})
    assert correos_leidos.hilos_sin_leer("admin", "gmail") == []


def test_cambios_avisa_lo_marcado_en_otro_aparato(cliente):
    marcas = cliente.get(f"{API}/estado").json()["marcas"]
    assert cliente.get(f"{API}/cambios?desde=9&marcas={marcas}").json()["hay"] is False
    correos_leidos.marcar("admin", "gmail", "h2", ["h2"], False)   # p. ej. desde el chat
    r = cliente.get(f"{API}/cambios?desde=9&marcas={marcas}").json()
    assert r["hay"] is True and r["marcas"] != marcas


def test_cada_persona_ve_y_cambia_solo_lo_suyo(cliente, monkeypatch):
    integraciones.guardar_gmail("ana", "ana@gmail.com", "refresh-2", "100")
    ana = _entrar(monkeypatch, "la-de-ana")
    ana.get(f"{API}/hilos/h1")
    ana.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "no_leido"})
    assert _lista(ana)["h1"]["no_leido"] is False and _lista(ana)["h2"]["no_leido"] is True
    assert _lista(cliente)["h1"]["no_leido"] is True and _lista(cliente)["h2"]["no_leido"] is False
    assert cliente.get(f"{API}/no-leidos").json() == {"buzones": {"gmail": 1}}
    assert ana.get(f"{API}/no-leidos").json() == {"buzones": {"gmail": 1}}
    assert correos_leidos.version("admin") == "0.0"


def test_sin_sesion_no_hay_nada(buzon_gmail, monkeypatch):
    monkeypatch.setenv("JARVIS_PASSWORD", "la-del-admin")
    monkeypatch.setenv("JARVIS_CLAVE_SECRETA", "clave-de-pruebas-larga")
    c = TestClient(app)
    assert c.get(f"{API}/no-leidos", follow_redirects=False).status_code in (302, 303, 307, 401)


# --------------------------------------------------------------------------
# Herramientas (chat y voz)
# --------------------------------------------------------------------------

@pytest.fixture
def con_herramientas(buzon_gmail):
    integraciones.guardar_gmail("u1", "yo@gmail.com", "refresh-1", "100")
    return lambda nombre, **args: herramientas.ejecutar(nombre, json.dumps(args), "u1")


def test_herramientas_disponibles(con_herramientas):
    nombres = {e["name"] for e in herramientas.esquemas()}
    assert {"correos_sin_leer", "marcar_correo", "leer_correo"} <= nombres


def test_que_no_he_leido_leer_y_marcar(con_herramientas):
    texto = con_herramientas("correos_sin_leer")
    assert "Asunto h1" in texto and "id m12" in texto and "Asunto h2" not in texto
    con_herramientas("leer_correo", id="m12")   # leerlo en voz alta lo deja leido
    assert "No tienes correos sin leer" in con_herramientas("correos_sin_leer")
    assert "no leido" in con_herramientas("marcar_correo", id="h2", como="no_leido")
    assert "Asunto h2" in con_herramientas("correos_sin_leer")
    assert "1 conversacion" in con_herramientas("marcar_correo", id="todos")
    assert "No tienes correos sin leer" in con_herramientas("correos_sin_leer")
    assert "Dime si" in con_herramientas("marcar_correo", id="h2", como="quizas")
    assert "dime cual" in con_herramientas("marcar_correo", id="todos", como="no_leido")


def test_herramientas_solo_tocan_a_quien_habla(con_herramientas):
    integraciones.guardar_gmail("u2", "otro@gmail.com", "refresh-2", "100")
    con_herramientas("leer_correo", id="m12")
    assert "Asunto h1" in herramientas.ejecutar("correos_sin_leer", "{}", "u2")


def test_al_dia_no_repite_lo_que_ya_leyo_en_jarvis(buzon_gmail, monkeypatch):
    integraciones.guardar_gmail("u1", "yo@gmail.com", "refresh-1", "100")
    monkeypatch.setattr(gmail, "buscar", lambda t, q, n: [gmail.resumen_de(buzon_gmail["hilos"]["h1"][1])])
    from datetime import datetime, timezone
    assert [c["hilo"] for c in al_dia._correos("u1", datetime.now(timezone.utc), [])] == ["h1"]
    correos_leidos.marcar("u1", "gmail", "h1", ["h1", "m12"], True)
    assert al_dia._correos("u1", datetime.now(timezone.utc), []) == []


# --------------------------------------------------------------------------
# Outlook (Graph y Zernio)
# --------------------------------------------------------------------------

def test_outlook_graph_lista_marca_y_cuenta_sin_tocar_outlook(graph):
    graph["scope"] = "Mail.Read Mail.Send User.Read"   # sin permiso de ordenar
    graph["lista"] = [mensaje("m1", CONV, leido=False)]
    graph["conv"][CONV] = [mensaje("m1", CONV, leido=False), mensaje("m2", CONV, carpeta="F-SENT")]
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is True
    assert correos_sin_leer.contar("u1", "outlook") == 1
    assert correos_sin_leer.marcar_hilos("u1", "outlook", [corto()], True) == 1
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is False
    assert correos_sin_leer.contar("u1", "outlook") == 0
    assert correos_sin_leer.lista("u1", "outlook", "INBOX", "", "")[0] == []
    assert not graph["hechos"]("PATCH")


def test_outlook_dejar_sin_leer_algo_que_outlook_dice_leido(graph):
    graph["lista"] = []                                   # nada sin leer segun Outlook
    graph["conv"][CONV] = [mensaje("m1", CONV), mensaje("m2", CONV, carpeta="F-SENT")]
    correos_sin_leer.marcar_hilos("u1", "outlook", [corto()], False)
    assert correos_sin_leer.contar("u1", "outlook") == 1   # esta en Recibidos (F-IN)
    filas, _ = correos_sin_leer.lista("u1", "outlook", "INBOX", "", "")
    assert [f["id"] for f in filas] == [corto()]


def test_zernio_marca_del_hilo_entero(por_zernio):
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is True
    correos_leidos.marcar("u1", "outlook", "zt1", [], True)
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is False
    por_zernio["hilos"][0]["latestMessageReceivedAt"] = "2999-01-01T00:00:00Z"   # entro algo despues
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is True


def test_zernio_sin_dato_lo_reciente_empieza_sin_leer(por_zernio):
    del por_zernio["hilos"][0]["unreadCount"]
    por_zernio["hilos"][0]["latestMessageReceivedAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    assert correos_sin_leer.contar("u1", "outlook") == 1
    correos_sin_leer._contadores.clear()
    por_zernio["hilos"][0]["latestMessageReceivedAt"] = "2020-01-01T00:00:00Z"
    assert correos_sin_leer.contar("u1", "outlook") == 0


def test_ruta_outlook_marcar_sin_permiso(graph, monkeypatch):
    graph["scope"] = "Mail.Read Mail.Send User.Read"
    graph["conv"][CONV] = [mensaje("m1", CONV, leido=False)]
    integraciones.guardar_outlook_microsoft("admin", "ana@contoso.com", "rt0")
    c = _entrar(monkeypatch)
    r = c.post(f"{API}/acciones?buzon=outlook", json={"ids": [corto(usuario="admin")], "accion": "leido"})
    assert r.status_code == 200 and r.json()["solo_jarvis"] is True and not graph["hechos"]("PATCH")
    assert correos_leidos.marcas("admin", "outlook", ["m1"])["m1"][0] is True


# --------------------------------------------------------------------------
# Pasarlo tambien a Gmail / Outlook (correos_proveedor.py). Todo de mentira.
# --------------------------------------------------------------------------

def _sin_leer_en_gmail(buzon_gmail):
    return sorted(m["id"] for lista in buzon_gmail["hilos"].values() for m in lista if "UNREAD" in m["labelIds"])


def test_si_gmail_falla_la_marca_de_jarvis_queda(cliente, buzon_gmail):
    buzon_gmail["puede"], buzon_gmail["falla"] = True, True
    r = cliente.post(f"{API}/acciones", json={"ids": ["h1"], "accion": "leido"})
    assert r.status_code == 200 and r.json() == {"ok": True, "solo_jarvis": False, "no_sincronizados": 1}
    assert _lista(cliente)["h1"]["no_leido"] is False


def test_marcar_todo_con_permiso_pasa_a_gmail_en_lote_y_deshacer_lo_vuelve(cliente, buzon_gmail):
    buzon_gmail["puede"] = True
    cliente.post(f"{API}/acciones", json={"ids": ["h2"], "accion": "no_leido"})   # sin leer solo en Jarvis
    buzon_gmail["modificados"].clear()
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX", "visibles": ["h1", "h2"]}).json()
    assert r["cuantos"] == 2 and r["clave"] and r["quedan"] is False
    assert r["proveedor"] == {"sincronizados": 2, "fallidos": 0, "sin_permiso": False, "quedan": 0}
    assert buzon_gmail["lote"] == [(["h1", "m12"], [], ["UNREAD"])]   # un solo pedido, los dos correos
    assert buzon_gmail["modificados"] == []                           # nada hilo por hilo
    assert _sin_leer_en_gmail(buzon_gmail) == []
    assert set(_lista(cliente, "&no_leidos=1")) == set()

    d = cliente.post(f"{API}/leer-todo/deshacer", json={"clave": r["clave"]}).json()
    assert d["ok"] and set(d["hilos"]) >= {"h1", "h2"} and d["proveedor"]["sincronizados"] == 2
    assert buzon_gmail["lote"][1] == (["h1", "m12"], ["UNREAD"], [])
    assert _sin_leer_en_gmail(buzon_gmail) == ["h1", "m12"]
    assert set(_lista(cliente, "&no_leidos=1")) == {"h1", "h2"}       # h2 vuelve a su marca de Jarvis
    assert _sin_leer_en_gmail(buzon_gmail) == ["h1", "m12"]           # h2 nunca se toco en Gmail


def test_marcar_todo_sin_permiso_no_toca_gmail(cliente, buzon_gmail):
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX"}).json()
    assert r["cuantos"] == 1 and r["proveedor"]["sin_permiso"] is True
    assert buzon_gmail["lote"] == [] and buzon_gmail["modificados"] == []
    assert _lista(cliente)["h1"]["no_leido"] is False
    d = cliente.post(f"{API}/leer-todo/deshacer", json={"clave": r["clave"]}).json()
    assert d["ok"] and buzon_gmail["lote"] == []
    assert _lista(cliente)["h1"]["no_leido"] is True


def test_marcar_todo_si_gmail_falla_queda_en_jarvis_y_lo_cuenta(cliente, buzon_gmail):
    buzon_gmail["puede"], buzon_gmail["falla"] = True, True
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX"})
    assert r.status_code == 200
    assert r.json()["proveedor"] == {"sincronizados": 0, "fallidos": 2, "sin_permiso": False, "quedan": 0}
    assert _lista(cliente)["h1"]["no_leido"] is False
    buzon_gmail["falla"] = False
    cliente.post(f"{API}/leer-todo/deshacer", json={"clave": r.json()["clave"]})
    assert buzon_gmail["lote"] == []   # no se pasa a Gmail lo que nunca llego alla


def test_deshacer_solo_quien_lo_hizo_y_una_vez(cliente, buzon_gmail, monkeypatch):
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX"}).json()
    integraciones.guardar_gmail("ana", "ana@gmail.com", "refresh-2", "100")
    ana = _entrar(monkeypatch, "la-de-ana")
    assert ana.post(f"{API}/leer-todo/deshacer", json={"clave": r["clave"]}).status_code == 410
    assert cliente.post(f"{API}/leer-todo/deshacer", json={"clave": r["clave"]}).status_code == 200
    assert cliente.post(f"{API}/leer-todo/deshacer", json={"clave": r["clave"]}).status_code == 410
    assert cliente.post(f"{API}/leer-todo/deshacer", json={"clave": "inventada"}).status_code == 410


def test_deshacer_vence(cliente, buzon_gmail, monkeypatch):
    r = cliente.post(f"{API}/leer-todo", json={"etiqueta": "INBOX"}).json()
    monkeypatch.setattr(correos_sin_leer, "VIDA_DESHACER", -1)
    assert cliente.post(f"{API}/leer-todo/deshacer", json={"clave": r["clave"]}).status_code == 410


def test_tope_por_vez(monkeypatch):
    from backend import correos_proveedor
    llamadas = []
    monkeypatch.setattr(correos_proveedor, "_token_gmail", lambda u: "tok")
    monkeypatch.setattr(gmail, "modificar_mensajes", lambda t, ids, agregar=(), quitar=(): llamadas.append(list(ids)))
    r = correos_proveedor.mensajes("u1", "gmail", [f"m{i}" for i in range(650)] + ["m0"], True)
    assert len(llamadas) == 1 and len(llamadas[0]) == correos_proveedor.MAX_SINCRONIZAR
    assert r["sincronizados"] == 500 and r["quedan"] == 150


def test_batch_modify_de_a_mil(monkeypatch):
    pedidos = []
    monkeypatch.setattr(gmail, "_api", lambda metodo, ruta, token, **kw: pedidos.append((metodo, ruta, kw["json"])))
    gmail.modificar_mensajes("tok", [f"m{i}" for i in range(2500)], quitar=["UNREAD"])
    assert [(m, r, len(j["ids"])) for m, r, j in pedidos] == [("POST", "/messages/batchModify", 1000)] * 2 + \
        [("POST", "/messages/batchModify", 500)]
    assert pedidos[0][2]["removeLabelIds"] == ["UNREAD"] and pedidos[0][2]["addLabelIds"] == []


# --- herramientas (chat y voz) con permiso ---

def test_herramientas_con_permiso_tambien_cambian_gmail(con_herramientas, buzon_gmail):
    buzon_gmail["puede"] = True
    con_herramientas("leer_correo", id="m12")
    assert buzon_gmail["modificados"] == [(["h1"], [], ["UNREAD"])]
    texto = con_herramientas("marcar_correo", id="h2", como="no_leido")
    assert "Gmail" in texto and buzon_gmail["modificados"][-1] == (["h2"], ["UNREAD"], [])
    texto = con_herramientas("marcar_correo", id="todos")
    assert "Tambien quedo asi en Gmail" in texto
    assert buzon_gmail["lote"] and buzon_gmail["lote"][-1][2] == ["UNREAD"]


def test_herramientas_sin_permiso_solo_jarvis(con_herramientas, buzon_gmail):
    con_herramientas("leer_correo", id="m12")
    texto = con_herramientas("marcar_correo", id="h2", como="no_leido")
    assert "sigue igual" in texto
    assert buzon_gmail["modificados"] == [] and buzon_gmail["lote"] == []


def test_leer_algo_ya_leido_no_llama_a_gmail(con_herramientas, buzon_gmail):
    buzon_gmail["puede"] = True
    con_herramientas("leer_correo", id="h2")   # Gmail ya lo tiene leido
    assert buzon_gmail["modificados"] == []


# --- Outlook ---

def _con_batch(graph, monkeypatch, fallan=(), caido=False):
    """Agrega $batch al Graph de mentira: anota cada lote y contesta por pedido."""
    import httpx
    from backend import microsoft
    previo = microsoft._http()
    graph["lotes"] = []

    def responder(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/$batch"):
            pedidos = json.loads(r.content)["requests"]
            graph["lotes"].append(pedidos)
            if caido:
                return httpx.Response(503, json={"error": {"message": "caido"}})
            return httpx.Response(200, json={"responses": [
                {"id": p["id"], "status": 404 if p["url"].rsplit("/", 1)[1] in fallan else 200} for p in pedidos]})
        return previo.send(r)

    cliente = httpx.Client(transport=httpx.MockTransport(responder))
    monkeypatch.setattr(microsoft, "_http", lambda: cliente)


def test_graph_batch_de_a_veinte(graph, monkeypatch):
    from backend import microsoft
    _con_batch(graph, monkeypatch, fallan={"m7", "m33"})
    fallidos = microsoft.leidos_en_lote("at", [f"m{i}" for i in range(45)], True)
    assert sorted(len(l) for l in graph["lotes"]) == [5, 20, 20]
    assert all(p["method"] == "PATCH" and p["body"] == {"isRead": True} for l in graph["lotes"] for p in l)
    assert sorted(fallidos) == ["m33", "m7"]


def test_graph_batch_caido_cuenta_todo_el_lote(graph, monkeypatch):
    from backend import microsoft
    _con_batch(graph, monkeypatch, caido=True)
    assert len(microsoft.leidos_en_lote("at", [f"m{i}" for i in range(25)], False)) == 25


def test_outlook_graph_marcar_todo_y_deshacer(graph, monkeypatch):
    _con_batch(graph, monkeypatch)
    graph["lista"] = [mensaje("m1", CONV, leido=False)]
    graph["conv"][CONV] = [mensaje("m1", CONV, leido=False)]
    integraciones.guardar_outlook_microsoft("admin", "ana@contoso.com", "rt0")
    c = _entrar(monkeypatch)
    r = c.post(f"{API}/leer-todo?buzon=outlook", json={"etiqueta": "INBOX"}).json()
    assert r["cuantos"] == 1 and r["proveedor"]["sincronizados"] == 1
    assert [(p["url"], p["body"]) for p in graph["lotes"][0]] == [("/me/messages/m1", {"isRead": True})]
    d = c.post(f"{API}/leer-todo/deshacer?buzon=outlook", json={"clave": r["clave"]}).json()
    assert d["ok"] and [(p["url"], p["body"]) for p in graph["lotes"][1]] == [("/me/messages/m1", {"isRead": False})]


def test_outlook_graph_marcar_un_hilo_con_permiso(graph, monkeypatch):
    graph["conv"][CONV] = [mensaje("m1", CONV, leido=False)]
    integraciones.guardar_outlook_microsoft("admin", "ana@contoso.com", "rt0")
    c = _entrar(monkeypatch)
    r = c.post(f"{API}/acciones?buzon=outlook", json={"ids": [corto(usuario="admin")], "accion": "leido"})
    assert r.json() == {"ok": True, "solo_jarvis": False, "no_sincronizados": 0}
    assert graph["hechos"]("PATCH")   # el mismo camino de antes en la pestaña


def test_zernio_marcar_todo_queda_solo_en_jarvis(por_zernio):
    hecho = correos_sin_leer.leer_todo("u1", "outlook", "INBOX", "", [])
    assert hecho["hilos"] == ["zt1"] and hecho["proveedor"]["sincronizados"] == 0
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is False
    correos_sin_leer.deshacer_leer_todo("u1", hecho["clave"])
    filas, _ = aco.hilos("u1", "INBOX", "", "")
    assert correos_leidos.aplicar("u1", "outlook", filas)[0]["no_leido"] is True
