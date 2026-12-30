"""Jarvis pasivo: entregarle algo a una persona por los canales que ella eligio.

Lo usan el resumen «Al día» (al_dia.py) y los recordatorios. Un solo camino para todo:

- campanita: una fila en `avisos` (app 'jarvis') con el mismo id de la entrega;
- telefono: el servicio de notificaciones del APK (avisos_telefono.py) lee las entregas
  con telefono=1 sin ver, y sale un Web Push a los navegadores suscritos (push_web.py:
  iPhone con la app de inicio, escritorio).

Por WhatsApp no sale nada (decision de Ed, 2026-12-30): Jarvis no tiene un numero propio.

Idempotente por (usuario_id, tipo, ref): la misma ref otra vez no entrega nada.
Una entrega queda vista al tocarla en la campanita, en el telefono o en «Al día».
"""

import uuid
from datetime import datetime, timedelta, timezone

from . import basedatos

CANALES_DEFECTO = {"app": True, "telefono": True}
MAX_TITULO = 200
MAX_TEXTO = 1000
PREFIJO = "jv"   # los ids de entrega: la web y el APK los distinguen de los avisos de correo/WhatsApp
TIPO_PRUEBA = "prueba"   # «Probar aviso» de Integraciones: solo al telefono de quien la pide
PRUEBA_VIGENTE = timedelta(minutes=30)   # despues se quita sola de la barra
PRUEBA_REPETIDA = timedelta(seconds=15)  # tocar el boton dos veces seguidas no manda dos

def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(momento: datetime) -> str:
    return momento.isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Canales
# --------------------------------------------------------------------------

def canales(usuario_id: str) -> dict:
    """{"app": bool, "telefono": bool}. Sin fila, los de por defecto."""
    with basedatos.conexion() as con:
        fila = con.execute("SELECT app, telefono FROM entrega_canales WHERE usuario_id = ?",
                           (usuario_id,)).fetchone()
    if fila is None:
        return dict(CANALES_DEFECTO)
    return {"app": bool(fila["app"]), "telefono": bool(fila["telefono"])}


def guardar_canales(usuario_id: str, app=None, telefono=None) -> dict:
    """Cambia los que vengan (None = como estaba)."""
    actual = canales(usuario_id)
    for clave, valor in (("app", app), ("telefono", telefono)):
        if valor is not None:
            actual[clave] = bool(valor)
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO entrega_canales (usuario_id, app, telefono, actualizado) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (usuario_id) DO UPDATE SET app = excluded.app, telefono = excluded.telefono, "
            "actualizado = excluded.actualizado",
            (usuario_id, int(actual["app"]), int(actual["telefono"]), _iso(_ahora())))
    return actual


# --------------------------------------------------------------------------
# Entregar
# --------------------------------------------------------------------------

def entregar(usuario_id: str, tipo: str, titulo: str, texto: str, ref: str,
             enlace: str | None = None, urgente: bool = False) -> str | None:
    """Deliver one item to the user through their enabled channels (in-app feed/bell,
    phone notification). Idempotent per (usuario_id, tipo, ref):
    a repeated ref returns None and delivers nothing. Returns the item id."""
    if not usuario_id or not tipo or not ref:
        raise ValueError("entregar necesita usuario_id, tipo y ref")
    titulo = (titulo or "").strip()[:MAX_TITULO] or "Jarvis"
    texto = (texto or "").strip()[:MAX_TEXTO]
    c = canales(usuario_id)
    id_entrega = PREFIJO + uuid.uuid4().hex[:10]
    creado = _iso(_ahora())
    with basedatos.conexion() as con:
        nueva = con.execute(
            "INSERT OR IGNORE INTO entregas (id, usuario_id, tipo, ref, titulo, texto, enlace, urgente, creado, "
            "app, telefono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (id_entrega, usuario_id, tipo, ref, titulo, texto, enlace, int(bool(urgente)), creado,
             int(c["app"]), int(c["telefono"]))).rowcount == 1
        if not nueva:
            return None
        if c["app"]:
            # La campanita: mismo id, asi marcarla vista marca la entrega (y quita la del telefono).
            con.execute(
                "INSERT OR IGNORE INTO avisos (id, usuario_id, app, ref, hilo, remitente, asunto, resumen, tipo, "
                "creado, whatsapp) VALUES (?, ?, 'jarvis', ?, ?, ?, ?, ?, ?, ?, 'no_aplica')",
                (id_entrega, usuario_id, f"{tipo}:{ref}"[:300], enlace, titulo, titulo, texto, tipo, creado))
    if c["telefono"]:
        # Web Push (push_web.py): el iPhone con la app de inicio y los navegadores que lo encendieron.
        # En el APK esto no existe: alli lo lee el servicio nativo (para_el_telefono).
        from . import push_firebase, push_web

        push_firebase.senal(usuario_id)   # el APK: que venga a buscarla ya
        push_web.avisar(usuario_id, {"id": id_entrega, "titulo": titulo, "texto": texto,
                                     "url": enlace if (enlace or "").startswith("/") else "/#aldia",
                                     "tag": id_entrega}, urgente=urgente)
    return id_entrega


