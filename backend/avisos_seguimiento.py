"""«Sigue sin respuesta»: un solo recordatorio de un correo importante que pide algo y nadie contesto.

Se anota al crear el aviso (avisos_texto dice si alguien espera respuesta). A las horas que eligio la
persona (Integraciones › Avisos; 0 = apagado), y siempre dentro de su horario laboral, se mira el hilo:
si contesto cualquiera que no sea quien escribio, no se dice nada; si no, sale un aviso, una vez por
correo. Si el hilo no se puede leer se intenta un par de veces y se deja: nunca se afirma sin mirar.
No gasta IA: el texto sale del aviso original.
"""

import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import avisos, avisos_texto, basedatos, push_firebase

HORAS_DEFECTO = 4
OPCIONES = (0, 2, 4, 8, 24)
CADA = 300
MAX_INTENTOS = 3
REINTENTO = timedelta(minutes=30)


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def cuando_toca(desde: datetime, horas: int, horario: dict) -> datetime:
    """`horas` despues, o el primer momento laborable si eso cae de noche o en dia libre."""
    local = (desde + timedelta(hours=horas)).astimezone(ZoneInfo(horario["zona"]))
    if not horario["dias"]:
        return local.astimezone(timezone.utc)
    h, m = map(int, horario["inicio"].split(":"))
    entrada = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if local.isoweekday() in horario["dias"]:
        if local < entrada:
            return entrada.astimezone(timezone.utc)
        if local.strftime("%H:%M") < horario["fin"]:
            return local.astimezone(timezone.utc)
    entrada += timedelta(days=1)
    while entrada.isoweekday() not in horario["dias"]:
        entrada += timedelta(days=1)
    return entrada.astimezone(timezone.utc)


def programar(usuario_id: str, app: str, correo: dict, hilo: str | None, ref: str, ayuda: dict | None) -> bool:
    """Anota el seguimiento de un aviso recien creado. El ultimo correo de un hilo reemplaza al anterior."""
    from . import integraciones

    horas = integraciones.reglas(usuario_id)["seguimiento_horas"]
    if not (horas and hilo and app in ("gmail", "outlook") and (ayuda or {}).get("espera")
            and avisos_texto.encendida(usuario_id)):
        return False
    recibido = avisos_texto.momento(correo.get("cuando"))
    if recibido.year == 1970:
        recibido = _ahora()
    toca = cuando_toca(max(recibido, _ahora() - timedelta(hours=horas)), horas, integraciones.horario(usuario_id))
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO avisos_seguimiento (usuario_id, app, hilo, ref, desde, revisar_en) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (usuario_id, app, hilo) DO UPDATE SET ref = excluded.ref, desde = excluded.desde, "
            "revisar_en = excluded.revisar_en, estado = 'pendiente', intentos = 0",
            (usuario_id, app, hilo, ref, recibido.isoformat(timespec="seconds"), toca.isoformat(timespec="seconds")))
    return True


def anotado(usuario_id: str, app: str, hilo: str | None, ref: str) -> bool:
    with basedatos.conexion() as con:
        return con.execute("SELECT 1 FROM avisos_seguimiento WHERE usuario_id = ? AND app = ? AND hilo = ? AND ref = ?",
                           (usuario_id, app, hilo, ref)).fetchone() is not None


def _cerrar(f: dict, estado: str) -> None:
    with basedatos.conexion() as con:   # por ref: si mientras tanto llego otro correo al hilo, ese sigue pendiente
        con.execute("UPDATE avisos_seguimiento SET estado = ? WHERE usuario_id = ? AND app = ? AND hilo = ? AND ref = ?",
                    (estado, f["usuario_id"], f["app"], f["hilo"], f["ref"]))


def _mover(f: dict, para: datetime, intentos: int) -> None:
    with basedatos.conexion() as con:
        con.execute("UPDATE avisos_seguimiento SET revisar_en = ?, intentos = ? "
                    "WHERE usuario_id = ? AND app = ? AND hilo = ? AND ref = ?",
                    (para.isoformat(timespec="seconds"), intentos, f["usuario_id"], f["app"], f["hilo"], f["ref"]))


