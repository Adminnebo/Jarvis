"""Lo que el telefono debe avisar a una hora que ya se sabe (APK v15, sin notificacion fija).

Desde la v15 la app no queda conectada en segundo plano (Ed: nada de notificaciones
permanentes). Lo que llega sin aviso previo (WhatsApp importantes) lo trae la revision de
cada 15 min. Pero lo que tiene hora se le da al telefono por adelantado, y el telefono pone
una alarma local exacta (AlarmManager, tambien con el telefono dormido):

- recordatorios pendientes (manuales, con lugar, salidas a reuniones con lugar): a su hora
  de aviso, con el mismo titulo y texto que armaria recordatorios.py;
- reuniones de Meet/Teams: los minutos antes que eligio la persona, con «HH:MM · titulo»
  (el resumen de los invitados lo agrega el servidor despues, por la revision);
- el «Al día»: a su hora mas 2 min el telefono pide la lista (el resumen lo escribe el
  servidor en ese momento; «buscar»: no hay texto de antemano).

Cada uno lleva una «clave» igual a la que tendra lo que entregue el servidor (tipo:ref de
entrega.py, app:ref del aviso de reunion): el telefono no muestra dos veces lo mismo.
Solo si la persona dejo encendido el canal del telefono.
"""

import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import basedatos, entrega

HORAS = 36             # cuanto por adelantado
MAXIMO = 40
AL_DIA_DESPUES_MIN = 2  # el servidor lo arma en el minuto: se pide un poco despues
CACHE_REUNIONES = 600   # segundos: no pedirle el calendario a Google/Outlook en cada revision

_cache: dict[str, tuple[float, list[dict]]] = {}
_candado = threading.Lock()


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds")


def programados(usuario_id: str, horas: int = HORAS, ahora: datetime | None = None) -> list[dict]:
    """[{clave, cuando (ISO UTC), titulo, texto, tipo, buscar}] de las proximas `horas`."""
    if not usuario_id or not entrega.canales(usuario_id)["telefono"]:
        return []
    ahora = ahora or _ahora()
    hasta = ahora + timedelta(hours=horas)
    salida = []
    for fuente in (_recordatorios, _reuniones, _al_dia):
        try:
            salida += fuente(usuario_id, ahora, hasta)
        except Exception as error:  # noqa: BLE001 - una fuente rota no frena a las demas
            print(f"  AVISO: programados del telefono ({fuente.__name__}) de {usuario_id}: {error}")
    salida = [p for p in salida if ahora < datetime.fromisoformat(p["cuando"]) <= hasta]
    salida.sort(key=lambda p: p["cuando"])
    return salida[:MAXIMO]


# --------------------------------------------------------------------------
# Recordatorios
# --------------------------------------------------------------------------

def _recordatorios(usuario_id: str, ahora: datetime, hasta: datetime) -> list[dict]:
    from . import recordatorios

    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute(
            "SELECT * FROM recordatorios WHERE usuario_id = ? AND estado = 'pendiente' AND avisar > ? AND avisar <= ? "
            # Los de tareas y correos tienen un tope por dia que se decide al entregarlos: por la revision.
            "AND origen NOT IN ('tareas', 'correo') ORDER BY avisar", (usuario_id, _iso(ahora), _iso(hasta)))]
    if not filas:
        return []
    aj = recordatorios.ajustes(usuario_id)
    zona = recordatorios.zona_de(usuario_id)
    salida = []
    for rec in filas:
        avisar = datetime.fromisoformat(rec["avisar"])
        titulo, texto = recordatorios._texto_aviso(rec, aj, avisar.astimezone(zona))
        salida.append({"clave": f"{recordatorios.TIPO}:{rec['id']}#{rec['avisos'] + 1}", "cuando": _iso(avisar),
                       "titulo": titulo, "texto": texto, "tipo": recordatorios.TIPO, "buscar": False})
    return salida


# --------------------------------------------------------------------------
# Reuniones de Meet/Teams (las mismas que avisa calendario.py)
# --------------------------------------------------------------------------

def olvidar_cache() -> None:
    with _candado:
        _cache.clear()


def _eventos_proximos(usuario_id: str, ahora: datetime, hasta: datetime) -> list[dict]:
    """[(proveedor, evento)] de las proximas horas, guardados unos minutos por persona."""
    from . import calendario

    with _candado:
        guardado = _cache.get(usuario_id)
        if guardado and time.monotonic() - guardado[0] < CACHE_REUNIONES:
            return guardado[1]
    eventos = []
    proveedores = calendario.conectados(usuario_id)
    if proveedores:
        zona = calendario._zona(usuario_id)
        for proveedor in proveedores:
            try:
                eventos += [(proveedor, e) for e in calendario._eventos(usuario_id, proveedor, ahora.astimezone(zona),
                                                                       hasta.astimezone(zona), zona)]
            except calendario.ErrorCalendario:
                continue   # desconectado o caido: el otro calendario sigue
    with _candado:
        _cache[usuario_id] = (time.monotonic(), eventos)
    return eventos


def _reuniones(usuario_id: str, ahora: datetime, hasta: datetime) -> list[dict]:
    from . import calendario

    eventos = _eventos_proximos(usuario_id, ahora, hasta)
    if not eventos:
        return []
    zona = calendario._zona(usuario_id)
    antes = timedelta(minutes=calendario.minutos_persona(usuario_id))
    salida = []
    for proveedor, e in eventos:
        if e.get("allDay") or e.get("status") == "cancelled" or not e.get("start") or not e.get("id"):
            continue
        yo = next((p for p in e.get("participants") or [] if p.get("self")), None)
        if yo and yo.get("status") == "declined":
            continue
        inicio = calendario._hora(e["start"], zona)
        # La misma ref que calendario._avisar: el aviso del servidor llega con esta clave.
        ref = f"reunion:{e['id']}@{e['start']}" if proveedor == "outlook" else f"reunion:g:{e['id']}@{e['start']}"
        titulo = e.get("title") or "Reunión"
        salida.append({"clave": f"{calendario.APP_AVISO[proveedor]}:{ref}", "cuando": _iso(inicio - antes),
                       "titulo": f"📅 {titulo}", "texto": f"{inicio:%H:%M} · {titulo}", "tipo": "reunion",
                       "buscar": False})
    return salida


# --------------------------------------------------------------------------
# «Al día»
# --------------------------------------------------------------------------

def _al_dia(usuario_id: str, ahora: datetime, hasta: datetime) -> list[dict]:
    from . import al_dia

    if usuario_id not in al_dia.personas():
        return []
    a = al_dia.ajustes(usuario_id)
    if not a["activo"]:
        return []
    zona = ZoneInfo(a["zona"])
    local = ahora.astimezone(zona)
    salida = []
    for dias in range(0, 3):
        dia = (local + timedelta(days=dias)).date()
        if dia.isoweekday() not in a["dias"]:
            continue
        for hora in a["horas"]:
            h, m = map(int, hora.split(":"))
            inicio = datetime(dia.year, dia.month, dia.day, h, m, tzinfo=zona)
            ref = f"{dia.isoformat()}T{hora}"
            if not (ahora < inicio <= hasta) or al_dia._existe(usuario_id, ref):
                continue
            salida.append({"clave": f"{al_dia.TIPO}:{ref}",
                           "cuando": _iso(inicio + timedelta(minutes=AL_DIA_DESPUES_MIN)),
                           "titulo": "Al día", "texto": "", "tipo": al_dia.TIPO, "buscar": True})
    return salida
