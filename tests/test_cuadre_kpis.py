"""Alerta diaria del cuadre Power BI contra KPIS: compara, avisa solo si algo no cuadra (o no se
pudo revisar), una vez por dia, a quien se suscribio; los ajustes solo los cambia un admin."""

from datetime import date, datetime

import pytest

from backend import basedatos, cuadre_kpis, dispositivos, herramientas, powerbi

HOY = date(2026, 12, 22)
AHORA = datetime(2026, 12, 22, 10, 5, tzinfo=powerbi.RD)


@pytest.fixture
def datos(monkeypatch):
    """Power BI y KPIS simulados con las cifras reales del 21-dic (cuadran al peso)."""
    d = {
        "kpis_ultima_venta": "2026-12-21", "pbi_ultima_venta": date(2026, 12, 21),
        "kpis_ventas": {"facturado": 198894065.16, "cobrado": 191092997.45},
        "pbi_ventas": {"[f]": 198894065.16, "[c]": 191092997.45},
        "kpis_bal": {"cxc": 483833953.35, "cxp": 469208025.87, "inv": 1282513396.53},
        "pbi_bal": {"[cxc]": 483833953, "[cxp]": 469208026, "[inv]": 1282513396},
        "sync": {"Fecha": "2026-12-22 09:52:44.860", "Comentarios": "OK"},
        "refresco": "actualizado hoy a las 08:54", "error": None, "dax": [], "sql": [],
    }

    def kpis(sql, **p):
        d["sql"].append((sql, p))
        if d["error"]:
            raise RuntimeError(d["error"])
        if sql == cuadre_kpis.SQL_SINCRONIZACION:
            return d["sync"]
        if sql == cuadre_kpis.SQL_ULTIMA_VENTA:
            return {"d": d["kpis_ultima_venta"]}
        if sql == cuadre_kpis.SQL_VENTAS:
            return d["kpis_ventas"]
        if sql == cuadre_kpis.SQL_ULTIMO_BALANCE:
            return {"d": str(p["hasta"])}
        return d["kpis_bal"]

    def dax(cual, consulta):
        d["dax"].append(consulta)
        return [d["pbi_ventas"] if '"f"' in consulta else d["pbi_bal"]]

    monkeypatch.setattr(cuadre_kpis, "_kpis", kpis)
    monkeypatch.setattr(powerbi, "dax", dax)
    monkeypatch.setattr(powerbi, "_ultimo_dia", lambda *a, **k: d["pbi_ultima_venta"])
    monkeypatch.setattr(powerbi, "actualizado", lambda cual: d["refresco"])
    monkeypatch.setattr(powerbi, "configurado", lambda: True)
    monkeypatch.setattr(dispositivos, "usuario_para", lambda uid: object() if uid != "u-se-fue" else None)
    return d


def _entregas(usuario_id="u1"):
    with basedatos.conexion() as con:
        return [dict(f) for f in con.execute(
            "SELECT * FROM entregas WHERE usuario_id = ? AND tipo = ? ORDER BY creado", (usuario_id, cuadre_kpis.TIPO))]


def test_todo_cuadra_no_avisa_pero_queda_guardado(datos):
    cuadre_kpis.suscribir("u1")
    r = cuadre_kpis.correr(HOY, AHORA)
    assert r["problemas"] == [] and r["corte"] == "2026-12-21"
    assert [f["ok"] for f in r["filas"]] == [True] * 5
    assert _entregas() == []
    assert cuadre_kpis.ultimo()["dia"] == "2026-12-22"
    # El mes va del 1 al ultimo dia cerrado, en las dos fuentes.
    ventas = [p for s, p in datos["sql"] if s == cuadre_kpis.SQL_VENTAS][0]
    assert (str(ventas["desde"]), str(ventas["hasta"])) == ("2026-12-01", "2026-12-21")
    assert "DATE(2026,12,1)" in datos["dax"][0] and "DATE(2026,12,21)" in datos["dax"][0]


def test_con_avisar_si_cuadra_tambien_avisa(datos):
    cuadre_kpis.suscribir("u1")
    cuadre_kpis.guardar_ajustes(avisar_si_cuadra=True)
    cuadre_kpis.correr(HOY, AHORA)
    [e] = _entregas()
    assert e["titulo"] == "KPIs: Power BI y KPIS cuadran" and not e["urgente"]
    assert "198,89 M" in e["texto"]


def test_power_bi_atrasado_avisa_y_compara_hasta_su_ultimo_dia(datos):
    cuadre_kpis.suscribir("u1")
    datos["pbi_ultima_venta"] = date(2026, 12, 19)
    datos["refresco"] = "actualizado ayer a las 18:00 (el refresco de hoy a las 08:30 fallo)"
    r = cuadre_kpis.correr(HOY, AHORA)
    assert r["corte"] == "2026-12-19"
    [e] = _entregas()
    assert e["titulo"] == "KPIs: Power BI se quedo atras" and e["urgente"]
    assert "hasta 19-12-2026" in e["texto"] and "21-12-2026" in e["texto"] and "fallo" in e["texto"]


def test_un_monto_que_no_cuadra(datos):
    cuadre_kpis.suscribir("u1")
    datos["pbi_bal"] = {**datos["pbi_bal"], "[cxc]": 431110000}
    r = cuadre_kpis.correr(HOY, AHORA)
    malos = [f["que"] for f in r["filas"] if not f["ok"]]
    assert malos == ["CxC al 21-12-2026"]
    [e] = _entregas()
    assert e["titulo"] == "KPIs: Power BI y KPIS no cuadran"
    assert "431,11 M" in e["texto"] and "483,83 M" in e["texto"] and "(10,9 % de diferencia)" in e["texto"]


