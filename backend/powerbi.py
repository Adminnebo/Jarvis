"""Los KPI de JH tal como los calcula su Power BI.

Jarvis no rehace las formulas: le pide a Power BI que calcule sus propias medidas
(las del informe «JH ELECTROALAMBRES V9 sql server» y, para la antiguedad de saldos,
«KPI'S POR GERENCIA V1»), con la API executeQueries. Asi el numero que da Jarvis es
el mismo que la gerencia ve en pantalla.

El modelo no escribe DAX. Elige una consulta de CATALOGO y le pasa parametros
(fechas, agrupar por tienda o vendedor, filtros de texto). Cada consulta copia un
grafico del informe: la misma medida, las mismas columnas y los mismos filtros. Varias
medidas solo dan bien en ese contexto (la meta de facturacion, por ejemplo, es por
vendedor y sale igual en todas las tiendas), asi que no se dejan cruzar a voluntad.

Acceso, en este orden:
- Aplicacion de JH (service principal): JARVIS_POWERBI_CLIENT_ID + JARVIS_POWERBI_CLIENT_SECRET.
- Sesion de una cuenta de JH (jhpbi@...) vinculada una vez con `python -m backend.powerbi
  vincular` (codigo de dispositivo, pasa la verificacion en dos pasos). El refresh token se
  guarda cifrado en powerbi_sesion.json y se renueva solo; JARVIS_POWERBI_REFRESH_TOKEN lo
  siembra si el archivo no existe.

Detalle del diseno y de las medidas: Jarvis-investigaciones/KPI-jarvis-diagnostico.md y
PowerBI-medidas-V9.md (fuera del repo).
"""

import difflib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Callable

import httpx

from . import rutas, secretos

API = "https://api.powerbi.com/v1.0/myorg"
RECURSO = "https://analysis.windows.net/powerbi/api"
LOGIN = "https://login.microsoftonline.com"
# Cliente publico de Microsoft (el de Azure CLI): sirve para el codigo de dispositivo y
# para renovar la sesion sin registrar una aplicacion. La aplicacion propia de JH lo
# reemplaza en cuanto exista (JARVIS_POWERBI_CLIENT_ID).
CLIENTE_PUBLICO = "04b07795-8ddb-461a-bbee-02f9e1bf7b46"

# Espacio «JH ELECTROALAMBRES» y sus conjuntos de datos de KPI.
GRUPO_JH = "41c102f4-38d1-4190-959c-b9426f7bf114"
DATASET_KPI_JH = "be38a0c3-92a3-4aec-aed5-756fba43010f"        # JH ELECTROALAMBRES V9 sql server
DATASET_GERENCIA_JH = "c25be0b9-388b-4844-a398-7ece9ab4fca6"   # KPI'S POR GERENCIA V1
DATASET_MARCAS_JH = "4ab79b1f-3e57-492b-9bb8-331fab112adc"     # Reunión Marcas Azure
INFORMES = {"kpi": "JH ELECTROALAMBRES V9", "gerencia": "KPI'S POR GERENCIA", "marcas": "Reunión Marcas Azure"}

RD = timezone(timedelta(hours=-4))   # Republica Dominicana, sin horario de verano
MAX_FILAS = 60


class ErrorPowerBI(Exception):
    """Algo que el modelo debe leer tal cual (parametro malo, Power BI caido...)."""


# --------------------------------------------------------------------------
# Configuracion y acceso
# --------------------------------------------------------------------------

def _env(nombre: str, por_defecto: str = "") -> str:
    return os.getenv(nombre, "").strip() or por_defecto


def tenant() -> str:
    return _env("JARVIS_POWERBI_TENANT", "jhkpi.onmicrosoft.com")


def grupo() -> str:
    return _env("JARVIS_POWERBI_GRUPO", GRUPO_JH)


def dataset(cual: str) -> str:
    if cual == "gerencia":
        return _env("JARVIS_POWERBI_DATASET_GERENCIA", DATASET_GERENCIA_JH)
    if cual == "marcas":
        return _env("JARVIS_POWERBI_DATASET_MARCAS", DATASET_MARCAS_JH)
    return _env("JARVIS_POWERBI_DATASET_KPI", DATASET_KPI_JH)


def _con_aplicacion() -> bool:
    return bool(_env("JARVIS_POWERBI_CLIENT_ID") and _env("JARVIS_POWERBI_CLIENT_SECRET"))


def ARCHIVO_SESION():
    return rutas.archivo("powerbi_sesion.json")


def _leer_refresh() -> str:
    ruta = ARCHIVO_SESION()
    if ruta.exists():
        try:
            return secretos.descifrar(json.loads(ruta.read_text()).get("refresh_token", ""))
        except (OSError, ValueError):
            return ""
    return _env("JARVIS_POWERBI_REFRESH_TOKEN")