# --------------------------------------------------------------------------
# Leer y marcar
# --------------------------------------------------------------------------

def obtener(usuario_id: str, id_entrega: str) -> dict | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM entregas WHERE id = ? AND usuario_id = ?",
                           (id_entrega, usuario_id)).fetchone()
    return dict(fila) if fila else None


def listar(usuario_id: str, tipo: str | None = None, limite: int = 50) -> list[dict]:
    filtro, parametros = "", [usuario_id]
    if tipo:
        filtro, parametros = " AND tipo = ?", [usuario_id, tipo]
    with basedatos.conexion() as con:
        filas = con.execute(f"SELECT * FROM entregas WHERE usuario_id = ?{filtro} ORDER BY creado DESC LIMIT ?",
                            (*parametros, limite)).fetchall()
    return [dict(f) for f in filas]


def marcar_visto(usuario_id: str, id_entrega: str) -> bool:
    """La entrega y su aviso de la campanita. True si la entrega existe."""
    with basedatos.conexion() as con:
        hecho = con.execute("UPDATE entregas SET visto = 1 WHERE id = ? AND usuario_id = ?",
                            (id_entrega, usuario_id)).rowcount == 1
        con.execute("UPDATE avisos SET visto = 1 WHERE id = ? AND usuario_id = ? AND app = 'jarvis'",
                    (id_entrega, usuario_id))
    return hecho


def para_el_telefono(usuario_id: str, dias: int = 2, maximo: int = 20) -> list[dict]:
    """Las entregas sin ver con canal telefono, en el formato de avisos_telefono.pendientes.

    Sin ver = ni la entrega ni su aviso de la campanita quedaron vistos. Las de prueba
    («Probar aviso») solo valen media hora: despues el telefono las quita de la barra."""
    ahora = _ahora()
    desde = _iso(ahora - timedelta(days=dias))
    desde_prueba = _iso(ahora - PRUEBA_VIGENTE)
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT e.id, e.titulo, e.texto, e.creado, e.tipo, e.enlace, e.ref FROM entregas e "
            "LEFT JOIN avisos a ON a.id = e.id AND a.usuario_id = e.usuario_id "
            "WHERE e.usuario_id = ? AND e.telefono = 1 AND e.visto = 0 AND COALESCE(a.visto, 0) = 0 "
            "AND e.creado >= ? AND (e.tipo != ? OR e.creado >= ?) ORDER BY e.creado DESC LIMIT ?",
            (usuario_id, desde, TIPO_PRUEBA, desde_prueba, maximo)).fetchall()
    # jid vacio: al tocarla, la web ve el id «jv…» y abre lo de Jarvis, no un chat.
    # clave: la misma que lleva lo que el telefono ya aviso con una alarma (telefono_programados.py).
    return [{"id": f["id"], "jid": "", "nombre": f["titulo"], "texto": str(f["texto"] or "")[:300],
             "creado": f["creado"], "canal": "jarvis", "tipo": f["tipo"], "clave": f"{f['tipo']}:{f['ref']}"}
            for f in filas]


# --------------------------------------------------------------------------
# «Probar aviso»
# --------------------------------------------------------------------------

def prueba_telefono(usuario_id: str) -> tuple[str, bool]:
    """«Probar aviso» (Integraciones › Avisos): una notificacion solo para el telefono de quien
    la pide, sin campanita y sin Web Push, aunque haya apagado el canal del
    telefono (es para ver si el telefono la recibe). Devuelve (id, nueva): tocar dos veces
    seguidas devuelve la de hace un momento."""
    if not usuario_id:
        raise ValueError("prueba_telefono necesita usuario_id")
    ahora = _ahora()
    with basedatos.conexion() as con:
        reciente = con.execute(
            "SELECT id FROM entregas WHERE usuario_id = ? AND tipo = ? AND visto = 0 AND creado >= ? "
            "ORDER BY creado DESC LIMIT 1", (usuario_id, TIPO_PRUEBA, _iso(ahora - PRUEBA_REPETIDA))).fetchone()
        if reciente:
            return reciente["id"], False
        id_entrega = PREFIJO + uuid.uuid4().hex[:10]
        con.execute(
            "INSERT INTO entregas (id, usuario_id, tipo, ref, titulo, texto, creado, app, telefono, whatsapp) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, 'no_aplica')",
            (id_entrega, usuario_id, TIPO_PRUEBA, id_entrega, "Prueba de Jarvis",
             "Si ves esto, los avisos de Jarvis llegan a este teléfono. Tócala para quitarla.", _iso(ahora)))
    from . import push_firebase

    push_firebase.senal(usuario_id)
    return id_entrega, True
