"""Mensajes programados: «mandale a Lucas en 4 horas que ya llego el pedido».

La persona pide (por chat, dictado o voz en vivo) mandar un texto mas tarde a un chat de SU
WhatsApp que ya existe (el que conecto en Integraciones). Jarvis lo prepara, ella dice que si una
vez (o lo dicto tal cual) y queda guardado en la tabla mensajes_programados. Un hilo de fondo lo
manda a su hora por el mismo camino que «responder ya» (whatsapp_chats.enviar_texto: Evolution o
Zernio) y le avisa a la persona por entrega.entregar (campanita, telefono y web push):
«Le mande a Lucas: ...», o por que no salio.

Reglas:
- Solo chats que ya existen: Jarvis no empieza chats nuevos (el chat se busca con buscar_chats).
- Como mucho MAX_PENDIENTES por persona y MAX_DIAS hacia adelante.
- A lo sumo una vez: antes de mandar, la fila pasa de 'pendiente' a 'enviando' con un UPDATE
  condicionado (si otra vuelta u otro proceso ya la tomo, no se manda). Si el proceso se cae entre
  tomarla y anotar el resultado, no se reintenta: pasado ATASCADO_MIN queda 'fallido' con dudoso=1
  y se le avisa a la persona que revise el chat. Lo mismo si WhatsApp no contesto a tiempo.
- Si la hora se paso por mas de TARDE_MAX_MIN (el servidor estuvo apagado), no se manda un
  mensaje viejo: queda 'vencido' y se le avisa para que lo pida otra vez si todavia sirve.
- El texto es de un chat: lo ya resuelto se borra a los GUARDAR_DIAS.
"""

import math
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import basedatos, confirmacion, entrega

TIPO = "mensaje_programado"         # el tipo de las entregas (campanita/telefono)
ENLACE = "/#recordatorios"
MAX_PENDIENTES = 20
MAX_DIAS = 30
MAX_TEXTO = 2000
TARDE_MAX_MIN = 30
ATASCADO_MIN = 5                    # 'enviando' por mas de esto = el proceso se cayo a mitad
GUARDAR_DIAS = 30
VIGENCIA = 600                      # del borrador que espera el si
ABIERTOS = ("pendiente", "enviando")
ESTADOS = ("pendiente", "enviando", "enviado", "fallido", "cancelado", "vencido")
SOLO_EXISTENTES = ("Solo puedo programar mensajes a chats que ya existen en tu WhatsApp: no empiezo "
                   "chats nuevos. Busca el chat con buscar_chats y usa su id.")


class ErrorMensaje(Exception):
    """Algo que Jarvis le puede decir a la persona tal cual."""


@dataclass
class Borrador:
    conversacion: str
    destinatario: str
    texto: str
    enviar: datetime
    creado: float = field(default_factory=time.time)


_borradores: dict[str, Borrador] = {}
_candado = threading.Lock()
_candado_vuelta = threading.Lock()


# --------------------------------------------------------------------------
# Tiempo
# --------------------------------------------------------------------------

def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(momento: datetime) -> str:
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds")