def test_la_tolerancia_decide(datos):
    datos["pbi_ventas"] = {"[f]": 198894065.16 * 1.004, "[c]": 191092997.45}   # 0,4 %
    assert cuadre_kpis.comparar(HOY, AHORA, tolerancia=0.5)["problemas"] == []
    assert len(cuadre_kpis.comparar(HOY, AHORA, tolerancia=0.3)["problemas"]) == 1


def test_kpis_sin_sincronizar(datos):
    datos["sync"] = {"Fecha": "2026-12-21 23:51:00", "Comentarios": "OK"}
    r = cuadre_kpis.comparar(HOY, AHORA)
    assert any("KPIS no se sincroniza desde el 21-12-2026 a las 23:51" in p for p in r["problemas"])
    # A las 7 de la manana todavia no toca sincronizar: no es aviso.
    temprano = datetime(2026, 12, 22, 7, 0, tzinfo=powerbi.RD)
    assert cuadre_kpis.comparar(HOY, temprano)["problemas"] == []
    datos["sync"] = {"Fecha": "2026-12-22 09:52:00", "Comentarios": "Timeout en Hist_VentasVendedor"}
    assert any("no dijo OK" in p for p in cuadre_kpis.comparar(HOY, AHORA)["problemas"])


def test_si_no_se_pudo_revisar_tambien_avisa(datos):
    cuadre_kpis.suscribir("u1")
    datos["error"] = "KPIS no contesto"
    r = cuadre_kpis.correr(HOY, AHORA)
    assert r["error"] == "KPIS no contesto"
    [e] = _entregas()
    assert e["titulo"] == "KPIs: no pude revisar el cuadre" and "KPIS no contesto" in e["texto"]


def test_una_vez_por_dia_a_su_hora_y_solo_con_suscritos(datos):
    antes = datetime(2026, 12, 22, 9, 59, tzinfo=powerbi.RD)
    assert cuadre_kpis.toca(AHORA) is False   # nadie suscrito
    cuadre_kpis.suscribir("u1")
    assert cuadre_kpis.toca(antes) is False
    assert cuadre_kpis.una_vuelta(AHORA) is True
    assert cuadre_kpis.una_vuelta(AHORA) is False   # ya se reviso hoy
    assert cuadre_kpis.toca(datetime(2026, 12, 23, 10, 0, tzinfo=powerbi.RD)) is True
    cuadre_kpis.guardar_ajustes(activo=False)
    assert cuadre_kpis.toca(datetime(2026, 12, 23, 10, 0, tzinfo=powerbi.RD)) is False


def test_no_avisa_dos_veces_el_mismo_dia_ni_a_quien_ya_no_tiene_acceso(datos):
    cuadre_kpis.suscribir("u1")
    cuadre_kpis.suscribir("u-se-fue")
    datos["pbi_ventas"] = {"[f]": 1.0, "[c]": 1.0}
    cuadre_kpis.correr(HOY, AHORA)
    cuadre_kpis.correr(HOY, AHORA)
    assert len(_entregas()) == 1
    assert _entregas("u-se-fue") == []


def test_herramienta_suscribirse_y_ver(datos):
    h = herramientas.REGISTRO["alerta_cuadre_kpis"]
    assert h["necesita_usuario"] and "usuario" not in h["esquema"]["parameters"]["properties"]
    assert "te aviso cada dia a las 10:00" in cuadre_kpis.manejar("suscribirme", "", "u1")
    estado = cuadre_kpis.manejar("ver", "", "u1")
    assert "encendida" in estado and "Estas suscrito" in estado and "suscritos: 1" in estado
    assert "cuadran" in cuadre_kpis.manejar("revisar_ahora", "", "u1")
    assert _entregas() == []   # revisar_ahora contesta en el chat, no manda avisos
    assert "ya no te llega" in cuadre_kpis.manejar("desuscribirme", "", "u1")
    assert cuadre_kpis.manejar("otra", "", "u1").startswith("Error: accion desconocida")


def test_solo_un_admin_cambia_los_ajustes(datos, monkeypatch):
    from backend import claves_propias

    assert "solo un administrador" in cuadre_kpis.manejar("hora", "8:30", "u1")
    monkeypatch.setattr(claves_propias, "es_superadmin", lambda uid: uid == "u-admin")
    assert "a las 08:30" in cuadre_kpis.manejar("hora", "8:30", "u-admin")
    assert "tolerancia 1,0 %" in cuadre_kpis.manejar("tolerancia", "1,0 %", "u-admin")
    assert "avisa tambien cuando cuadra" in cuadre_kpis.manejar("avisar_si_cuadra", "si", "u-admin")
    assert "apagada" in cuadre_kpis.manejar("apagar", "", "u-admin")
    assert cuadre_kpis.manejar("hora", "25:00", "u-admin").startswith("Error: La hora")
    assert cuadre_kpis.manejar("tolerancia", "50", "u-admin").startswith("Error: La tolerancia va")
    assert cuadre_kpis.manejar("avisar_si_cuadra", "quizas", "u-admin").startswith("Error:")


def test_sin_power_bi_la_herramienta_no_aparece(monkeypatch):
    assert not powerbi.configurado()
    assert herramientas.REGISTRO["alerta_cuadre_kpis"]["disponible"]() is False
    assert cuadre_kpis.una_vuelta(AHORA) is False
