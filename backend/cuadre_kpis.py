"""Alerta diaria: ¿el Power BI de JH sigue cuadrando con la base KPIS?

El Power BI de JH no tiene datos propios: lee la base KPIS (SmarterASP) por un «gateway» instalado
en una PC de JH. Si esa PC se apaga o el refresco falla, Power BI se queda con datos viejos y la
gerencia (y Jarvis, con consultar_powerbi) ven cifras de ayer sin saberlo. Si es KPIS la que deja de
sincronizar, se quedan los dos atras. Este modulo lo revisa una vez al dia:

- Frescura: el ultimo dia con facturacion en Power BI contra el de KPIS (hasta ayer), si el ultimo
  refresco de Power BI fallo, y si KPIS sigue sincronizando (Hist_LogSync, cada hora de 8:51 a. m.
  a 11:51 p. m. de RD).
- Montos: facturado y cobrado del mes hasta el ultimo dia cerrado, y CxC, CxP e inventario de ese
  dia. Power BI con SUS medidas (las del informe) y KPIS con suma directa de las tablas de origen.
  Se avisa si se separan mas de la tolerancia (0,5 % por defecto: Power BI redondea al peso).

Solo avisa cuando algo no cuadra o no se pudo revisar (o tambien cuando cuadra, si se pide).
Llega por entrega.entregar (campanita, telefono y web push) a quien se haya suscrito con la
herramienta alerta_cuadre_kpis. La hora, la tolerancia y el interruptor se cambian desde el chat
de Jarvis (solo administradores). Todo es lectura: no escribe en Power BI ni en KPIS.
JARVIS_CUADRE_KPIS=0 apaga el hilo; JARVIS_CUADRE_KPIS_FUENTE cambia la fuente KPIS.
"""

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

from . import basedatos, entrega

TIPO = "cuadre_kpis"
ENLACE = "/#aldia"
FUENTE = "JARVIS_CUADRE_KPIS_FUENTE"
FUENTE_POR_DEFECTO = "7120ccc4"   # KPIS (SQL5074.site4now.net, DB_A61822_JHDashBoardDB)
DEFECTO = {"activo": True, "hora": "10:00", "tolerancia": 0.5, "avisar_si_cuadra": False}
TOLERANCIA_MIN, TOLERANCIA_MAX = 0.1, 10.0
SYNC_HORAS_MAX = 3                # KPIS sincroniza cada hora; 3 sin sincronizar ya es aviso
SYNC_DESDE, SYNC_HASTA = 10, 23   # horas de RD en que se espera ver la sincronizacion al dia
CADA = 300                        # segundos entre vueltas del hilo

SQL_ULTIMA_VENTA = ("SELECT MAX(FechaHora) AS d FROM Hist_VentasVendedor "
                    "WHERE MontoFacturado <> 0 AND FechaHora <= %(hasta)s")
SQL_VENTAS = ("SELECT SUM(MontoFacturado) AS facturado, SUM(MontoCobrado) AS cobrado "
              "FROM Hist_VentasVendedor WHERE FechaHora BETWEEN %(desde)s AND %(hasta)s")
SQL_ULTIMO_BALANCE = "SELECT MAX(FechaHora) AS d FROM Hist_BalancesCxCCxPInvDias WHERE FechaHora <= %(hasta)s"
SQL_BALANCES = ("SELECT SUM(CxCRD) AS cxc, SUM(CxPRD) AS cxp, SUM(ValorInventario) AS inv "
                "FROM Hist_BalancesCxCCxPInvDias WHERE FechaHora = %(dia)s")
SQL_SINCRONIZACION = "SELECT TOP 1 Fecha, Comentarios FROM Hist_LogSync ORDER BY Id DESC"

_candado = threading.Lock()


class ErrorCuadre(Exception):
    """Algo que Jarvis le puede decir a la persona tal cual."""


# --------------------------------------------------------------------------
# Ajustes y suscritos
# --------------------------------------------------------------------------

def ajustes() -> dict:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT activo, hora, tolerancia, avisar_si_cuadra FROM cuadre_kpis_ajustes "
                           "WHERE id = 1").fetchone()
    if fila is None:
        return dict(DEFECTO)
    return {"activo": bool(fila["activo"]), "hora": fila["hora"], "tolerancia": float(fila["tolerancia"]),
            "avisar_si_cuadra": bool(fila["avisar_si_cuadra"])}