def _de_iso(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


def _ahora_local(usuario_id: str) -> datetime:
    from . import recordatorios

    return datetime.now(recordatorios.zona_de(usuario_id))


def legible(usuario_id: str, momento: datetime) -> str:
    """'hoy a las 15:00', 'mañana a las 9:00'... en la zona de la persona."""
    from . import recordatorios

    return recordatorios.legible(momento, _ahora_local(usuario_id))


def _falta(momento: datetime) -> str:
    # Hacia arriba: las horas van en minutos justos y ahora trae segundos («en 4 horas» = 3 h 59 min 40 s).
    minutos = max(0, math.ceil((momento - _ahora()).total_seconds() / 60))
    if minutos < 1:
        return "ya mismo"
    if minutos < 60:
        return f"en {minutos} min"
    if minutos < 24 * 60:
        horas, resto = divmod(minutos, 60)
        return f"en {horas} h" + (f" {resto} min" if resto else "")
    dias = round(minutos / (24 * 60))
    return "en 1 día" if dias == 1 else f"en {dias} días"


def momento(usuario_id: str, cuando: str) -> datetime:
    """La frase («en 4 horas», «mañana a las 9», 2026-12-20 15:00) en la zona de la persona,
    con las mismas reglas que los recordatorios. ErrorMensaje si no se entiende o no cabe."""
    from . import recordatorios
    from .recordatorios_fechas import interpretar

    ahora = _ahora_local(usuario_id)
    hora_sin_hora = recordatorios._hora_manana(recordatorios.ajustes(usuario_id))  # noqa: SLF001
    resultado = interpretar(cuando or "", ahora, hora_sin_hora)
    if resultado is None:
        raise ErrorMensaje(f"No entendi cuando mandarlo: «{cuando}». Di algo como «en 4 horas», "
                           "«mañana a las 9» o 2026-12-20 15:00.")
    if resultado < ahora - timedelta(minutes=1):
        raise ErrorMensaje(f"Esa hora ya paso ({recordatorios.legible(resultado, ahora)}).")
    if resultado > ahora + timedelta(days=MAX_DIAS):
        raise ErrorMensaje(f"Eso es muy lejos: como mucho {MAX_DIAS} dias.")
    return resultado


# --------------------------------------------------------------------------
# Preparar y confirmar (una sola pregunta)
# --------------------------------------------------------------------------

def _limpio(texto: str) -> str:
    texto = (texto or "").strip()
    if not texto:
        raise ErrorMensaje("El mensaje no tiene texto.")
    if len(texto) > MAX_TEXTO:
        raise ErrorMensaje(f"El mensaje es muy largo: como mucho {MAX_TEXTO} letras.")
    return texto


def _abiertos(usuario_id: str) -> int:
    with basedatos.conexion() as con:
        return con.execute("SELECT COUNT(*) FROM mensajes_programados WHERE usuario_id = ? AND estado IN (?, ?)",
                           (usuario_id, *ABIERTOS)).fetchone()[0]


def _exigir_cupo(usuario_id: str) -> None:
    if _abiertos(usuario_id) >= MAX_PENDIENTES:
        raise ErrorMensaje(f"Ya tienes {MAX_PENDIENTES} mensajes programados esperando, que es el maximo. "
                           "Cancela alguno (ver_mensajes_programados) o espera a que salgan.")


def _destinatario(usuario_id: str, conversacion: str) -> str:
    from . import whatsapp_chats

    if not (conversacion or "").strip():
        raise ErrorMensaje(SOLO_EXISTENTES)
    try:
        return whatsapp_chats.destinatario(usuario_id, conversacion)
    except whatsapp_chats.ErrorChat as error:
        if "No encontre ese chat" in str(error):
            raise ErrorMensaje(f"No encontre ese chat en tu WhatsApp. {SOLO_EXISTENTES}") from error
        raise ErrorMensaje(str(error)) from error


def programar(usuario_id: str, conversacion: str, texto: str, cuando: str) -> str:
    """Prepara el mensaje (no lo guarda todavia) y devuelve el borrador para el si."""
    texto = _limpio(texto)
    enviar = momento(usuario_id, cuando)
    _exigir_cupo(usuario_id)
    nombre = _destinatario(usuario_id, conversacion)
    borrador = Borrador(conversacion.strip(), nombre, texto, enviar)
    with _candado:
        _borradores[usuario_id] = borrador
    return (f"Mensaje programado listo para {nombre} por WhatsApp, {legible(usuario_id, enviar)} "
            f"({_falta(enviar)}):\n\n{texto}\n\n"
            + confirmacion.al_preparar("confirmar_mensaje_programado").strip())


def pendiente_de(usuario_id: str, ahora: float | None = None) -> Borrador | None:
    """El borrador que espera el si (o None si no hay o ya vencio)."""
    ahora = time.time() if ahora is None else ahora
    with _candado:
        b = _borradores.get(usuario_id)
    return b if b is not None and ahora - b.creado <= VIGENCIA else None


def confirmar(usuario_id: str) -> str:
    with _candado:
        borrador = _borradores.pop(usuario_id, None)   # un "si" repetido no lo programa dos veces
    if borrador is None or time.time() - borrador.creado > VIGENCIA:
        raise ErrorMensaje("No hay un mensaje programado esperando el si (o pasaron mas de 10 minutos). "
                           "Preparalo de nuevo con programar_mensaje.")
    _exigir_cupo(usuario_id)
    id_msg = uuid.uuid4().hex[:8]
    ahora = _iso(_ahora())
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO mensajes_programados (id, usuario_id, conversacion, destinatario, texto, enviar, estado, "
            "clave, creado, actualizado) VALUES (?, ?, ?, ?, ?, ?, 'pendiente', ?, ?, ?)",
            (id_msg, usuario_id, borrador.conversacion, borrador.destinatario, borrador.texto,
             _iso(borrador.enviar), uuid.uuid4().hex, ahora, ahora))
    return (f"Listo: le mando a {borrador.destinatario} {legible(usuario_id, borrador.enviar)} por WhatsApp: "
            f"«{_corto(borrador.texto, 200)}». [id {id_msg}]")


# --------------------------------------------------------------------------
# Ver, cambiar y cancelar
# --------------------------------------------------------------------------

def _corto(texto: str, maximo: int) -> str:
    texto = re.sub(r"\s+", " ", texto or "").strip()
    return texto if len(texto) <= maximo else texto[: maximo - 1].rstrip() + "…"


def obtener(usuario_id: str, id_msg: str) -> dict | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM mensajes_programados WHERE id = ? AND usuario_id = ?",
                           ((id_msg or "").strip(), usuario_id)).fetchone()
    return dict(fila) if fila else None