def revisar(f: dict) -> str:
    """Mira un seguimiento que ya toca. Devuelve en que quedo."""
    from . import dispositivos, integraciones

    usuario_id = f["usuario_id"]
    regla = integraciones.reglas(usuario_id)
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM avisos WHERE usuario_id = ? AND app = ? AND ref = ?",
                           (usuario_id, f["app"], f["ref"])).fetchone()
    if (fila is None or fila["voto"] == -1 or not regla["activo"] or not regla["seguimiento_horas"]
            or not avisos_texto.encendida(usuario_id) or dispositivos.usuario_para(usuario_id) is None):
        _cerrar(f, "cancelado")
        return "cancelado"
    toca = cuando_toca(_ahora(), 0, integraciones.horario(usuario_id))
    if toca > _ahora() + timedelta(minutes=1):   # el servidor estuvo apagado y ya es de noche
        _mover(f, toca, f["intentos"])
        return "pendiente"

    de = avisos_texto.direccion(fila["remitente"])
    try:
        mensajes = avisos_texto.mensajes_del_hilo(usuario_id, f["app"], f["hilo"])
        if not any(m["correo"] == de for m in mensajes):
            raise ValueError("el correo ya no esta en el hilo")
    except Exception as error:  # noqa: BLE001 - sin leerlo no se afirma nada
        print(f"  AVISO: seguimiento sin leer el hilo: {type(error).__name__}")
        if f["intentos"] + 1 >= MAX_INTENTOS:
            _cerrar(f, "sin_leer")
            return "sin_leer"
        _mover(f, _ahora() + REINTENTO, f["intentos"] + 1)
        return "pendiente"
    desde = avisos_texto.momento(f["desde"])
    if any(avisos_texto.de_otra_persona(m, de) and avisos_texto.momento(m["cuando"]) > desde for m in mensajes):
        _cerrar(f, "contestado")
        return "contestado"

    _cerrar(f, "avisado")   # antes de avisar: si algo falla despues, no se repite
    ayuda = recordatorio(dict(fila), desde, integraciones.horario(usuario_id)["zona"],
                         avisos_texto.nombre_de_pila(dispositivos.usuario_para(usuario_id)))
    if avisos.crear(usuario_id, f"seg:{f['ref']}", f["hilo"], fila["remitente"], fila["asunto"],
                    ayuda["texto"], app=f["app"], ayuda=ayuda):
        with basedatos.conexion() as con:   # uno solo sin ver: el recordatorio
            con.execute("UPDATE avisos SET visto = 1 WHERE usuario_id = ? AND app = ? AND hilo = ? AND tipo = 'correo' "
                        "AND ref != ? AND sale IS NULL", (usuario_id, f["app"], f["hilo"], f"seg:{f['ref']}"))
        push_firebase.senal(usuario_id, nuevo=False)
    return "avisado"


def recordatorio(fila: dict, desde: datetime, zona: str, nombre: str) -> dict:
    """La ayuda del recordatorio: que sigue sin respuesta y, debajo, los hechos que ya se contaron. El consejo de
    entonces no se repite: puede haber cambiado."""
    original = avisos.leer_ayuda(fila["ayuda"]) or {}
    local, hoy = desde.astimezone(ZoneInfo(zona)), _ahora().astimezone(ZoneInfo(zona)).date()
    dia = {0: "hoy", 1: "ayer"}.get((hoy - local.date()).days, f"el {local:%d/%m}")
    quien = avisos.remitente_corto(fila["remitente"]) or "quien escribe"
    hechos = (original.get("texto") or fila["resumen"] or fila["asunto"] or "").split("\n\n")[0]
    if nombre and hechos.startswith(f"{nombre}, "):
        hechos = hechos[len(nombre) + 2:]
        hechos = hechos[:1].upper() + hechos[1:]
    apertura = f"esto sigue sin respuesta: {quien} escribió {dia} a las {local:%H:%M} y todavía no le ha contestado nadie."
    apertura = f"{nombre}, {apertura}" if nombre else apertura[:1].upper() + apertura[1:]
    return {"texto": f"{apertura}\n\n{hechos}".strip(), "borrador": original.get("borrador") or "", "espera": False}


def una_vuelta() -> None:
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute(
            "SELECT * FROM avisos_seguimiento WHERE estado = 'pendiente' AND revisar_en <= ? ORDER BY revisar_en LIMIT 50",
            (_ahora().isoformat(timespec="seconds"),))]
    for f in filas:
        try:
            revisar(f)
        except Exception as error:  # noqa: BLE001 - uno roto no frena a los demas
            print(f"  AVISO: fallo un seguimiento de {f['usuario_id']}: {type(error).__name__}")


def arrancar() -> None:
    def vigilar() -> None:
        while True:
            try:
                una_vuelta()
            except Exception as error:  # noqa: BLE001
                print(f"  AVISO: fallo el seguimiento de correos: {type(error).__name__}")
            time.sleep(CADA)

    threading.Thread(target=vigilar, name="avisos-seguimiento", daemon=True).start()