def guardar_ajustes(**cambios) -> dict:
    a = ajustes()
    if cambios.get("hora") is not None:
        m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*", str(cambios["hora"]))
        if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
            raise ErrorCuadre("La hora va como HH:MM, de 00:00 a 23:59 (hora de RD).")
        a["hora"] = f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"
    if cambios.get("tolerancia") is not None:
        try:
            t = float(str(cambios["tolerancia"]).replace("%", "").replace(",", ".").strip())
        except ValueError:
            raise ErrorCuadre("La tolerancia es un porcentaje, ej. 0.5.") from None
        if not TOLERANCIA_MIN <= t <= TOLERANCIA_MAX:
            raise ErrorCuadre(f"La tolerancia va de {TOLERANCIA_MIN} % a {TOLERANCIA_MAX} %.")
        a["tolerancia"] = t
    for clave in ("activo", "avisar_si_cuadra"):
        if cambios.get(clave) is not None:
            a[clave] = bool(cambios[clave])
    with basedatos.conexion() as con:
        con.execute("INSERT OR REPLACE INTO cuadre_kpis_ajustes (id, activo, hora, tolerancia, avisar_si_cuadra) "
                    "VALUES (1, ?, ?, ?, ?)", (int(a["activo"]), a["hora"], a["tolerancia"], int(a["avisar_si_cuadra"])))
    return a


def suscritos() -> list[str]:
    with basedatos.conexion() as con:
        return [f[0] for f in con.execute("SELECT usuario_id FROM cuadre_kpis_suscritos ORDER BY creado")]


def suscribir(usuario_id: str, si: bool = True) -> None:
    with basedatos.conexion() as con:
        if si:
            con.execute("INSERT OR IGNORE INTO cuadre_kpis_suscritos (usuario_id, creado) VALUES (?, ?)",
                        (usuario_id, datetime.now().astimezone().isoformat(timespec="seconds")))
        else:
            con.execute("DELETE FROM cuadre_kpis_suscritos WHERE usuario_id = ?", (usuario_id,))


# --------------------------------------------------------------------------
# La comparacion
# --------------------------------------------------------------------------

def _fuente() -> str:
    return os.getenv(FUENTE, "").strip() or FUENTE_POR_DEFECTO


def _kpis(sql: str, **parametros) -> dict:
    from . import fuentes

    filas = fuentes.consultar(_fuente(), sql, 5, parametros={k: str(v) for k, v in parametros.items()} or None)
    return filas[0] if filas else {}


def _dia(valor) -> date | None:
    if not valor:
        return None
    return date.fromisoformat(str(valor)[:10])


def _num(valor) -> float:
    return float(valor or 0)


def millones(valor: float) -> str:
    return f"{valor / 1e6:,.2f} M".replace(",", "X").replace(".", ",").replace("X", ".")


def _dif_pct(a: float, b: float) -> float:
    base = max(abs(a), abs(b))
    return 0.0 if base == 0 else abs(a - b) / base * 100


def pct(valor: float) -> str:
    return f"{valor:.1f}".replace(".", ",") + " %"


def _fecha(d: date) -> str:
    return d.strftime("%d-%m-%Y")