def _publico(fila: dict, ahora_local: datetime) -> dict:
    from . import recordatorios

    return {"id": fila["id"], "destinatario": fila["destinatario"], "texto": fila["texto"],
            "enviar": fila["enviar"], "cuando_legible": recordatorios.legible(_de_iso(fila["enviar"]), ahora_local),
            "estado": fila["estado"], "error": fila["error"] or "", "dudoso": bool(fila["dudoso"]),
            "enviado": fila["enviado"]}


def listar(usuario_id: str, cuales: str = "pendientes", limite: int = 50) -> list[dict]:
    """pendientes: los que todavia no salen (el mas cercano primero); pasados: el resto."""
    if cuales == "pasados":
        filtro, orden = "estado NOT IN (?, ?)", "actualizado DESC"
    else:
        filtro, orden = "estado IN (?, ?)", "enviar ASC"
    with basedatos.conexion() as con:
        filas = con.execute(f"SELECT * FROM mensajes_programados WHERE usuario_id = ? AND {filtro} "
                            f"ORDER BY {orden} LIMIT ?", (usuario_id, *ABIERTOS, max(1, min(int(limite), 200))))
        filas = [dict(f) for f in filas]
    ahora_local = _ahora_local(usuario_id)
    return [_publico(f, ahora_local) for f in filas]


def _no_se_puede(fila: dict | None, que: str) -> ErrorMensaje:
    if fila is None:
        return ErrorMensaje("No encontre ese mensaje programado. Pide ver_mensajes_programados para tener el id.")
    motivo = {"enviando": "lo estoy mandando ahora mismo", "enviado": "ya salio",
              "cancelado": "ya estaba cancelado", "fallido": "no salio (fallo)",
              "vencido": "se paso la hora y no salio"}.get(fila["estado"], fila["estado"])
    return ErrorMensaje(f"No se puede {que}: {motivo}.")


def cancelar(usuario_id: str, id_msg: str) -> dict:
    id_msg = (id_msg or "").strip()
    with basedatos.conexion() as con:
        hecho = con.execute(
            "UPDATE mensajes_programados SET estado = 'cancelado', actualizado = ? "
            "WHERE id = ? AND usuario_id = ? AND estado = 'pendiente'",
            (_iso(_ahora()), id_msg, usuario_id)).rowcount == 1
    fila = obtener(usuario_id, id_msg)
    if not hecho:
        raise _no_se_puede(fila, "cancelar")
    return fila


