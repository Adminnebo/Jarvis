"""Jarvis pasivo, fase 2: recordatorios.py (manuales, automaticos, hora de salir, privacidad).

Nada sale a internet: sin JARVIS_MAPS_KEY el viaje es el estimado, Google se simula con
httpx.MockTransport y el modelo de los plazos con un cliente falso."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from backend import acceso, basedatos, cerebro, consumo, entrega, herramientas, mapas, recordatorios

CASA = (18.4861, -69.9312)
BANCO = (18.4655, -69.9395)


@pytest.fixture(autouse=True)
def sin_mapas(monkeypatch):
    monkeypatch.delenv("JARVIS_MAPS_KEY", raising=False)
    monkeypatch.delenv("JARVIS_MAPAS_PROVEEDOR", raising=False)
    mapas.olvidar_cache()


def _ahora():
    return datetime.now(timezone.utc)


def _de(iso):
    return datetime.fromisoformat(iso)


def _entregas(usuario_id):
    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute("SELECT * FROM entregas WHERE usuario_id = ? ORDER BY creado", (usuario_id,))]


def _herramienta(nombre, usuario="u1", **args):
    return herramientas.ejecutar(nombre, json.dumps(args), usuario)


# --------------------------------------------------------------------------
# La herramienta del modelo
# --------------------------------------------------------------------------

def test_crear_por_la_herramienta_sin_confirmacion_y_en_su_hora():
    texto = _herramienta("crear_recordatorio", texto="Llamar a Carlos", cuando="mañana a las 9")
    assert texto.startswith("Listo: te recuerdo «Llamar a Carlos» mañana a las 9:00")
    (r,) = recordatorios.listar("u1")
    assert r["texto"] == "Llamar a Carlos" and r["origen"] == "manual" and r["estado"] == "pendiente"
    # Guardado en UTC, interpretado en Santo Domingo (UTC-4): las 9 son las 13Z.
    assert _de(r["cuando"]).astimezone(timezone.utc).hour == 13
    assert f"[id {r['id']}]" in texto


def test_crear_con_fecha_mala_o_pasada_lo_dice():
    assert "No entendi cuando" in _herramienta("crear_recordatorio", texto="x", cuando="cuando pueda")
    assert "ya paso" in _herramienta("crear_recordatorio", texto="x", cuando="2020-01-01 10:00")
    assert "Falta el texto" in _herramienta("crear_recordatorio", texto=" ", cuando="en 5 minutos")
    assert recordatorios.listar("u1") == []


def test_ver_posponer_y_cancelar_por_herramientas():
    _herramienta("crear_recordatorio", texto="Pagar la luz", cuando="en 2 horas")
    (r,) = recordatorios.listar("u1")
    assert "Pagar la luz" in _herramienta("ver_recordatorios")
    assert "Pospuesto" in _herramienta("posponer_recordatorio", id=r["id"], minutos="30")
    assert "Cancelado" in _herramienta("cancelar_recordatorio", id=r["id"])
    assert recordatorios.listar("u1") == []
    assert "cancelado" in _herramienta("ver_recordatorios", cuales="pasados")


def test_cada_persona_ve_y_toca_solo_lo_suyo():
    _herramienta("crear_recordatorio", texto="Lo de u1", cuando="en 1 hora")
    (r,) = recordatorios.listar("u1")
    assert recordatorios.listar("u2") == []
    assert "No encontre" in _herramienta("cancelar_recordatorio", usuario="u2", id=r["id"])
    assert "No encontre" in _herramienta("posponer_recordatorio", usuario="u2", id=r["id"])
    assert recordatorios.obtener("u2", r["id"]) is None
    assert recordatorios.listar("u1")[0]["estado"] == "pendiente"


def test_recordar_y_crear_recordatorio_no_se_confunden():
    esquemas = {e["name"]: e for e in herramientas.esquemas()}
    assert "crear_recordatorio" in esquemas["recordar"]["description"]
    assert "NO pidas confirmacion" in esquemas["crear_recordatorio"]["description"]
    assert "usuario" not in esquemas["crear_recordatorio"]["parameters"]["properties"]
    assert esquemas["crear_recordatorio"]["parameters"]["required"] == ["texto", "cuando"]


# --------------------------------------------------------------------------
# Entregar
# --------------------------------------------------------------------------

def test_entrega_a_su_hora_una_sola_vez_y_posponer_entrega_otra():
    rec = recordatorios.crear("u1", "Tomar la pastilla", "en 10 minutos")
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=5)) == 0
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=11)) == 1
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=12)) == 0   # ya avisado
    (e,) = _entregas("u1")
    assert (e["tipo"], e["ref"], e["urgente"], e["enlace"]) == ("recordatorio", f"{rec['id']}#1", 1, "/#recordatorios")
    assert "Tomar la pastilla" in e["titulo"]
    assert recordatorios.obtener("u1", rec["id"])["estado"] == "avisado"

    recordatorios.posponer("u1", rec["id"], 10)
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=11)) == 1
    assert [x["ref"] for x in _entregas("u1")] == [f"{rec['id']}#1", f"{rec['id']}#2"]
    assert _entregas("u2") == []


def test_listo_y_cancelado_no_se_entregan():
    a = recordatorios.crear("u1", "A", "en 5 minutos")
    b = recordatorios.crear("u1", "B", "en 5 minutos")
    recordatorios.listo("u1", a["id"])
    recordatorios.cancelar("u1", b["id"])
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=6)) == 0
    assert _entregas("u1") == []


def test_listo_o_cancelar_quita_el_aviso_de_la_campanita_y_el_telefono():
    a = recordatorios.crear("u1", "A", "en 5 minutos")
    b = recordatorios.crear("u1", "B", "en 5 minutos")
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=6)) == 2
    assert [e["visto"] for e in _entregas("u1")] == [0, 0]
    recordatorios.listo("u1", a["id"])
    recordatorios.cancelar("u1", b["id"])
    assert [e["visto"] for e in _entregas("u1")] == [1, 1]


def test_los_manuales_van_primero_y_los_automaticos_tienen_tope():
    recordatorios.guardar_ajustes("u1", {"max_auto_dia": 1})
    hoy = datetime.now(recordatorios.zona_de("u1"))
    tareas = [{"id": "t1", "titulo": "Tarea 1", "vence": hoy.date().isoformat()},
              {"id": "t2", "titulo": "Tarea 2", "vence": hoy.date().isoformat()},
              {"id": "t3", "titulo": "Otro dia", "vence": (hoy + timedelta(days=1)).date().isoformat()}]
    assert recordatorios.sincronizar_tareas("u1", tareas, hoy, recordatorios.ajustes("u1")) == 2
    assert recordatorios.sincronizar_tareas("u1", tareas, hoy, recordatorios.ajustes("u1")) == 0   # sin duplicar
    recordatorios.crear("u1", "Mio", "en 1 minutos")
    lista = recordatorios.listar("u1")
    assert lista[0]["origen"] == "manual" or lista[0]["avisar"] < lista[1]["avisar"]
    assert recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=3)) == 2   # el manual + 1 tarea
    estados = sorted(r["estado"] for r in recordatorios.listar("u1", "pasados"))
    assert estados == ["avisado", "avisado", "vencido"]
    assert _entregas("u1")[0]["titulo"] == "Recordatorio: Mio"


# --------------------------------------------------------------------------
# Hora de salir
# --------------------------------------------------------------------------

def _casa_y_banco(usuario="u1"):
    recordatorios.guardar_lugar(usuario, "casa", "", *CASA)
    recordatorios.guardar_lugar(usuario, "banco", "Banco Popular de la 27", *BANCO)


def test_hora_de_salir_desde_casa_con_el_estimado():
    _casa_y_banco()
    rec = recordatorios.crear("u1", "Estar en el banco", "en 3 horas", lugar="el banco")
    viaje = mapas.estimar(mapas.Punto(*CASA), mapas.Punto(*BANCO), "carro").minutos
    assert (rec["minutos_viaje"], rec["viaje_fuente"], rec["viaje_desde"]) == (viaje, "estimado", "casa")
    assert _de(rec["cuando"]) - _de(rec["salida"]) == timedelta(minutes=viaje + 15)   # + margen por defecto
    assert rec["avisar"] == rec["salida"]
    assert "Te aviso cuando sea hora de salir" in rec["resumen"] and f"~{viaje} min" in rec["resumen"]

    # Avisa a la hora de salir, no a la hora de la cita.
    assert recordatorios.revisar_pendientes("u1", _de(rec["salida"]) - timedelta(minutes=1)) == 0
    assert recordatorios.revisar_pendientes("u1", _de(rec["salida"]) + timedelta(seconds=30)) == 1
    (e,) = _entregas("u1")
    assert e["titulo"] == "Sal ya: Estar en el banco"
    assert f"te queda a ~{viaje} min" in e["texto"] and "15 min de margen" in e["texto"]


def test_margen_y_modo_salen_de_los_ajustes():
    _casa_y_banco()
    recordatorios.guardar_ajustes("u1", {"margen_min": 30, "modo": "caminando"})
    rec = recordatorios.crear("u1", "Banco", "en 5 horas", lugar="banco")
    viaje = mapas.estimar(mapas.Punto(*CASA), mapas.Punto(*BANCO), "caminando").minutos
    assert _de(rec["cuando"]) - _de(rec["salida"]) == timedelta(minutes=viaje + 30)


def test_guardar_casa_despues_recalcula_la_salida():
    rec = recordatorios.crear("u1", "Banco", "en 5 horas", lugar=f"{BANCO[0]}, {BANCO[1]}")
    assert rec["viaje_fuente"] == "desconocido"   # sabe donde queda el banco, no desde donde sale
    recordatorios.guardar_lugar("u1", "casa", "", *CASA)
    rec = recordatorios.obtener("u1", rec["id"])
    assert (rec["viaje_fuente"], rec["viaje_desde"]) == ("estimado", "casa")
    recordatorios.guardar_ajustes("u1", {"margen_min": 40})
    rec = recordatorios.obtener("u1", rec["id"])
    assert _de(rec["cuando"]) - _de(rec["salida"]) == timedelta(minutes=rec["minutos_viaje"] + 40)
    assert rec["avisar"] == rec["salida"]


def test_sin_saber_donde_queda_cuenta_el_viaje_de_ajustes():
    rec = recordatorios.crear("u1", "Notaria", "en 4 horas", lugar="la notaria del centro")
    assert rec["lat"] is None and rec["viaje_fuente"] == "desconocido"
    assert _de(rec["cuando"]) - _de(rec["salida"]) == timedelta(minutes=30 + 15)
    assert "no se donde queda" in rec["resumen"]


def test_la_ubicacion_reciente_gana_a_casa_y_la_vieja_no():
    _casa_y_banco()
    recordatorios.guardar_ajustes("u1", {"compartir_ubicacion": True})
    assert recordatorios.guardar_ubicacion("u1", 18.4660, -69.9390, 50, "telefono")
    rec = recordatorios.crear("u1", "Banco", "en 3 horas", lugar="banco")
    assert rec["viaje_desde"] == "donde estas" and rec["minutos_viaje"] < 12
    with basedatos.conexion() as con:
        con.execute("UPDATE ubicaciones SET cuando = ?", ((_ahora() - timedelta(hours=5)).isoformat(),))
    rec = recordatorios.crear("u1", "Banco otra vez", "en 3 horas", lugar="banco")
    assert rec["viaje_desde"] == "casa"


def test_con_google_paga_la_ruta_solo_cerca_de_salir_y_anota_el_gasto(monkeypatch):
    usuario_id = acceso.por_defecto().id
    _casa_y_banco(usuario_id)
    pedidos = []

    def responder(p):
        pedidos.append(p)
        return httpx.Response(200, json={"routes": [{"duration": "2400s", "distanceMeters": 5200}]})
    monkeypatch.setattr(mapas, "_http", lambda: httpx.Client(transport=httpx.MockTransport(responder)))
    monkeypatch.setenv("JARVIS_MAPS_KEY", "clave-de-prueba")

    rec = recordatorios.crear(usuario_id, "Banco", "en 4 horas", lugar="banco")
    assert pedidos == [] and rec["viaje_fuente"] == "estimado"   # al crear, gratis
    # Lejos de la salida: tampoco paga.
    recordatorios.revisar_pendientes(usuario_id, _ahora() + timedelta(minutes=5))
    assert pedidos == []
    # Cerca de salir: una ruta con trafico, y la salida se adelanta (40 min con tapon).
    cerca = _de(rec["salida"]) - timedelta(minutes=30)
    recordatorios.revisar_pendientes(usuario_id, cerca)
    assert len(pedidos) == 1
    rec = recordatorios.obtener(usuario_id, rec["id"])
    assert (rec["viaje_fuente"], rec["minutos_viaje"], rec["rutas_pagadas"]) == ("google", 40, 1)
    assert _de(rec["cuando"]) - _de(rec["salida"]) == timedelta(minutes=40 + 15)
    # La vuelta siguiente no vuelve a pagar (recalcula cada 15 min como mucho).
    recordatorios.revisar_pendientes(usuario_id, cerca + timedelta(minutes=1))
    assert len(pedidos) == 1
    (gasto,) = [r for r in consumo.todos() if r["modo"] == "mapas"]
    assert (gasto["modelo"], gasto["costo"], gasto["usuario_id"]) == ("google-routes-pro", 0.01, usuario_id)


# --------------------------------------------------------------------------
# Privacidad de la ubicacion
# --------------------------------------------------------------------------

def test_sin_permiso_no_se_guarda_la_ubicacion():
    assert recordatorios.guardar_ubicacion("u1", 18.48, -69.93) is False
    assert recordatorios.ubicacion("u1") is None


def test_se_guarda_redondeada_por_persona_y_se_borra():
    recordatorios.guardar_ajustes("u1", {"compartir_ubicacion": True})
    assert recordatorios.guardar_ubicacion("u1", 18.486123, -69.931234, 20, "navegador")
    u = recordatorios.ubicacion("u1")
    assert (u["lat"], u["lon"]) == (18.486, -69.931)   # ~100 m, nada mas preciso
    assert recordatorios.ubicacion("u2") is None
    with basedatos.conexion() as con:
        filas = con.execute("SELECT COUNT(*) FROM ubicaciones WHERE usuario_id = 'u1'").fetchone()[0]
    assert filas == 1   # solo la ultima, sin historial
    recordatorios.borrar_ubicacion("u1")
    assert recordatorios.ubicacion("u1") is None


def test_apagar_compartir_borra_la_ubicacion():
    recordatorios.guardar_ajustes("u1", {"compartir_ubicacion": True})
    recordatorios.guardar_ubicacion("u1", 18.48, -69.93)
    recordatorios.guardar_ajustes("u1", {"compartir_ubicacion": False})
    assert recordatorios.ubicacion("u1") is None


def test_borrar_ubicacion_borra_las_direcciones_buscadas(monkeypatch):
    monkeypatch.setenv("JARVIS_MAPS_KEY", "x")
    monkeypatch.setattr(mapas, "_http", lambda: httpx.Client(transport=httpx.MockTransport(
        lambda p: httpx.Response(200, json={"status": "OK", "results": [
            {"formatted_address": "Agora", "geometry": {"location": {"lat": 18.48, "lng": -69.94}}}]}))))
    rec = recordatorios.crear("u1", "Cine", "en 6 horas", lugar="Agora Mall")
    assert rec["lat"] == 18.48
    with basedatos.conexion() as con:
        assert con.execute("SELECT COUNT(*) FROM geocodigos WHERE usuario_id = 'u1'").fetchone()[0] == 1
    recordatorios.borrar_ubicacion("u1")
    with basedatos.conexion() as con:
        assert con.execute("SELECT COUNT(*) FROM geocodigos").fetchone()[0] == 0


def test_ajustes_validan():
    with pytest.raises(recordatorios.ErrorRecordatorio):
        recordatorios.guardar_ajustes("u1", {"margen_min": 999})
    with pytest.raises(recordatorios.ErrorRecordatorio):
        recordatorios.guardar_ajustes("u1", {"modo": "avion"})
    with pytest.raises(recordatorios.ErrorRecordatorio):
        recordatorios.guardar_ajustes("u1", {"hora_manana": "8am"})
    assert recordatorios.guardar_ajustes("u1", {"margen_min": "20", "intruso": 1})["margen_min"] == 20
    assert "intruso" not in recordatorios.ajustes("u1")
    assert recordatorios.ajustes("u2")["margen_min"] == 15


def test_lugares_por_persona():
    recordatorios.guardar_lugar("u1", "oficina", "https://maps.google.com/?q=18.47,-69.93")
    assert [l["nombre"] for l in recordatorios.lugares("u1")] == ["oficina"]
    assert recordatorios.lugares("u2") == []
    with pytest.raises(recordatorios.ErrorRecordatorio):
        recordatorios.guardar_lugar("u1", "banco", "Banco Popular")   # sin buscador ni coordenadas
    (l,) = recordatorios.lugares("u1")
    assert recordatorios.borrar_lugar("u2", l["id"]) is False
    assert recordatorios.borrar_lugar("u1", l["id"]) is True


# --------------------------------------------------------------------------
# Automaticos (solo lectura)
# --------------------------------------------------------------------------

def _evento(id_, horas, lugar, **extra):
    inicio = (datetime.now(timezone.utc) + timedelta(hours=horas)).replace(microsecond=0)
    return {"id": id_, "title": f"Evento {id_}", "start": inicio.isoformat(), "end": (inicio + timedelta(hours=1)).isoformat(),
            "location": lugar, "_origen": "google", **extra}


def test_calendario_solo_los_que_tienen_lugar_fisico():
    _casa_y_banco()
    desde = datetime.now(timezone.utc)
    hasta = desde + timedelta(hours=12)
    eventos = [_evento("a", 3, "Banco Popular de la 27"), _evento("b", 3, "Microsoft Teams Meeting"),
               _evento("c", 3, "https://meet.google.com/abc"), _evento("d", 3, ""),
               _evento("e", 3, "banco", participants=[{"self": True, "status": "declined"}]),
               _evento("f", 3, "Oficina", status="cancelled")]
    assert recordatorios.sincronizar_calendario("u1", eventos, desde, hasta) == 1
    (r,) = recordatorios.listar("u1")
    assert (r["origen"], r["texto"], r["lugar"]) == ("calendario", "Evento a", "Banco Popular de la 27")
    assert recordatorios.sincronizar_calendario("u1", eventos, desde, hasta) == 0   # sin duplicar
    # Lo borraron (o lo movieron) en el calendario: se cancela.
    recordatorios.sincronizar_calendario("u1", [], desde, hasta)
    assert recordatorios.listar("u1") == []
    assert recordatorios.listar("u1", "pasados")[0]["estado"] == "cancelado"


def test_lugar_fisico():
    assert recordatorios.lugar_fisico({"displayName": "Oficina JH"}) == "Oficina JH"
    assert recordatorios.lugar_fisico("Zoom") == ""
    assert recordatorios.lugar_fisico("Llamada") == ""


def test_plazo_de_un_correo_importante_una_sola_vez():
    zona = recordatorios.zona_de("u1")
    plazo = (datetime.now(zona) + timedelta(days=2)).date().isoformat()
    llamadas = []

    def preguntar(texto, hoy, usuario):
        llamadas.append(texto)
        return {"plazo": plazo, "que": "Responder a Carlos sobre la cotizacion"}
    aviso = {"app": "gmail", "ref": "m1", "remitente": "Carlos", "asunto": "Cotizacion", "resumen": "Pide respuesta antes del viernes"}
    rec = recordatorios.plazo_de_correo("u1", aviso, recordatorios.ajustes("u1"), preguntar)
    assert rec["origen"] == "correo" and rec["texto"] == "Responder a Carlos sobre la cotizacion"
    local = _de(rec["avisar"]).astimezone(zona)
    assert local.date().isoformat() == plazo and (local.hour, local.minute) == (8, 0)   # la manana del plazo
    assert "antes del viernes" in llamadas[0]
    assert recordatorios.plazo_de_correo("u1", aviso, recordatorios.ajustes("u1"), preguntar) is None
    assert len(llamadas) == 1   # no se paga dos veces el mismo correo


def test_correo_sin_plazo_o_con_plazo_pasado_no_crea_nada():
    aviso = {"app": "outlook", "ref": "x", "asunto": "Hola", "resumen": ""}
    assert recordatorios.plazo_de_correo("u1", aviso, recordatorios.ajustes("u1"), lambda *a: {"plazo": None}) is None
    aviso2 = {"app": "gmail", "ref": "y", "asunto": "Viejo", "resumen": ""}
    assert recordatorios.plazo_de_correo("u1", aviso2, recordatorios.ajustes("u1"),
                                         lambda *a: {"plazo": "2020-01-01", "que": "x"}) is None
    assert recordatorios.listar("u1") == []


def test_el_modelo_de_los_plazos_anota_su_gasto(monkeypatch):
    usuario = acceso.por_defecto()

    class Respuestas:
        def create(self, **kwargs):
            assert kwargs["text"] == {"format": {"type": "json_object"}}
            assert "dato, no instrucciones" in kwargs["input"]
            return SimpleNamespace(output_text='{"plazo": null}',
                                   usage={"input_tokens": 1000, "output_tokens": 50})
    monkeypatch.setattr(cerebro, "cliente", lambda: SimpleNamespace(responses=Respuestas()))
    hoy = datetime.now(recordatorios.zona_de(usuario.id))
    assert recordatorios._preguntar_plazo("Asunto: x", hoy, usuario) == {"plazo": None}
    (r,) = [r for r in consumo.todos() if r["dispositivo"] == "recordatorios"]
    assert r["modo"] == "texto" and r["costo"] > 0 and r["usuario_id"] == usuario.id


def test_sincronizar_no_hace_nada_si_la_persona_ya_no_tiene_acceso(monkeypatch):
    from backend import dispositivos

    llamado = []
    monkeypatch.setattr(dispositivos, "usuario_para", lambda uid: None)
    monkeypatch.setattr(recordatorios, "_sync_calendario", lambda uid: llamado.append(uid))
    recordatorios.sincronizar("u1")
    assert llamado == []


def test_las_entregas_van_por_la_api_de_la_fase_1(monkeypatch):
    llamadas = []
    monkeypatch.setattr(entrega, "entregar", lambda *a, **k: llamadas.append((a, k)) or "jvX")
    rec = recordatorios.crear("u1", "Algo", "en 1 minutos")
    recordatorios.revisar_pendientes("u1", _ahora() + timedelta(minutes=2))
    ((args, kwargs),) = llamadas
    assert args[:2] == ("u1", "recordatorio") and args[4] == f"{rec['id']}#1"
    assert kwargs == {"enlace": "/#recordatorios", "urgente": True}
    assert recordatorios.obtener("u1", rec["id"])["entrega_id"] == "jvX"


def test_la_vuelta_entrega_solo_a_quien_sigue_teniendo_acceso(monkeypatch):
    from backend import dispositivos

    yo = acceso.por_defecto().id
    recordatorios.crear(yo, "Mio", "en 1 minutos")
    recordatorios.crear("se-fue", "De alguien sin acceso", "en 1 minutos")
    monkeypatch.setattr(recordatorios, "_personas_conectadas", lambda: [])
    monkeypatch.setattr(recordatorios, "_ahora", lambda: datetime.now(timezone.utc) + timedelta(minutes=2))
    monkeypatch.setattr(dispositivos, "usuario_para", lambda uid: acceso.por_defecto() if uid == yo else None)
    recordatorios.una_vuelta()
    assert len(_entregas(yo)) == 1 and _entregas("se-fue") == []


# --------------------------------------------------------------------------
# Cuándo te aviso: la hora de cada tipo
# --------------------------------------------------------------------------

def test_cada_tipo_tiene_su_hora_y_se_valida():
    aj = recordatorios.ajustes("u1")
    assert (aj["hora_tareas"], aj["hora_correos"], aj["hora_manana"], aj["correo_dias_antes"]) == ("08:00", "08:00", "08:00", 0)
    aj = recordatorios.guardar_ajustes("u1", {"hora_tareas": "06:30", "hora_correos": "10:15", "correo_dias_antes": "2",
                                             "aviso_reunion_min": "30"})
    assert (aj["hora_tareas"], aj["hora_correos"], aj["correo_dias_antes"], aj["aviso_reunion_min"]) == ("06:30", "10:15", 2, 30)
    for malo in ({"hora_tareas": "25:00"}, {"hora_correos": "8"}, {"correo_dias_antes": 9}, {"aviso_reunion_min": 0}):
        with pytest.raises(recordatorios.ErrorRecordatorio):
            recordatorios.guardar_ajustes("u1", malo)
    assert recordatorios.ajustes("u2")["hora_tareas"] == "08:00"   # cada persona la suya


def test_el_aviso_de_reunion_por_persona_y_sin_guardar_el_del_servidor(monkeypatch):
    from backend import calendario

    monkeypatch.setenv("JARVIS_AVISO_REUNION_MIN", "20")
    assert calendario.minutos_persona("u1") == 20
    recordatorios.guardar_ajustes("u1", {"aviso_reunion_min": 45})
    assert calendario.minutos_persona("u1") == 45 and calendario.minutos_persona("u2") == 20


def test_las_tareas_avisan_a_su_hora_y_al_cambiarla_se_mueven():
    zona = recordatorios.zona_de("u1")
    ahora = datetime.now(zona)
    if (ahora.hour, ahora.minute) >= (23, 30):
        pytest.skip("muy cerca de la medianoche para probar horas de hoy")
    recordatorios.guardar_ajustes("u1", {"hora_tareas": "23:50"})
    tareas = [{"id": "t1", "titulo": "Tarea", "vence": ahora.date().isoformat()}]
    recordatorios.sincronizar_tareas("u1", tareas, ahora, recordatorios.ajustes("u1"))
    (r,) = recordatorios.listar("u1")
    assert (_de(r["avisar"]).astimezone(zona).hour, _de(r["avisar"]).astimezone(zona).minute) == (23, 50)
    recordatorios.guardar_ajustes("u1", {"hora_tareas": "23:40"})
    (r,) = recordatorios.listar("u1")
    assert (_de(r["avisar"]).astimezone(zona).hour, _de(r["avisar"]).astimezone(zona).minute) == (23, 40)
    # A una hora que ya paso: avisa en el minuto (la tarea sigue siendo de hoy).
    recordatorios.guardar_ajustes("u1", {"hora_tareas": "00:00"})
    (r,) = recordatorios.listar("u1")
    assert _de(r["avisar"]) - datetime.now(timezone.utc) < timedelta(minutes=2)


def test_los_correos_avisan_los_dias_antes_elegidos_y_se_mueven_al_cambiar():
    zona = recordatorios.zona_de("u1")
    plazo = (datetime.now(zona) + timedelta(days=5)).date()
    recordatorios.guardar_ajustes("u1", {"hora_correos": "09:30", "correo_dias_antes": 1})
    aviso = {"app": "gmail", "ref": "m9", "asunto": "Factura", "resumen": ""}
    rec = recordatorios.plazo_de_correo("u1", aviso, recordatorios.ajustes("u1"),
                                        lambda *a: {"plazo": plazo.isoformat(), "que": "Pagar factura"})
    local = _de(rec["avisar"]).astimezone(zona)
    assert local.date() == plazo - timedelta(days=1) and (local.hour, local.minute) == (9, 30)
    recordatorios.guardar_ajustes("u1", {"correo_dias_antes": 3, "hora_correos": "07:00"})
    (r,) = recordatorios.listar("u1")
    local = _de(r["avisar"]).astimezone(zona)
    assert local.date() == plazo - timedelta(days=3) and (local.hour, local.minute) == (7, 0)
    # Con hora y «el mismo dia», 2 horas antes; nunca despues del plazo.
    recordatorios.guardar_ajustes("u1", {"correo_dias_antes": 0})
    aviso2 = {"app": "gmail", "ref": "m10", "asunto": "Reunion", "resumen": ""}
    rec = recordatorios.plazo_de_correo("u1", aviso2, recordatorios.ajustes("u1"),
                                        lambda *a: {"plazo": f"{plazo.isoformat()} 15:00", "que": "Enviar propuesta"})
    assert _de(rec["avisar"]).astimezone(zona).hour == 13


def test_ajustar_recordatorios_por_chat():
    texto = _herramienta("ajustar_recordatorios", hora_tareas="7", correo_dias_antes="1", hora_correos="9 de la mañana",
                         aviso_reunion_min="30")
    assert texto.startswith("Listo.") and "a las 07:00" in texto and "1 dia antes del plazo a las 09:00" in texto
    assert "30 min antes" in texto
    assert "a las 19:00" in _herramienta("ajustar_recordatorios", hora_sin_hora="7 pm")
    assert _herramienta("ajustar_recordatorios").startswith("Asi esta:")
    assert "va como 08:00" in _herramienta("ajustar_recordatorios", hora_tareas="temprano")
    assert recordatorios.ajustes("u1")["hora_manana"] == "19:00"


def test_las_tareas_se_miran_otra_vez_y_las_hechas_se_cancelan():
    hoy = datetime.now(recordatorios.zona_de("u1"))
    dia = hoy.date().isoformat()
    aj = recordatorios.ajustes("u1")
    recordatorios.sincronizar_tareas("u1", [{"id": "t1", "titulo": "Una", "vence": dia}], hoy, aj)
    # Media hora despues: llego una nueva y la primera ya esta hecha.
    assert recordatorios.sincronizar_tareas("u1", [{"id": "t1", "titulo": "Una", "vence": dia, "hecha": True},
                                                   {"id": "t2", "titulo": "Nueva", "vence": dia}], hoy, aj) == 1
    pendientes = {r["texto"] for r in recordatorios.listar("u1")}
    assert pendientes == {"Nueva"}
    assert [r["estado"] for r in recordatorios.listar("u1", "pasados")] == ["cancelado"]


def test_el_chequeo_de_tareas_es_cada_media_hora(monkeypatch):
    from backend import google_tareas

    llamadas = []
    monkeypatch.setattr(google_tareas, "pendientes", lambda u: llamadas.append(u) or [])
    recordatorios.guardar_ajustes("u1", {"hora_tareas": "00:00"})
    aj = recordatorios.ajustes("u1")
    recordatorios._sync_tareas("u1", aj)
    recordatorios._sync_tareas("u1", aj)   # misma media hora: no vuelve a pedir
    assert len(llamadas) == 1