def comparar(hoy: date | None = None, ahora_rd: datetime | None = None, tolerancia: float | None = None) -> dict:
    """{"corte", "filas": [{que, powerbi, kpis, dif_pct, ok}], "problemas": [texto]}.

    Lanza la excepcion si Power BI o KPIS no contestan: quien llama la convierte en aviso."""
    from . import powerbi as pb

    tolerancia = ajustes()["tolerancia"] if tolerancia is None else tolerancia
    ahora_rd = ahora_rd or datetime.now(pb.RD)
    hoy = hoy or ahora_rd.date()
    ayer = hoy - timedelta(days=1)
    problemas: list[str] = []
    filas: list[dict] = []

    # KPIS sigue sincronizando?
    sync = _kpis(SQL_SINCRONIZACION)
    if sync.get("Fecha"):
        ultima = datetime.fromisoformat(str(sync["Fecha"])[:19])   # Hist_LogSync va en hora de RD
        local = ahora_rd.replace(tzinfo=None)
        if (SYNC_DESDE <= local.hour <= SYNC_HASTA
                and local - ultima > timedelta(hours=SYNC_HORAS_MAX)):
            problemas.append(f"KPIS no se sincroniza desde el {_fecha(ultima.date())} a las "
                             f"{ultima:%H:%M}: Power BI y Jarvis se quedan con esos datos.")
        if str(sync.get("Comentarios") or "").strip().upper() not in ("OK", ""):
            problemas.append(f"La ultima sincronizacion de KPIS no dijo OK: «{str(sync['Comentarios'])[:120]}».")

    # Hasta que dia tiene facturacion cada uno?
    dia_kpis = _dia(_kpis(SQL_ULTIMA_VENTA, hasta=ayer).get("d"))
    dia_pbi = pb._ultimo_dia("kpi", pb.RS, "FECHA", ayer, con="Total Facturados")
    if dia_kpis is None:
        raise ErrorCuadre("KPIS no tiene ventas hasta ayer.")
    if dia_pbi is None or dia_pbi < dia_kpis:
        visto = _fecha(dia_pbi) if dia_pbi else "nada"
        problemas.append(f"Power BI se quedo atras: tiene ventas hasta {visto} y KPIS ya tiene el "
                         f"{_fecha(dia_kpis)}. Revisar el refresco y la PC del gateway en JH.")
    refresco = pb.actualizado("kpi")
    if "fallo" in refresco:
        problemas.append(f"Power BI: {refresco}.")

    # Facturado y cobrado del mes, hasta el ultimo dia que tienen los dos.
    corte = min(dia_kpis, dia_pbi) if dia_pbi else dia_kpis
    desde = corte.replace(day=1)
    ventas_kpis = _kpis(SQL_VENTAS, desde=desde, hasta=corte)
    rango = pb._entre(pb.R, "FECHA", desde, corte)
    ventas_pbi = (pb.dax("kpi", f'EVALUATE ROW("f", CALCULATE({pb._m("Total Facturado")}, {rango}), '
                                f'"c", CALCULATE({pb._m("Total Cobros")}, {rango}))') or [{}])[0]
    filas.append(("Facturado del mes", ventas_pbi.get("[f]"), ventas_kpis.get("facturado")))
    filas.append(("Cobrado del mes", ventas_pbi.get("[c]"), ventas_kpis.get("cobrado")))

    # CxC, CxP e inventario del ultimo dia con balances (hasta el corte).
    dia_bal = _dia(_kpis(SQL_ULTIMO_BALANCE, hasta=corte).get("d"))
    if dia_bal:
        bal_kpis = _kpis(SQL_BALANCES, dia=dia_bal)
        inv = pb._c(pb.INV, "Valor del Inventario (RD$)(Acumulado al día)")
        bal_pbi = (pb.dax("kpi", f'EVALUATE ROW("cxc", CALCULATE({pb._m("CxC RD$")}, {pb._igual(pb.INV, "FECHA", dia_bal)}), '
                                 f'"cxp", CALCULATE({pb._m("CxP RD$")}, {pb._igual(pb.INV, "FECHA", dia_bal)}), '
                                 f'"inv", CALCULATE(SUM({inv}), {pb._igual(pb.INV, "FECHA", dia_bal)}))') or [{}])[0]
        filas.append((f"CxC al {_fecha(dia_bal)}", bal_pbi.get("[cxc]"), bal_kpis.get("cxc")))
        filas.append((f"CxP al {_fecha(dia_bal)}", bal_pbi.get("[cxp]"), bal_kpis.get("cxp")))
        filas.append((f"Inventario al {_fecha(dia_bal)}", bal_pbi.get("[inv]"), bal_kpis.get("inv")))

    salida = []
    for que, en_pbi, en_kpis in filas:
        a, b = _num(en_pbi), _num(en_kpis)
        dif = _dif_pct(a, b)
        ok = en_pbi is not None and dif <= tolerancia
        salida.append({"que": que, "powerbi": a, "kpis": b, "dif_pct": round(dif, 2), "ok": ok})
        if not ok:
            problemas.append(f"{que}: Power BI {millones(a)} y KPIS {millones(b)} ({pct(dif)} de diferencia).")
    return {"corte": corte.isoformat(), "filas": salida, "problemas": problemas, "tolerancia": tolerancia}