def cambiar(usuario_id: str, id_msg: str, texto: str = "", cuando: str = "") -> str:
    """Otro texto y/o otra hora para uno que todavia no sale."""
    id_msg = (id_msg or "").strip()
    campos: dict = {}
    if (texto or "").strip():
        campos["texto"] = _limpio(texto)
    if (cuando or "").strip():
        campos["enviar"] = _iso(momento(usuario_id, cuando))
    if not campos:
        raise ErrorMensaje("Dime que cambio: el texto, la hora o los dos.")
    campos["actualizado"] = _iso(_ahora())
    asignar = ", ".join(f"{k} = ?" for k in campos)
    with basedatos.conexion() as con:
        hecho = con.execute(f"UPDATE mensajes_programados SET {asignar} "
                            "WHERE id = ? AND usuario_id = ? AND estado = 'pendiente'",
                            (*campos.values(), id_msg, usuario_id)).rowcount == 1
    fila = obtener(usuario_id, id_msg)
    if not hecho:
        raise _no_se_puede(fila, "cambiar")
    return (f"Cambiado: le mando a {fila['destinatario']} {legible(usuario_id, _de_iso(fila['enviar']))}: "
            f"«{_corto(fila['texto'], 200)}». [id {fila['id']}]")


# --------------------------------------------------------------------------
# Mandar a su hora
# --------------------------------------------------------------------------

def _pasar(id_msg: str, desde: str, hacia: str, **campos) -> bool:
    """Cambia el estado solo si sigue en `desde`. True si lo cambio esta llamada (y nadie mas)."""
    campos = {"estado": hacia, "actualizado": _iso(_ahora()), **campos}
    asignar = ", ".join(f"{k} = ?" for k in campos)
    with basedatos.conexion() as con:
        return con.execute(f"UPDATE mensajes_programados SET {asignar} WHERE id = ? AND estado = ?",
                           (*campos.values(), id_msg, desde)).rowcount == 1


def _quizas_salio(error: BaseException) -> bool:
    """WhatsApp no contesto a tiempo o corto la conexion a mitad: el mensaje pudo haber salido."""
    import httpx

    actual: BaseException | None = error
    while actual is not None:
        if isinstance(actual, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError,
                               httpx.RemoteProtocolError)):
            return True
        actual = actual.__cause__ or actual.__context__
    return False


def _hora(fila: dict) -> str:
    from . import recordatorios

    local = _de_iso(fila["enviar"]).astimezone(recordatorios.zona_de(fila["usuario_id"]))
    return f"{local.hour}:{local.minute:02d}"


def _avisar(fila: dict, titulo: str, texto: str, urgente: bool) -> None:
    try:
        entrega.entregar(fila["usuario_id"], TIPO, titulo, texto, f"{fila['id']}:{fila['estado_aviso']}",
                         enlace=ENLACE, urgente=urgente)
    except Exception as error:  # noqa: BLE001 - el estado del mensaje ya quedo anotado
        print(f"  AVISO: mensajes programados: no se pudo avisar ({type(error).__name__})")


def _avisar_enviado(fila: dict) -> None:
    _avisar({**fila, "estado_aviso": "enviado"}, f"Le mandé a {fila['destinatario']}: «{_corto(fila['texto'], 120)}»",
            f"Tu mensaje programado para las {_hora(fila)} salió por WhatsApp.", urgente=False)


def _avisar_fallo(fila: dict, motivo: str, dudoso: bool) -> None:
    titulo = (f"No sé si le llegó el mensaje a {fila['destinatario']}" if dudoso
              else f"No le pude mandar el mensaje a {fila['destinatario']}")
    _avisar({**fila, "estado_aviso": "fallido"}, titulo,
            f"{motivo} El mensaje era: «{_corto(fila['texto'], 300)}»", urgente=True)


def _avisar_vencido(fila: dict, motivo: str) -> None:
    _avisar({**fila, "estado_aviso": "vencido"}, f"No le mandé el mensaje a {fila['destinatario']}: se pasó la hora",
            f"{motivo} El mensaje era: «{_corto(fila['texto'], 300)}»", urgente=True)


def _destrabar(ahora: datetime) -> None:
    """Los que quedaron 'enviando' porque el proceso se cayo a mitad: no se reintentan (podrian
    haber salido); quedan fallidos y dudosos, y la persona se entera para revisar el chat."""
    limite = _iso(ahora - timedelta(minutes=ATASCADO_MIN))
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute(
            "SELECT * FROM mensajes_programados WHERE estado = 'enviando' AND actualizado < ?", (limite,))]
    for fila in filas:
        motivo = (f"Jarvis se reinició justo mientras lo mandaba y no sé si salió. Revisa el chat con "
                  f"{fila['destinatario']} antes de mandarlo otra vez.")
        if _pasar(fila["id"], "enviando", "fallido", error=motivo, dudoso=1):
            _avisar_fallo(fila, motivo, dudoso=True)