def guardar_sesion(refresh_token: str, cuenta: str = "") -> None:
    ruta = ARCHIVO_SESION()
    previa = {}
    if ruta.exists():
        try:
            previa = json.loads(ruta.read_text())
        except (OSError, ValueError):
            previa = {}
    datos = {"refresh_token": secretos.cifrar(refresh_token),
             "cuenta": cuenta or previa.get("cuenta", ""),
             "guardado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(datos))
    os.chmod(temporal, 0o600)
    temporal.replace(ruta)


def configurado() -> bool:
    """Si consultar_powerbi tiene con que entrar. Sin esto la herramienta no se ofrece."""
    if _env("JARVIS_POWERBI", "si").lower() in ("no", "0", "false", "apagado"):
        return False
    return _con_aplicacion() or bool(_leer_refresh())


_cliente = httpx.Client(timeout=60)


def _http() -> httpx.Client:
    return _cliente   # las pruebas lo reemplazan


_token: dict = {"valor": "", "vence": 0.0}
_candado = threading.Lock()


def _pedir_token() -> tuple[str, int]:
    if _con_aplicacion():
        r = _http().post(f"{LOGIN}/{tenant()}/oauth2/v2.0/token", data={
            "grant_type": "client_credentials", "client_id": _env("JARVIS_POWERBI_CLIENT_ID"),
            "client_secret": _env("JARVIS_POWERBI_CLIENT_SECRET"), "scope": RECURSO + "/.default"})
    else:
        refresh = _leer_refresh()
        if not refresh:
            raise ErrorPowerBI("Power BI no esta vinculado (falta la sesion de JH).")
        r = _http().post(f"{LOGIN}/{tenant()}/oauth2/token", data={
            "grant_type": "refresh_token", "client_id": _env("JARVIS_POWERBI_CLIENT_ID", CLIENTE_PUBLICO),
            "refresh_token": refresh, "resource": RECURSO})
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = {}
    if r.status_code != 200 or "access_token" not in cuerpo:
        codigo = cuerpo.get("error", r.status_code)
        raise ErrorPowerBI(f"Power BI no dejo entrar ({codigo}). Hay que volver a vincular la cuenta de JH.")
    if cuerpo.get("refresh_token") and not _con_aplicacion():
        guardar_sesion(cuerpo["refresh_token"])   # Microsoft lo rota: el nuevo dura mas
    return cuerpo["access_token"], int(cuerpo.get("expires_in", 3600))


def token() -> str:
    with _candado:
        if _token["valor"] and time.time() < _token["vence"] - 120:
            return _token["valor"]
        valor, dura = _pedir_token()
        _token.update(valor=valor, vence=time.time() + dura)
        return valor


def olvidar_token() -> None:
    _token.update(valor="", vence=0.0)


def _api(metodo: str, ruta: str, **kwargs) -> httpx.Response:
    for intento in (1, 2):
        r = _http().request(metodo, f"{API}/{ruta}", headers={"Authorization": "Bearer " + token()}, **kwargs)
        if r.status_code == 401 and intento == 1:
            olvidar_token()
            continue
        return r
    return r


def dax(cual: str, consulta: str) -> list[dict]:
    """Corre una consulta DAX en el conjunto de datos y devuelve sus filas."""
    try:
        r = _api("POST", f"groups/{grupo()}/datasets/{dataset(cual)}/executeQueries",
                 json={"queries": [{"query": consulta}], "serializerSettings": {"includeNulls": True}})
    except httpx.HTTPError as error:
        raise ErrorPowerBI(f"Power BI no respondio ({type(error).__name__}).") from error
    if r.status_code == 429:
        raise ErrorPowerBI("Power BI pidio esperar (demasiadas consultas seguidas). Reintenta en un minuto.")
    if r.status_code != 200:
        raise ErrorPowerBI(f"Power BI rechazo la consulta ({r.status_code}).")
    try:
        return r.json()["results"][0]["tables"][0]["rows"]
    except (ValueError, KeyError, IndexError) as error:
        raise ErrorPowerBI("Power BI devolvio algo que no se pudo leer.") from error


_refrescos: dict[str, tuple[float, str]] = {}


def actualizado(cual: str) -> str:
    """Cuando se refresco por ultima vez ese conjunto de datos, en hora de RD. Cache 10 min."""
    guardado = _refrescos.get(cual)
    if guardado and time.time() - guardado[0] < 600:
        return guardado[1]
    texto = ""
    try:
        r = _api("GET", f"groups/{grupo()}/datasets/{dataset(cual)}/refreshes", params={"$top": 10})
        lista = r.json().get("value", []) if r.status_code == 200 else []
        ok = next((x for x in lista if x.get("status") == "Completed" and x.get("endTime")), None)
        if ok:
            texto = "actualizado " + _hora_rd(ok["endTime"])
        if lista and lista[0].get("status") == "Failed":
            texto += f" (el refresco de {_hora_rd(lista[0].get('startTime', ''))} fallo)"
    except (httpx.HTTPError, ErrorPowerBI, ValueError):
        texto = ""
    _refrescos[cual] = (time.time(), texto)
    return texto


def _hora_rd(iso: str) -> str:
    try:
        momento = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(RD)
    except ValueError:
        return iso
    hoy = hoy_rd()
    dia = "hoy" if momento.date() == hoy else ("ayer" if momento.date() == hoy - timedelta(days=1)
                                               else momento.strftime("%d-%m-%Y"))
    return f"{dia} a las {momento.strftime('%H:%M')}"


# --------------------------------------------------------------------------
# Piezas de DAX (todo lo que entra del modelo pasa por aqui)
# --------------------------------------------------------------------------

def _t(tabla: str) -> str:
    return "'" + tabla.replace("'", "''") + "'"


def _c(tabla: str, columna: str) -> str:
    return f"{_t(tabla)}[{columna.replace(']', ']]')}]"


def _m(medida: str) -> str:
    return f"[{medida.replace(']', ']]')}]"


def _texto(valor: str) -> str:
    return '"' + str(valor).replace('"', '""') + '"'


def _f(dia: date) -> str:
    return f"DATE({dia.year},{dia.month},{dia.day})"


def _entre(tabla: str, columna: str, desde: date, hasta: date) -> str:
    c = _c(tabla, columna)
    return f"FILTER(ALL({c}), {c} >= {_f(desde)} && {c} <= {_f(hasta)})"


def _igual(tabla: str, columna: str, dia: date) -> str:
    c = _c(tabla, columna)
    return f"FILTER(ALL({c}), {c} = {_f(dia)})"


def _contiene(tabla: str, columna: str, texto: str) -> str:
    c = _c(tabla, columna)
    return f"FILTER(ALL({c}), CONTAINSSTRING({c}, {_texto(texto)}))"


def _resumen(agrupar: list[str], filtros: list[str], medidas: list[tuple[str, str]],
             orden: str = "", top: int = 0) -> str:
    """SUMMARIZECOLUMNS con alias; medidas = [(alias, expresion)]."""
    partes = agrupar + filtros + [f"{_texto(alias)}, {expr}" for alias, expr in medidas]
    tabla = "SUMMARIZECOLUMNS(" + ", ".join(partes) + ")"
    if top and orden:
        tabla = f"TOPN({top}, {tabla}, [{orden}], DESC)"
    return "EVALUATE " + tabla + (f" ORDER BY [{orden}] DESC" if orden else "")


# --------------------------------------------------------------------------
# Parametros
# --------------------------------------------------------------------------

def hoy_rd() -> date:
    return datetime.now(RD).date()


def _dia(valor, por_defecto: date, nombre: str) -> date:
    if valor in (None, ""):
        return por_defecto
    try:
        return date.fromisoformat(str(valor).strip()[:10])
    except ValueError as error:
        raise ErrorPowerBI(f"'{nombre}' debe ser una fecha AAAA-MM-DD (llego '{valor}').") from error


def _rango(p: dict) -> tuple[date, date]:
    hoy = hoy_rd()
    hasta = _dia(p.get("hasta"), hoy, "hasta")
    desde = _dia(p.get("desde"), hasta.replace(day=1), "desde")
    if desde > hasta:
        desde, hasta = hasta, desde
    return desde, hasta


def _opcion(p: dict, nombre: str, permitidas: tuple[str, ...]) -> str:
    valor = str(p.get(nombre) or permitidas[0]).strip().lower()
    valor = {"ano": "año", "anio": "año", "dia": "día"}.get(valor, valor)
    if valor not in permitidas:
        raise ErrorPowerBI(f"'{nombre}' puede ser: {', '.join(permitidas)} (llego '{valor}').")
    return valor


_TIENDAS = "JH PONTON, JH ELECTROALAMBRES SRL (La Vega), JH SANTO DOMINGO, BAVARO, PROYECTOS"
_ALIAS_TIENDA = {"la vega": "ELECTROALAMBRES SRL", "vega": "ELECTROALAMBRES SRL",
                 "pontón": "PONTON", "bávaro": "BAVARO"}


def _tienda(valor) -> str:
    texto = str(valor).strip()
    return _ALIAS_TIENDA.get(texto.lower(), texto)


def _top(p: dict, por_defecto: int = 15) -> int:
    if not p.get("top") and p.get("_limite"):
        return p["_limite"]   # para un grafico van todas: los N los escoge por la columna que se dibuja
    try:
        return max(1, min(int(p.get("top") or por_defecto), MAX_FILAS))
    except (TypeError, ValueError) as error:
        raise ErrorPowerBI("'top' debe ser un numero.") from error


def _ultimo_dia(cual: str, tabla: str, columna: str, hasta: date, con: str = "") -> date | None:
    """La ultima fecha con datos hasta `hasta`. Con `con` (una medida), la ultima en que
    esa medida no da cero: los domingos traen filas en cero y abren semana nueva."""
    c = _c(tabla, columna)
    if con:
        consulta = f'EVALUATE ROW("d", MAXX(FILTER(ALL({c}), {c} <= {_f(hasta)} && {_m(con)} > 0), {c}))'
    else:
        consulta = f'EVALUATE ROW("d", CALCULATE(MAX({c}), {c} <= {_f(hasta)}))'
    filas = dax(cual, consulta)
    valor = (filas[0] if filas else {}).get("[d]")
    if not valor:
        return None
    return date.fromisoformat(str(valor)[:10])


# --------------------------------------------------------------------------
# Catalogo: cada consulta copia un grafico del informe
# --------------------------------------------------------------------------

@dataclass
class Consulta:
    descripcion: str
    parametros: dict[str, str]
    armar: Callable[[dict], tuple[str, str, str]]   # -> (dataset, dax, encabezado)
    formatos: dict[str, str] = field(default_factory=dict)   # alias -> monto | pct | num | dias
    nota: str = ""
    montos: str = "Montos en pesos, con ITBIS."
    simbolo: bool = True   # False: los montos van sin «RD$» (cuentas en varias monedas)


R = "Resumenxdia"
RV = "Resumenxdiaxvendedor NUEVO"
RS = "Resumenxdiaxvendedor sin tienda"
INV = "Inventario C Y P"
BAN = "Balances"
PRE = "Hist_BalancesPrestamos"
CON = "Hist_ContabEstadoIngresos"
VE = "Hist_VentasEmpresa"
ANT = "Hist_AnalisisAntiguedadClientes"
MAR = "Hist_VentasVendedorMarcas"


def _rango_texto(desde: date, hasta: date) -> str:
    return f"del {desde.strftime('%d-%m-%Y')} al {hasta.strftime('%d-%m-%Y')}"


def _ventas_por_tienda(p):
    desde, hasta = _rango(p)
    q = _resumen([_c(R, "TIENDA")], [_entre(R, "FECHA", desde, hasta)],
                 [("Facturado", _m("Total Facturado")), ("Cobrado", _m("Total Cobros")),
                  ("Pedidos", _m("Total Pedido"))], orden="Facturado")
    return "kpi", q, f"Ventas por tienda {_rango_texto(desde, hasta)}"


def _ventas_por_vendedor(p):
    desde, hasta = _rango(p)
    filtros = [_entre(R, "FECHA", desde, hasta)]
    if p.get("vendedor"):
        filtros.append(_contiene(R, "VENDEDOR", p["vendedor"]))
    if p.get("tienda"):
        filtros.append(_contiene(R, "TIENDA", _tienda(p["tienda"])))
    q = _resumen([_c(R, "VENDEDOR")], filtros,
                 [("Facturado", _m("Total Facturado")), ("Cobrado", _m("Total Cobros")),
                  ("Ganancia bruta", _m("Ganancia Bruta facturaciones"))],
                 orden="Facturado", top=_top(p))
    return "kpi", q, f"Ranking de vendedores {_rango_texto(desde, hasta)}"


_PERIODOS = {
    "mes": [("Facturado", "FACTURADO MTD nuevo"), ("Meta facturado", "Meta facturado MTD nuevo"),
            ("% facturado", "% FACTUDADO MTD NUEVO"), ("Cobrado", "COBRADO MTD nuevo"),
            ("Meta cobrado", "Meta Cobrado MTD nuevo"), ("% cobrado", "% COBRADO MTD NUEVO"),
            ("Pedidos", "Monto Pedido MTD nuevo"), ("% pedidos", "% PEDIDO MTD NUEVO")],
    "semana": [("Facturado", "Facturado WTD nuevo"), ("Meta facturado", "Meta facturado WTD nuevo"),
               ("% facturado", "% FACTUDADO WTD NUEVO"), ("Cobrado", "Cobrados WTD Nuevo"),
               ("% cobrado", "% COBRADO WTD NUEVO"), ("Pedidos", "Monto pedidos WTD nuevo"),
               ("% pedidos", "% PEDIDO WTD NUEVO")],
    "año": [("Facturado", "FACTURADO YTD nuevo"), ("Meta facturado", "META FACTURADO YTD nuevo"),
            ("% facturado", "% FACTUDADO YTD NUEVO"), ("Cobrado", "COBRADO YTD nuevo"),
            ("Meta cobrado", "META COBRADO YTD nuevo"), ("% cobrado", "% COBRADO YTD NUEVO"),
            ("Pedidos", "Monto Pedidos YTD nuevo"), ("% pedidos", "% PEDIDO YTD NUEVO")],
}


def _avance_metas(p):
    periodo = _opcion(p, "periodo", ("mes", "semana", "año"))
    agrupar = _opcion(p, "agrupar", ("total", "vendedor"))
    corte = _ultimo_dia("kpi", RS, "FECHA", _dia(p.get("fecha"), hoy_rd(), "fecha"), con="Total Facturados")
    if corte is None:
        raise ErrorPowerBI("Power BI no tiene ventas hasta esa fecha.")
    # Como la pagina «VENTAS TD%»: el filtro de fechas llega hasta el corte y cada medida
    # toma la ultima fecha como «hoy» (mes/semana/año en curso hasta ese dia).
    filtros = [_entre(RS, "FECHA", date(corte.year, 1, 1), corte)]
    if p.get("vendedor"):
        filtros.append(_contiene(RS, "VENDEDOR", p["vendedor"]))
    grupos = [_c(RS, "VENDEDOR")] if agrupar == "vendedor" or p.get("vendedor") else []
    q = _resumen(grupos, filtros, [(a, _m(m)) for a, m in _PERIODOS[periodo]],
                 orden="Facturado" if grupos else "", top=_top(p, 40) if grupos else 0)
    nombre = {"mes": "del mes", "semana": "de la semana", "año": "del año"}[periodo]
    return "kpi", q, (f"Avance {nombre} contra la meta, hasta el {corte.strftime('%d-%m-%Y')} "
                      f"(ultimo dia con facturacion)")


def _margenes(p):
    desde, hasta = _rango(p)
    agrupar = _opcion(p, "agrupar", ("total", "tienda", "vendedor"))
    grupos = {"total": [], "tienda": [_c(RV, "TIENDA")], "vendedor": [_c(RV, "VENDEDOR")]}[agrupar]
    filtros = [_entre(RV, "FECHA", desde, hasta)]
    if p.get("tienda"):
        filtros.append(_contiene(RV, "TIENDA", _tienda(p["tienda"])))
    if p.get("vendedor"):
        filtros.append(_contiene(RV, "VENDEDOR", p["vendedor"]))
    q = _resumen(grupos, filtros,
                 [("Facturado", _m("Total facturado Nuevo")), ("Costo", _m("Total costo Nuevo")),
                  ("Ganancia bruta", _m("ganancia Bruta facturaciones nuevo")),
                  ("Margen bruto", _m("Margen Bruto FACTURACIONES")),
                  ("Ganancia neta", _m("ganancia Neta facturaciones nuevo")),
                  ("Margen neto", _m("Margen Neto Facturacione")),
                  ("Cobrado", _m("Total cobrado Nuevo"))],
                 orden="Facturado" if grupos else "", top=_top(p, 30) if grupos else 0)
    return "kpi", q, f"Margenes {_rango_texto(desde, hasta)}"


def _metas_por_tienda(p):
    desde, hasta = _rango(p)
    q = _resumen([_c(RV, "TIENDA")], [_entre(RV, "FECHA", desde, hasta)],
                 [("Facturado", _m("Total facturado Nuevo")), ("Meta facturacion", _m("Meta de Facturacion")),
                  ("Cobrado", _m("Total cobrado Nuevo")), ("Meta cobros", _m("Meta de cobros"))],
                 orden="Facturado")
    return "kpi", q, f"Facturado y cobrado por tienda contra la meta {_rango_texto(desde, hasta)}"


def _balances_del_dia(p):
    corte = _ultimo_dia("kpi", INV, "FECHA", _dia(p.get("fecha"), hoy_rd(), "fecha"))
    if corte is None:
        raise ErrorPowerBI("Power BI no tiene balances hasta esa fecha.")
    agrupar = _opcion(p, "agrupar", ("total", "tienda"))
    filtro = [_igual(INV, "FECHA", corte)]
    montos = [("CxC", _m("CxC RD$")), ("CxP", _m("CxP RD$")),
              ("Inventario", f"SUM({_c(INV, 'Valor del Inventario (RD$)(Acumulado al día)')})")]
    if agrupar == "tienda":
        q = _resumen([_c(INV, "TIENDA")], filtro, montos + [
            ("Dias de CxC", f"SUM({_c(INV, 'Cuentas Por Cobrar (dias)')})"),
            ("Dias de inventario", f"SUM({_c(INV, 'Dias de Inventario')})")], orden="CxC")
    else:
        q = _resumen([], filtro, montos + [
            ("CxP + prestamos", _m("CxP + prestamos RD$")),
            ("Meta CxC", _m("Meta CXC RD$ DAY")), ("Meta CxP", _m("Meta CXP RD$ DAY")),
            ("Meta CxP + prestamos", _m("Meta CXP + PRESTAMO")), ("Meta inventario", _m("Meta Inventario RD$$")),
            ("Flujo de efectivo (dias)", _m("Flujo de Efectivo dias"))])
    return "kpi", q, f"CxC, CxP e inventario al {corte.strftime('%d-%m-%Y')}"


def _tendencia_balances(p):
    desde, hasta = _rango(p)
    if (hasta - desde).days > 62:
        desde = hasta - timedelta(days=62)
    q = _resumen([_c(INV, "FECHA")], [_entre(INV, "FECHA", desde, hasta)],
                 [("CxC", _m("CxC RD$")), ("CxP", _m("CxP RD$")),
                  ("Inventario", f"SUM({_c(INV, 'Valor del Inventario (RD$)(Acumulado al día)')})")])
    q += f" ORDER BY {_c(INV, 'FECHA')}"
    return "kpi", q, f"CxC, CxP e inventario dia por dia {_rango_texto(desde, hasta)}"


def _bancos(p):
    corte = _ultimo_dia("kpi", BAN, "FECHA", _dia(p.get("fecha"), hoy_rd(), "fecha"))
    if corte is None:
        raise ErrorPowerBI("Power BI no tiene balances de bancos hasta esa fecha.")
    filtros = [_igual(BAN, "FECHA", corte)]
    if p.get("moneda"):
        filtros.append(_contiene(BAN, "MONEDA", p["moneda"]))
    if p.get("banco"):
        filtros.append(_contiene(BAN, "BANCO", p["banco"]))
    q = _resumen([_c(BAN, "BANCO"), _c(BAN, "# DE CUENTA"), _c(BAN, "MONEDA")], filtros,
                 [("Balance", f"SUM({_c(BAN, 'Balance Aproximado')})"),
                  ("En transito", f"SUM({_c(BAN, 'Monto En Tránsito')})"),
                  ("Total", f"SUM({_c(BAN, 'Monto Total')})")], orden="Total")
    return "kpi", q, f"Bancos al {corte.strftime('%d-%m-%Y')}"


def _prestamos(p):
    corte = _ultimo_dia("kpi", PRE, "FechaHora", _dia(p.get("fecha"), hoy_rd(), "fecha"))
    if corte is None:
        raise ErrorPowerBI("Power BI no tiene prestamos hasta esa fecha.")
    q = _resumen([_c(PRE, "NombrePrestamo"), _c(PRE, "TipoPrestamo")], [_igual(PRE, "FechaHora", corte)],
                 [("Balance", _m("PRESTAMO")), ("Tasa", f"MAX({_c(PRE, 'TasaPrestamo')})")], orden="Balance")
    return "kpi", q, f"Prestamos al {corte.strftime('%d-%m-%Y')}"


def _estado_resultados(p):
    hoy = hoy_rd()
    try:
        anio = int(p.get("año") or p.get("ano") or p.get("anio") or hoy.year)
        mes = int(p["mes"]) if p.get("mes") else None
    except (TypeError, ValueError) as error:
        raise ErrorPowerBI("'año' y 'mes' deben ser numeros (mes de 1 a 12).") from error
    agrupar = _opcion(p, "agrupar", ("mes", "empresa", "total"))
    movimiento = _opcion(p, "movimiento", ("todos", "confirmada", "no confirmada"))
    filtros = [f"FILTER(ALL({_c(CON, 'AÑO')}), {_c(CON, 'AÑO')} = {anio})"]
    if mes:
        filtros.append(f"FILTER(ALL({_c(CON, 'Mes')}), {_c(CON, 'Mes')} = {mes})")
    if p.get("empresa"):
        filtros.append(_contiene(CON, "Empresa", p["empresa"]))
    if movimiento != "todos":   # el informe muestra las dos por defecto
        filtros.append(f"FILTER(ALL({_c(CON, 'TipoMovimiento')}), {_c(CON, 'TipoMovimiento')} = "
                       f"{_texto(movimiento.upper())})")
    grupos = {"mes": [_c(CON, "Mes")], "empresa": [_c(CON, "Empresa")], "total": []}[agrupar]
    q = _resumen(grupos, filtros, [("Ingresos", _m("Ingresos")), ("Costos", _m("Costos")),
                                   ("Gastos", _m("Gastos")), ("Ganancia", _m("Ganancia"))],
                 orden="Ingresos" if agrupar == "empresa" else "")
    if agrupar == "mes":
        q += f" ORDER BY {_c(CON, 'Mes')}"
    cuando = f"{mes:02d}-{anio}" if mes else str(anio)
    return "kpi", q, f"Estado de resultados {cuando}"


def _facturacion_credito_contado(p):
    desde, hasta = _rango(p)
    q = _resumen([_c(VE, "Tienda")], [_entre(VE, "FechaHora", desde, hasta)],
                 [("Credito", f"SUM({_c(VE, 'MontoFactCredito')})"),
                  ("Contado", f"SUM({_c(VE, 'MontoFactContado')})"), ("Total", _m("Total"))], orden="Total")
    return "kpi", q, f"Facturacion a credito y al contado por tienda {_rango_texto(desde, hasta)}"


def _pedidos_por_vendedor(p):
    desde, hasta = _rango(p)
    filtros = [_entre(RS, "FECHA", desde, hasta)]
    if p.get("vendedor"):
        filtros.append(_contiene(RS, "VENDEDOR", p["vendedor"]))
    q = _resumen([_c(RS, "VENDEDOR")], filtros,
                 [("Monto pedidos", _m("Total Monto pedidos")), ("Cantidad", _m("Total cant pedidos"))],
                 orden="Monto pedidos", top=_top(p))
    return "kpi", q, f"Pedidos por vendedor {_rango_texto(desde, hasta)}"


_RANGOS = [("0-30 dias", "Rango_00_30"), ("31-60", "Rango_31_60"), ("61-90", "Rango_61_90"),
           ("91-120", "Rango_91_120"), ("121-150", "Rango_121_150"), ("mas de 150", "Rango_Desde_151")]


def _antiguedad_cxc(p):
    corte = _ultimo_dia("gerencia", ANT, "FechaHora", _dia(p.get("fecha"), hoy_rd(), "fecha"))
    if corte is None:
        raise ErrorPowerBI("Power BI no tiene la antiguedad de saldos hasta esa fecha.")
    agrupar = _opcion(p, "agrupar", ("empresa", "cliente", "vendedor", "total"))
    filtros = [_igual(ANT, "FechaHora", corte)]
    for clave, columna in (("cliente", "Cliente"), ("vendedor", "Vendedor"), ("empresa", "Empresa")):
        if p.get(clave):
            filtros.append(_contiene(ANT, columna, p[clave]))
    grupos = {"empresa": [_c(ANT, "Empresa")], "cliente": [_c(ANT, "Cliente")],
              "vendedor": [_c(ANT, "Vendedor")], "total": []}[agrupar]
    total = " + ".join(f"SUM({_c(ANT, col)})" for _, col in _RANGOS)
    vencido = " + ".join(f"SUM({_c(ANT, col)})" for _, col in _RANGOS[1:])
    medidas = [("Total", total), ("Mas de 30 dias", vencido)] + [(a, f"SUM({_c(ANT, c)})") for a, c in _RANGOS]
    q = _resumen(grupos, filtros, medidas, orden="Total" if grupos else "", top=_top(p, 20) if grupos else 0)
    return "gerencia", q, f"Antiguedad de saldos por cobrar al {corte.strftime('%d-%m-%Y')}"


_marcas: tuple[float, list[str]] = (0.0, [])


def _lista_marcas() -> list[str]:
    """Las marcas del informe, tal como estan escritas. Cache de una hora."""
    global _marcas
    if not _marcas[1] or time.time() - _marcas[0] > 3600:
        filas = dax("marcas", f"EVALUATE VALUES({_c(MAR, 'MARCA')})")
        _marcas = (time.time(), sorted(str(v) for f in filas for v in f.values() if v))
    return _marcas[1]


def _elegir_marcas(dicho) -> list[str]:
    """De lo que dijeron («leviton», «eaton | siemens») a las marcas exactas. Si hay una igual manda esa: «LS»
    no arrastra a todas las que llevan esas dos letras, que sumadas darian una cifra falsa."""
    partes = dicho if isinstance(dicho, (list, tuple)) else str(dicho).split("|")
    hay, elegidas = _lista_marcas(), []
    for parte in (str(x).strip() for x in partes):
        if not parte:
            continue
        q = parte.casefold()
        suyas = ([m for m in hay if m.strip().casefold() == q]
                 or [m for m in hay if q in m.casefold()])
        if not suyas:
            parecidas = difflib.get_close_matches(parte.upper(), [m.strip() for m in hay], n=5, cutoff=0.5)
            raise ErrorPowerBI(f"no hay una marca «{parte}» en el informe."
                               + (f" Parecidas: {', '.join(parecidas)}. Vuelve a llamar con la que encaje." if parecidas else ""))
        elegidas += [m for m in suyas if m not in elegidas]
    return elegidas


def _ventas_por_marca(p):
    desde, hasta = _rango(p)
    agrupar = _opcion(p, "agrupar", ("marca", "vendedor", "marca y vendedor", "mes", "total"))
    ordenes = {"facturado": "Facturado", "pedidos": "Pedidos", "ganancia": "Ganancia bruta", "margen": "Margen bruto"}
    orden = ordenes[_opcion(p, "orden", tuple(ordenes))]
    marca, vendedor, fecha = _c(MAR, "MARCA"), _c(MAR, "VENDEDOR"), _c(MAR, "FECHA")
    filtros = [_entre(MAR, "FECHA", desde, hasta)]
    cuales = ""
    if p.get("marca"):
        elegidas = _elegir_marcas(p["marca"])
        if elegidas:
            filtros.append(f"TREATAS({{{', '.join(_texto(m) for m in elegidas)}}}, {marca})")
            nombres = [m.strip() for m in elegidas]
            cuales = " de " + ", ".join(nombres[:12]) + (f" y {len(nombres) - 12} mas" if len(nombres) > 12 else "")
    if p.get("vendedor"):
        filtros.append(_contiene(MAR, "VENDEDOR", p["vendedor"]))
    facturado = f"SUM({_c(MAR, 'MONTO FACTURADO (RD$)')})"
    costo = f"SUM({_c(MAR, 'COSTO DE LOS PRODUCTOS (RD$)')})"
    base_medidas = [("Facturado", facturado), ("Costo", costo), ("Pedidos", f"SUM({_c(MAR, 'MONTO DEL PEDIDO')})")]
    # Sin facturado (o solo con devoluciones) no hay margen: saldria un % absurdo de primero.
    medidas = base_medidas + [("Ganancia bruta", f"{facturado} - {costo}"),
                              ("Margen bruto", f"IF({facturado} > 0, DIVIDE({facturado} - {costo}, {facturado}))")]
    titulo = f"Ventas por marca{cuales} {_rango_texto(desde, hasta)}"
    if agrupar == "mes":
        base = _resumen([fecha], filtros, base_medidas).removeprefix("EVALUATE ")
        sumas = ", ".join(f"{_texto(a)}, SUMX(CURRENTGROUP(), [{a}])" for a, _ in base_medidas)
        q = (f'EVALUATE ADDCOLUMNS(GROUPBY(ADDCOLUMNS({base}, "Mes", FORMAT({fecha}, "yyyy-MM")), [Mes], {sumas}), '
             '"Ganancia bruta", [Facturado] - [Costo], '
             '"Margen bruto", IF([Facturado] > 0, DIVIDE([Facturado] - [Costo], [Facturado]))) ORDER BY [Mes]')
        return "marcas", q, titulo + ", mes por mes"
    grupos = {"marca": [marca], "vendedor": [vendedor], "marca y vendedor": [marca, vendedor], "total": []}[agrupar]
    if agrupar in ("marca", "vendedor"):   # que parte es de todas las marcas (o de todos los vendedores)
        medidas.append(("% de lo facturado", f"DIVIDE({facturado}, CALCULATE({facturado}, ALL({grupos[0]})))"))
    q = _resumen(grupos, filtros, medidas, orden=orden if grupos else "", top=_top(p, 20) if grupos else 0)
    return "marcas", q, titulo + ("" if agrupar == "total" else f", por {agrupar}")


_MONTOS = {"Facturado", "Cobrado", "Pedidos", "Ganancia bruta", "Meta facturado", "Meta cobrado", "Costo",
           "Ganancia neta", "Meta facturacion", "Meta cobros", "CxC", "CxP", "Inventario", "CxP + prestamos",
           "Balance", "En transito", "Total", "Ingresos", "Costos", "Gastos", "Ganancia", "Credito",
           "Contado", "Monto pedidos", "Mas de 30 dias", "Meta CxC", "Meta CxP",
           "Meta CxP + prestamos", "Meta inventario"} | {a for a, _ in _RANGOS}
_PCTS = {"% facturado", "% cobrado", "% pedidos", "Margen bruto", "Margen neto", "% de lo facturado"}

CATALOGO: dict[str, Consulta] = {
    "ventas_por_tienda": Consulta(
        "Facturado, cobrado y pedidos por tienda en un rango de fechas (pagina RESUMEN VENTAS GENERAL).",
        {"desde": "AAAA-MM-DD, por defecto el dia 1 del mes", "hasta": "AAAA-MM-DD, por defecto hoy"},
        _ventas_por_tienda),
    "ventas_por_vendedor": Consulta(
        "Ranking de vendedores: facturado, cobrado y ganancia bruta en un rango (pagina RANKING VENDEDORES).",
        {"desde": "", "hasta": "", "vendedor": "parte del nombre, opcional", "tienda": f"opcional: {_TIENDAS}",
         "top": "cuantos, por defecto 15"},
        _ventas_por_vendedor),
    "ventas_por_marca": Consulta(
        "Facturado, costo, ganancia, margen (rentabilidad) y pedidos por marca de producto (informe Reunión Marcas Azure, paginas INFORME DE MARCAS y VENTA "
        "POR MARCA). Para 'ventas por marca', 'rentabilidad por marca', 'que marca vende mas', "
        "'que marca deja mas' (orden ganancia o margen), 'cuanto se vendio de tal marca', 'quien vende "
        "mas de tal marca' (marca + agrupar vendedor), 'como va tal marca' (agrupar mes).",
        {"desde": "AAAA-MM-DD, por defecto el dia 1 del mes", "hasta": "por defecto hoy",
         "marca": "una o varias separadas con |, opcional", "vendedor": "parte del nombre, opcional",
         "agrupar": "marca | vendedor | marca y vendedor | mes | total (por defecto marca)",
         "orden": "facturado | pedidos | ganancia | margen", "top": "cuantos, por defecto 20"},
        _ventas_por_marca,
        montos="Montos en pesos, como los trae el informe de marcas.",
        nota="Dilo solo si preguntan por eso: lo cobrado no viene por marca, y la suma de las marcas puede no dar "
             "igual que el total de ventas del informe general (para el total usa ventas_por_tienda)."),
    "avance_metas": Consulta(
        "Lo facturado, cobrado y pedido en el mes, la semana o el año en curso contra la meta, con el % "
        "de cumplimiento (paginas VENTAS TD% y KPIS GENERALES B). Para 'como vamos', 'vamos a la meta'.",
        {"periodo": "mes | semana | año (por defecto mes)", "agrupar": "total | vendedor",
         "vendedor": "opcional", "fecha": "corte AAAA-MM-DD, por defecto hoy", "top": "si agrupa"},
        _avance_metas,
        nota="Las metas por vendedor estan escritas a mano dentro de Power BI; si a un vendedor le falta la "
             "meta de ese mes, Power BI le pone el promedio de todas. Dilo si te preguntan por la meta."),
    "margenes": Consulta(
        "Facturado, costo, ganancia y margen bruto y neto (pagina RESUMEN MARGENES).",
        {"desde": "", "hasta": "", "agrupar": "total | tienda | vendedor", "tienda": f"opcional: {_TIENDAS}",
         "vendedor": "opcional", "top": "si agrupa"},
        _margenes),
    "metas_por_tienda": Consulta(
        "Facturado y cobrado por tienda junto a la meta (grafico de KPIS GENERALES A).",
        {"desde": "", "hasta": ""}, _metas_por_tienda,
        nota="Asi lo muestra Power BI: la meta es por vendedor y sale igual en todas las tiendas. No "
             "compares cada tienda contra ese numero; para el avance contra la meta usa avance_metas."),
    "balances_del_dia": Consulta(
        "Cuentas por cobrar (CxC), por pagar (CxP), valor del inventario y flujo de efectivo de un dia, "
        "con sus metas (pagina KPIS GENERALES A). Es el total oficial de CxC e inventario.",
        {"fecha": "AAAA-MM-DD, por defecto hoy (toma el ultimo dia con datos)",
         "agrupar": "total | tienda (por tienda no hay metas)"},
        _balances_del_dia,
        nota="El inventario esta valorado al costo con ITBIS."),
    "tendencia_balances": Consulta(
        "CxC, CxP e inventario dia por dia en un rango (maximo 62 dias), para ver si suben o bajan.",
        {"desde": "", "hasta": ""}, _tendencia_balances),
    "bancos": Consulta(
        "Balances de las cuentas de banco por banco y moneda en un dia (pagina RESUMEN DE CUENTAS BANCARIAS).",
        {"fecha": "", "moneda": "opcional", "banco": "opcional"}, _bancos,
        montos="Cada monto va en la moneda de su cuenta (columna MONEDA).", simbolo=False),
    "prestamos": Consulta(
        "Balance de cada prestamo bancario en un dia (pagina PRESTAMOS).",
        {"fecha": ""}, _prestamos,
        montos="Balances tal como los registra Power BI; una linea «US» puede estar en dolares.", simbolo=False),
    "estado_resultados": Consulta(
        "Ingresos, costos, gastos y ganancia de la contabilidad (paginas ESTADO DE RESULTADOS y PRESUPUESTO).",
        {"año": "por defecto el actual", "mes": "1-12, opcional", "agrupar": "mes | empresa | total",
         "empresa": "opcional", "movimiento": "todos | confirmada | no confirmada (por defecto todos, como el informe)"},
        _estado_resultados,
        montos="Montos en pesos, de la contabilidad (sin ITBIS)."),
    "facturacion_credito_contado": Consulta(
        "Facturacion por tienda separada en credito y contado (tabla de KPIS GENERALES B).",
        {"desde": "", "hasta": ""}, _facturacion_credito_contado),
    "pedidos_por_vendedor": Consulta(
        "Monto y cantidad de pedidos por vendedor en un rango (pagina RESUMEN PEDIDOS POR VENDEDOR).",
        {"desde": "", "hasta": "", "vendedor": "opcional", "top": ""}, _pedidos_por_vendedor),
    "antiguedad_cxc": Consulta(
        "Cuanto deben los clientes y hace cuanto (0-30, 31-60, 61-90, 91-120, 121-150, mas de 150 dias), "
        "por empresa, cliente o vendedor (informe KPI'S POR GERENCIA, pagina ANALISIS DE ANTIGUEDAD CXC). "
        "Para 'cuanto debe X', 'quien debe mas', 'cuanto esta vencido'.",
        {"agrupar": "empresa | cliente | vendedor | total", "cliente": "parte del nombre, opcional",
         "vendedor": "opcional", "empresa": "opcional", "fecha": "", "top": "si agrupa, por defecto 20"},
        _antiguedad_cxc,
        nota="Este informe se refresca una vez al dia (madrugada)."),
}


def catalogo_para_prompt() -> str:
    lineas = []
    for nombre, c in CATALOGO.items():
        params = ", ".join(f"{k}: {v}" if v else k for k, v in c.parametros.items())
        lineas.append(f"- {nombre}({params}): {c.descripcion}")
    return "\n".join(lineas)


# --------------------------------------------------------------------------
# Consultar
# --------------------------------------------------------------------------

def _etiqueta(clave: str) -> str:
    # executeQueries devuelve "Tabla[Columna]" o "[Alias]"
    return clave.rsplit("[", 1)[-1].rstrip("]") if "[" in clave else clave


def _valor(etiqueta: str, valor, simbolo: bool = True) -> str:
    if valor is None:
        return "-"
    if etiqueta in _PCTS and str(valor) in ("Infinity", "-Infinity", "NaN", "inf", "-inf", "nan"):
        return "sin meta"   # dividir entre una meta en cero
    if isinstance(valor, (int, float)):
        if etiqueta in _PCTS:
            return f"{valor * 100:.1f} %"
        if etiqueta in _MONTOS:
            return f"RD$ {valor:,.2f}" if simbolo else f"{valor:,.2f}"
        return f"{valor:,.2f}".rstrip("0").rstrip(".")
    texto = str(valor)
    if len(texto) >= 19 and texto[4] == "-" and texto[10] == "T":
        return texto[:10]
    return texto.strip()


def montos() -> set[str]:
    return _MONTOS


def porcentajes() -> set[str]:
    return _PCTS


def filas_de(nombre: str, parametros: str | dict = "{}", limite: int = 0) -> dict | str:
    """Corre una consulta del catalogo: {consulta, cual, informe, encabezado, filas}, o el texto del error."""
    consulta = CATALOGO.get((nombre or "").strip())
    if consulta is None:
        return f"Error: no existe la consulta '{nombre}'. Opciones: {', '.join(CATALOGO)}."
    if isinstance(parametros, dict):
        p = parametros
    else:
        try:
            p = json.loads(parametros or "{}")
        except json.JSONDecodeError:
            return "Error: 'parametros' no es JSON valido."
    if not isinstance(p, dict):
        return "Error: 'parametros' debe ser un objeto JSON."
    permitidos = set(consulta.parametros) | {"ano", "anio"}
    sobran = [k for k in p if k not in permitidos]
    if sobran:
        return (f"Error: '{nombre}' no acepta {', '.join(sobran)}. "
                f"Acepta: {', '.join(consulta.parametros) or 'nada'}.")
    try:
        cual, q, encabezado = consulta.armar({**p, "_limite": limite} if limite else p)
        filas = dax(cual, q)
    except ErrorPowerBI as error:
        return (f"Error: {error} Si urge, usa la fuente KPIS con consultar_fuente y di claramente que el "
                f"dato sale de la base y no de Power BI.")
    return {"consulta": consulta, "cual": cual, "informe": INFORMES[cual], "encabezado": encabezado,
            "filas": [{_etiqueta(k): v for k, v in fila.items()} for fila in filas]}


def consultar(nombre: str, parametros: str | dict = "{}") -> str:
    r = filas_de(nombre, parametros)
    if isinstance(r, str):
        return r
    consulta, cual, informe, encabezado, filas = (r[k] for k in ("consulta", "cual", "informe", "encabezado", "filas"))
    cuando = actualizado(cual)
    lineas = [f"{encabezado}. Fuente: Power BI de JH («{informe}»{', ' + cuando if cuando else ''}). "
              f"{consulta.montos}"]
    if not filas:
        lineas.append("Sin datos para esos filtros.")
    for fila in filas[:MAX_FILAS]:
        lineas.append("- " + "; ".join(f"{k}: {_valor(k, v, consulta.simbolo)}" for k, v in fila.items()))
    if len(filas) > MAX_FILAS:
        lineas.append(f"(y {len(filas) - MAX_FILAS} filas mas)")
    if consulta.nota:
        lineas.append("Nota: " + consulta.nota)
    return "\n".join(lineas)


# --------------------------------------------------------------------------
# Vincular la cuenta de JH (una vez, desde el servidor)
# --------------------------------------------------------------------------

def vincular() -> int:
    """Codigo de dispositivo: alguien de JH lo pone en microsoft.com/devicelogin y aprueba."""
    cliente = _env("JARVIS_POWERBI_CLIENT_ID", CLIENTE_PUBLICO)
    r = _http().post(f"{LOGIN}/{tenant()}/oauth2/devicecode", data={"client_id": cliente, "resource": RECURSO})
    dc = r.json()
    if "device_code" not in dc:
        print("No se pudo pedir el codigo:", dc.get("error"), dc.get("error_description", "")[:200])
        return 1
    print(f"Abre {dc.get('verification_url')} y pon el codigo {dc.get('user_code')} "
          f"(vence en {int(dc.get('expires_in', 900)) // 60} min).", flush=True)
    fin = time.time() + int(dc.get("expires_in", 900))
    while time.time() < fin:
        time.sleep(int(dc.get("interval", 5)))
        t = _http().post(f"{LOGIN}/{tenant()}/oauth2/token", data={
            "grant_type": "device_code", "client_id": cliente, "code": dc["device_code"], "resource": RECURSO}).json()
        if t.get("refresh_token"):
            guardar_sesion(t["refresh_token"])
            olvidar_token()
            print("Listo: Power BI vinculado.")
            return 0
        if t.get("error") not in ("authorization_pending", "slow_down"):
            print("No se vinculo:", t.get("error"), (t.get("error_description") or "")[:200])
            return 1
    print("El codigo vencio sin aprobarse.")
    return 1


def probar() -> int:
    print(consultar("balances_del_dia"))
    return 0


if __name__ == "__main__":
    ordenes = {"vincular": vincular, "probar": probar}
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden not in ordenes:
        print("Uso: python -m backend.powerbi vincular | probar")
        sys.exit(2)
    sys.exit(ordenes[orden]())