def texto(resultado: dict) -> tuple[str, str]:
    """(titulo, texto) para la entrega o para contestar en el chat."""
    if resultado.get("error"):
        return ("KPIs: no pude revisar el cuadre",
                f"No pude comparar Power BI con KPIS: {resultado['error']}")
    corte = _fecha(date.fromisoformat(resultado["corte"]))
    lineas = [f"{f['que']}: {millones(f['powerbi'])}" + ("" if f["ok"] else f" en Power BI, {millones(f['kpis'])} en KPIS")
              for f in resultado["filas"]]
    if not resultado["problemas"]:
        return ("KPIs: Power BI y KPIS cuadran",
                f"Revisado hasta el {corte}, todo dentro del {pct(resultado['tolerancia'])}. " + "; ".join(lineas) + ".")
    atras = any("se quedo atras" in p or "no se sincroniza" in p for p in resultado["problemas"])
    titulo = "KPIs: Power BI se quedo atras" if atras else "KPIs: Power BI y KPIS no cuadran"
    return titulo, " ".join(resultado["problemas"]) + f" (Revisado hasta el {corte}.)"


# --------------------------------------------------------------------------
# Correr y avisar
# --------------------------------------------------------------------------

def _corto(error: Exception) -> str:
    return (str(error) or type(error).__name__)[:200]


def correr(hoy: date | None = None, ahora_rd: datetime | None = None, avisar: bool = True,
           ref: str | None = None) -> dict:
    """Compara, guarda el resultado del dia y, con `avisar`, se lo entrega a los suscritos
    cuando algo no cuadra (o siempre, con avisar_si_cuadra)."""
    from . import dispositivos, powerbi as pb

    ahora_rd = ahora_rd or datetime.now(pb.RD)
    hoy = hoy or ahora_rd.date()
    a = ajustes()
    try:
        resultado = comparar(hoy, ahora_rd, a["tolerancia"])
    except Exception as error:  # noqa: BLE001 - Power BI o KPIS caidos tambien es un aviso
        resultado = {"error": _corto(error)}
    resultado["revisado"] = ahora_rd.isoformat(timespec="minutes")
    hay_algo = bool(resultado.get("error") or resultado.get("problemas"))
    with basedatos.conexion() as con:
        con.execute("INSERT OR REPLACE INTO cuadre_kpis_corridas (dia, resultado, creado) VALUES (?, ?, ?)",
                    (hoy.isoformat(), json.dumps(resultado, ensure_ascii=False), resultado["revisado"]))
    if avisar and (hay_algo or a["avisar_si_cuadra"]):
        titulo, cuerpo = texto(resultado)
        for usuario_id in suscritos():
            if dispositivos.usuario_para(usuario_id) is None:
                continue   # ya no tiene acceso a Jarvis
            entrega.entregar(usuario_id, TIPO, titulo, cuerpo, ref=ref or hoy.isoformat(),
                             enlace=ENLACE, urgente=hay_algo)
    return resultado


def ultimo() -> dict | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT dia, resultado FROM cuadre_kpis_corridas ORDER BY dia DESC LIMIT 1").fetchone()
    return {"dia": fila["dia"], **json.loads(fila["resultado"])} if fila else None


def toca(ahora_rd: datetime) -> bool:
    """Si ya es la hora de hoy y todavia no se reviso hoy."""
    a = ajustes()
    if not a["activo"] or not suscritos():
        return False
    if ahora_rd.strftime("%H:%M") < a["hora"]:
        return False
    with basedatos.conexion() as con:
        return con.execute("SELECT 1 FROM cuadre_kpis_corridas WHERE dia = ?",
                           (ahora_rd.date().isoformat(),)).fetchone() is None