def _mandar(fila: dict, ahora: datetime) -> bool:
    """Una fila que ya toca. True si salio."""
    from . import dispositivos, whatsapp_chats

    if dispositivos.usuario_para(fila["usuario_id"]) is None:
        _pasar(fila["id"], "pendiente", "fallido", error="Ya no tiene acceso a Jarvis.")
        return False   # sin acceso no se manda nada a su nombre (ni se le avisa)
    tarde = ahora - _de_iso(fila["enviar"])
    if tarde > timedelta(minutes=TARDE_MAX_MIN):
        motivo = (f"Era para {legible(fila['usuario_id'], _de_iso(fila['enviar']))} y Jarvis no pudo mandarlo "
                  f"a tiempo (estuvo apagado o reiniciándose). No lo mandé tan tarde: si todavía sirve, "
                  "pídemelo otra vez.")
        if _pasar(fila["id"], "pendiente", "vencido", error=motivo):
            _avisar_vencido(fila, motivo)
        return False
    if not _pasar(fila["id"], "pendiente", "enviando"):
        return False   # otra vuelta u otro proceso ya lo tomo, o lo cancelaron justo ahora
    try:
        whatsapp_chats.enviar_texto(fila["usuario_id"], fila["conversacion"], fila["texto"], fila["clave"])
    except Exception as error:  # noqa: BLE001 - cualquier fallo se anota y se avisa; no se reintenta
        dudoso = _quizas_salio(error) or not isinstance(error, whatsapp_chats.ErrorChat)
        if dudoso:
            motivo = (f"WhatsApp no respondió bien al mandarlo y no sé si salió. Revisa el chat con "
                      f"{fila['destinatario']} antes de mandarlo otra vez.")
        else:
            motivo = str(error).strip()
            if not motivo.endswith("."):
                motivo += "."
        _pasar(fila["id"], "enviando", "fallido", error=motivo, dudoso=int(dudoso))
        _avisar_fallo(fila, motivo, dudoso)
        return False
    _pasar(fila["id"], "enviando", "enviado", enviado=_iso(_ahora()))
    _avisar_enviado(fila)
    return True


def revisar(ahora: datetime | None = None) -> int:
    """Manda lo que ya toca. Devuelve cuantos salieron."""
    ahora = ahora or _ahora()
    _destrabar(ahora)
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute(
            "SELECT * FROM mensajes_programados WHERE estado = 'pendiente' AND enviar <= ? ORDER BY enviar",
            (_iso(ahora),))]
    enviados = 0
    for fila in filas:
        try:
            enviados += _mandar(fila, ahora)
        except Exception as error:  # noqa: BLE001 - uno roto no frena a los demas
            print(f"  AVISO: mensajes programados: fallo {fila['id']}: {type(error).__name__}")
    return enviados


def podar(ahora: datetime | None = None) -> None:
    """Lo ya resuelto (y su texto) se borra a los GUARDAR_DIAS."""
    limite = _iso((ahora or _ahora()) - timedelta(days=GUARDAR_DIAS))
    with basedatos.conexion() as con:
        con.execute("DELETE FROM mensajes_programados WHERE estado NOT IN (?, ?) AND actualizado < ?",
                    (*ABIERTOS, limite))


def una_vuelta() -> None:
    if not _candado_vuelta.acquire(blocking=False):
        return
    try:
        revisar()
        podar()
    finally:
        _candado_vuelta.release()


def cada() -> int:
    try:
        return max(5, int(os.getenv("JARVIS_MENSAJES_CADA", "20")))
    except ValueError:
        return 20


def arrancar() -> None:
    """Siempre (aunque WhatsApp no este configurado): asi lo que quede pendiente igual se resuelve
    y la persona se entera si no pudo salir."""
    def vigilar() -> None:
        time.sleep(15)   # que el arranque termine primero
        while True:
            try:
                una_vuelta()
            except Exception as error:  # noqa: BLE001
                print(f"  AVISO: mensajes programados: {type(error).__name__}: {error}")
            time.sleep(cada())

    threading.Thread(target=vigilar, name="mensajes-programados", daemon=True).start()
