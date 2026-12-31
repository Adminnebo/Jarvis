"""Cuando el WhatsApp de alguien dice «conectado» pero sus mensajes no llegan.

La libreria de Evolution (Baileys hasta 7.0.0) tiene un fallo conocido: WhatsApp retiene la cola de
mensajes si no se le confirma un estado («status») o si hay mas de 100 cosas pendientes. La conexion
sigue «open», se cae y vuelve sola cada 50 min, y en cada vuelta sueltan unos pocos mensajes con
horas de retraso (WhiskeySockets/Baileys #2858 y #2954, arreglados en 7.2.0). Reconectar no lo cura;
volver a vincular si, y el arreglo de verdad es actualizar Evolution a 2.4.0 o mas nuevo.

La señal, sin preguntarle nada a nadie: un mensaje que se mando ANTES de una conexion que ya tuvo
tiempo de entregarlo, y que aun asi llega despues. Una noche callada no la da (no llega nada), ni un
corte normal (lo pendiente llega todo al volver). Se piden MINIMO mensajes asi sin que entre ninguno
en vivo: uno suelto puede ser uno que no se pudo descifrar y el otro telefono reenvio tarde.

Limite: mientras no llegue ningun mensaje atrasado no se puede saber. Para ese rato, Integraciones
dice desde cuando no entra nada (resumen).

Solo mira y avisa: no reinicia ni toca ninguna conexion.
"""

import time
from datetime import datetime, timezone

from . import avisos, basedatos

EN_VIVO = 120        # segundos: llego cuando se mando
TARDE = 15 * 60
ENTREGA = 5 * 60     # lo que se le da a una conexion recien abierta para soltar lo pendiente
MINIMO = 3
CALLADO = 2 * 3600   # desde cuando Integraciones dice «sin mensajes desde...»


def _fila(con, usuario_id: str) -> dict | None:
    f = con.execute("SELECT * FROM whatsapp_salud WHERE usuario_id = ?", (usuario_id,)).fetchone()
    return dict(f) if f else None


def olvidar(usuario_id: str) -> None:
    """Se desvinculo: lo de la conexion anterior ya no dice nada."""
    with basedatos.conexion() as con:
        con.execute("DELETE FROM whatsapp_salud WHERE usuario_id = ?", (usuario_id,))


def abierta(usuario_id: str) -> None:
    """Evolution dijo «open» (al vincular, y cada vez que la conexion se cae y vuelve)."""
    ahora = time.time()
    with basedatos.conexion() as con:
        f = _fila(con, usuario_id)
        if not f:
            con.execute("INSERT INTO whatsapp_salud (usuario_id, vinculada, abierta) VALUES (?, ?, ?)",
                        (usuario_id, ahora, ahora))
        elif ahora - f["abierta"] > ENTREGA:   # dos «open» seguidos son la misma conexion
            con.execute("UPDATE whatsapp_salud SET anterior = abierta, abierta = ? WHERE usuario_id = ?",
                        (ahora, usuario_id))


def mensaje(usuario_id: str, momento) -> None:
    """Entro un mensaje (de cualquier chat, suyo o no) que se mando en `momento` (epoch)."""
    try:
        mandado = float(momento)
    except (TypeError, ValueError):
        return
    ahora = time.time()
    with basedatos.conexion() as con:
        f = _fila(con, usuario_id)
        if not f:
            return   # todavia no se ha visto ninguna conexion: no hay con que comparar
        if ahora - mandado <= EN_VIVO:
            # Recien reconectada tambien suelta lo ultimo: solo cuenta como sana si ya llevaba un rato.
            sana = ahora - f["abierta"] > EN_VIVO or not f["tarde"]
            con.execute("UPDATE whatsapp_salud SET ultimo = ?, tarde = ?, avisado = ? WHERE usuario_id = ?",
                        (ahora, 0 if sana else f["tarde"], 0 if sana else f["avisado"], usuario_id))
            return
        debio = f["abierta"] if ahora - f["abierta"] > ENTREGA else f["anterior"]
        if (ahora - mandado < TARDE or not debio or mandado <= f["vinculada"]   # lo de antes es historial
                or mandado + EN_VIVO > debio):
            return
        tarde = f["tarde"] + 1
        avisar = tarde >= MINIMO and not f["avisado"]
        con.execute("UPDATE whatsapp_salud SET tarde = ?, avisado = ? WHERE usuario_id = ?",
                    (tarde, int(f["avisado"] or avisar), usuario_id))
    if avisar:
        print("  WhatsApp: una conexion dice «open» pero los mensajes llegan con retraso; se avisa a la persona")
        avisos.crear(usuario_id, f"pegado-wa-{int(ahora)}", None, "WhatsApp", "Vuelve a vincular tu WhatsApp",
                     "Tu WhatsApp dice conectado, pero los mensajes le llegan a Jarvis con mucho retraso. En tu "
                     "telefono: WhatsApp › Dispositivos vinculados, cierra la sesion de Jarvis. Despues conectalo "
                     "de nuevo en Integraciones.", tipo="sistema", app="whatsapp")


def resumen(usuario_id: str) -> dict | None:
    """Para Integraciones: {pegada, desde}. desde: el ultimo mensaje que entro en vivo, si hace rato
    (None si no). None = todo normal o no se sabe."""
    with basedatos.conexion() as con:
        f = _fila(con, usuario_id)
    if not f:
        return None
    pegada = f["tarde"] >= MINIMO
    ultimo = f["ultimo"] or f["vinculada"]
    if not pegada and time.time() - ultimo < CALLADO:
        return None
    return {"pegada": pegada, "desde": datetime.fromtimestamp(ultimo, timezone.utc).isoformat(timespec="seconds")}