def una_vuelta(ahora_rd: datetime | None = None) -> bool:
    from . import powerbi as pb

    if not pb.configurado() or not _candado.acquire(blocking=False):
        return False
    try:
        ahora_rd = ahora_rd or datetime.now(pb.RD)
        if not toca(ahora_rd):
            return False
        correr(ahora_rd.date(), ahora_rd)
        entrega.mandar_pendientes()
        return True
    finally:
        _candado.release()


def arrancar() -> None:
    """Hilo de fondo. JARVIS_CUADRE_KPIS=0 lo apaga (interruptor de emergencia)."""
    if os.getenv("JARVIS_CUADRE_KPIS", "1").strip() == "0":
        print("  Cuadre de KPIs: apagado (JARVIS_CUADRE_KPIS=0).")
        return

    def vigilar() -> None:
        time.sleep(60)   # que el arranque termine primero
        while True:
            try:
                una_vuelta()
            except Exception as error:  # noqa: BLE001
                print(f"  AVISO: fallo la vuelta del cuadre de KPIs: {_corto(error)}")
            time.sleep(CADA)

    threading.Thread(target=vigilar, name="cuadre-kpis", daemon=True).start()


# --------------------------------------------------------------------------
# La herramienta (chat y voz de Jarvis)
# --------------------------------------------------------------------------

ACCIONES = ("ver", "suscribirme", "desuscribirme", "revisar_ahora", "encender", "apagar",
            "hora", "tolerancia", "avisar_si_cuadra")
SOLO_ADMIN = ("encender", "apagar", "hora", "tolerancia", "avisar_si_cuadra")


def _puede_ajustar(usuario_id: str) -> bool:
    from . import claves_propias, cuentas

    return claves_propias.es_superadmin(usuario_id) or cuentas.es_admin_org(usuario_id)


def _si_no(valor: str) -> bool:
    v = (valor or "").strip().lower()
    if v in ("si", "sí", "true", "1", "encender", "activar"):
        return True
    if v in ("no", "false", "0", "apagar", "desactivar"):
        return False
    raise ErrorCuadre("Para avisar_si_cuadra el valor es si o no.")


def manejar(accion: str, valor: str, usuario_id: str) -> str:
    accion = (accion or "").strip().lower()
    if accion not in ACCIONES:
        return f"Error: accion desconocida. Usa una de: {', '.join(ACCIONES)}."
    if not usuario_id:
        return "Error: no se quien eres; entra con tu cuenta."
    if accion in SOLO_ADMIN and not _puede_ajustar(usuario_id):
        return "Error: solo un administrador puede cambiar la hora, la tolerancia o apagar la alerta."
    try:
        if accion == "suscribirme":
            suscribir(usuario_id, True)
            return f"Listo: te aviso cada dia a las {ajustes()['hora']} (RD) si Power BI y KPIS no cuadran."
        if accion == "desuscribirme":
            suscribir(usuario_id, False)
            return "Listo: ya no te llega la alerta del cuadre de KPIs."
        if accion == "revisar_ahora":
            resultado = correr(avisar=False)
            titulo, cuerpo = texto(resultado)
            return f"{titulo}. {cuerpo}"
        if accion in ("encender", "apagar"):
            guardar_ajustes(activo=accion == "encender")
        elif accion == "hora":
            guardar_ajustes(hora=valor)
        elif accion == "tolerancia":
            guardar_ajustes(tolerancia=valor)
        elif accion == "avisar_si_cuadra":
            guardar_ajustes(avisar_si_cuadra=_si_no(valor))
    except ErrorCuadre as error:
        return f"Error: {error}"
    a = ajustes()
    yo = usuario_id in suscritos()
    previo = ultimo()
    resumen = ""
    if previo:
        titulo, _ = texto(previo)
        resumen = f" Ultima revision ({previo['dia']}): {titulo.removeprefix('KPIs: ')}."
    return (f"Alerta del cuadre Power BI contra KPIS: {'encendida' if a['activo'] else 'apagada'}, cada dia a las "
            f"{a['hora']} (RD), tolerancia {pct(a['tolerancia'])}, "
            f"{'avisa tambien cuando cuadra' if a['avisar_si_cuadra'] else 'avisa solo si algo no cuadra'}. "
            f"{'Estas suscrito' if yo else 'No estas suscrito'}; suscritos: {len(suscritos())}.{resumen}")
