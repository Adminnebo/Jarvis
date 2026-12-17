"""Vinculacion de aparatos (reloj, lentes) por codigo.

Cualquier Usuario ya logueado en Jarvis -por contrasena, por panel o por una
cuenta de organizacion- puede generar un codigo desde Integraciones y pasarlo
al aparato para vincularlo. El aparato lo canjea una sola vez por un token
propio, que manda como 'Authorization: Bearer <token>' en cada pedido; no
vuelve a pedir nada despues del primer vinculo.

Cada aparato es de una persona (decision de Ed, 2026-12-10): habla con su
memoria, sus herramientas y sus integraciones, y su gasto se le anota a ella y
a su organizacion con el margen, con el tipo del aparato como dispositivo.
Un token de aparato solo abre lo que el aparato necesita (acceso.RUTAS_DE_APARATOS).
"""

import hashlib
import secrets
import string
from datetime import datetime, timedelta, timezone

from . import acceso, basedatos, cuentas, supabase_sesion

VIGENCIA_CODIGO = timedelta(minutes=10)
ANOTAR_USO_CADA = timedelta(seconds=60)   # ultimo_uso: no se escribe en cada pedido
CONECTADO = timedelta(minutes=10)         # menos que esto desde el ultimo contacto: «conectado»
ORIGENES = {"aparato", "app", "cuentas"}

# Lo que se puede vincular, con el nombre que lleva si no se le pone otro.
TIPOS = {"reloj": "Reloj", "lentes": "Lentes"}

# Sin 0/O ni 1/I/L: se escriben a mano en la pantalla chica de un reloj.
_ALFABETO = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1IL")


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generar_codigo(usuario_id: str, tipo: str = "reloj") -> dict:
    """El codigo de vinculacion de esa persona para ese tipo de aparato.

    Si ya tiene uno vigente del mismo tipo, devuelve ese mismo (con el tiempo que
    le queda): pedirlo otra vez no invalida el que ya esta escrito en el reloj.
    Solo se crea uno nuevo si no tenia o si el que tenia vencio.
    """
    if tipo not in TIPOS:
        raise ValueError(f"No se vincula un aparato de tipo {tipo!r}.")
    ahora = _ahora()

    with basedatos.conexion() as con:
        fila = con.execute(
            "SELECT codigo, expira FROM codigos_vinculo WHERE usuario_id = ? AND tipo = ? "
            "ORDER BY expira DESC LIMIT 1",
            (usuario_id, tipo),
        ).fetchone()
        if fila is not None:
            quedan = int((datetime.fromisoformat(fila["expira"]) - ahora).total_seconds())
            if quedan > 0:
                return {"codigo": fila["codigo"], "tipo": tipo, "vence_en": quedan}

        codigo = "".join(secrets.choice(_ALFABETO) for _ in range(6))
        expira = ahora + VIGENCIA_CODIGO
        con.execute(
            "DELETE FROM codigos_vinculo WHERE usuario_id = ? AND (tipo = ? OR expira < ?)",
            (usuario_id, tipo, ahora.isoformat()),
        )
        con.execute(
            "INSERT INTO codigos_vinculo (codigo, usuario_id, expira, tipo) VALUES (?, ?, ?, ?)",
            (codigo, usuario_id, expira.isoformat(), tipo),
        )

    return {"codigo": codigo, "tipo": tipo, "vence_en": int(VIGENCIA_CODIGO.total_seconds())}


def vincular(codigo: str, nombre: str = "") -> tuple[str, str] | None:
    """Canjea un codigo por un token de dispositivo.

    De un solo uso: el codigo se borra al intentarlo, valga o no. Devuelve
    (usuario_id del dueno, token crudo) o None si no vale.
    """
    codigo = (codigo or "").strip().upper()
    if not codigo:
        return None

    with basedatos.conexion() as con:
        fila = con.execute(
            "SELECT usuario_id, expira, tipo FROM codigos_vinculo WHERE codigo = ?", (codigo,)
        ).fetchone()
        if fila is None:
            return None

        con.execute("DELETE FROM codigos_vinculo WHERE codigo = ?", (codigo,))

        if datetime.fromisoformat(fila["expira"]) < _ahora():
            return None

        usuario_id = fila["usuario_id"]
        tipo = fila["tipo"] if fila["tipo"] in TIPOS else "reloj"
        token = secrets.token_urlsafe(32)
        id_dispositivo = secrets.token_hex(8)
        nombre_final = (nombre or "").strip()[:60] or TIPOS[tipo]
        ahora = _ahora().isoformat()
        con.execute(
            "INSERT INTO dispositivos (id, usuario_id, nombre, token_hash, creado, tipo, ultimo_uso) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (id_dispositivo, usuario_id, nombre_final, _hash_token(token), ahora, tipo, ahora),
        )
        _anotar(con, usuario_id, id_dispositivo, nombre_final, tipo, "vinculado", "aparato", None)

    return usuario_id, token


def aparato_de_token(token: str) -> tuple[acceso.Usuario, dict] | None:
    """(dueno, {id, tipo, nombre, version_code, version_nombre}) del aparato que manda este
    token, o None si no vale. La version es la de la app del reloj (reloj_version.py)."""
    if not token:
        return None

    hash_token = _hash_token(token)
    with basedatos.conexion() as con:
        fila = con.execute(
            "SELECT id, usuario_id, nombre, tipo, version_code, version_nombre, ultimo_uso FROM dispositivos "
            "WHERE token_hash = ?", (hash_token,)
        ).fetchone()
        if fila is None:
            return None
        # El ultimo contacto (Integraciones y Cuentas lo muestran): como mucho una escritura por minuto.
        ahora = _ahora()
        if not fila["ultimo_uso"] or fila["ultimo_uso"] < (ahora - ANOTAR_USO_CADA).isoformat():
            con.execute("UPDATE dispositivos SET ultimo_uso = ? WHERE token_hash = ?", (ahora.isoformat(), hash_token))

    usuario = _usuario_para(fila["usuario_id"])
    if usuario is None:
        return None
    tipo = fila["tipo"] if fila["tipo"] in TIPOS else "reloj"   # los de antes no tenian tipo
    return usuario, {"id": fila["id"], "tipo": tipo, "nombre": fila["nombre"],
                     "version_code": fila["version_code"], "version_nombre": fila["version_nombre"]}


def usuario_de_token(token: str) -> acceso.Usuario | None:
    """El dueno del aparato que manda este token, o None si no vale."""
    hallado = aparato_de_token(token)
    return hallado[0] if hallado else None


def _usuario_para(usuario_id: str) -> acceso.Usuario | None:
    """Resuelve al dueno de un dispositivo, sea cual sea el origen de su cuenta.

    Si le quitaron el acceso (borraron la cuenta, la variable de entorno, el
    permiso del panel) esto devuelve None y el reloj queda sin servicio, igual
    que le pasaria a su cookie del navegador.
    """
    crudo = cuentas.id_crudo(usuario_id)
    if crudo is not None:
        return cuentas.usuario_de_id(crudo)

    if usuario_id.startswith(supabase_sesion.PREFIJO):
        uuid = usuario_id[len(supabase_sesion.PREFIJO):]
        perfil = supabase_sesion.perfil_cacheado(uuid)
        return supabase_sesion.usuario_de_perfil(perfil) if perfil else None

    return acceso.usuario_de_id(usuario_id)


def usuario_para(usuario_id: str) -> acceso.Usuario | None:
    """Publico: el revisor de avisos lo usa para saber si alguien sigue teniendo acceso."""
    return _usuario_para(usuario_id)


def _minutos_desde(momento: str | None) -> int | None:
    if not momento:
        return None
    try:
        return max(0, int((_ahora() - datetime.fromisoformat(momento)).total_seconds() // 60))
    except ValueError:
        return None


def _con_estado(fila) -> dict:
    """La fila con «minutos» desde el ultimo contacto y «conectado» (menos de 10 min)."""
    d = dict(fila)
    d["minutos"] = _minutos_desde(d.get("ultimo_uso"))
    d["conectado"] = d["minutos"] is not None and d["minutos"] * 60 < CONECTADO.total_seconds()
    return d


def dispositivos_de(usuario_id: str) -> list[dict]:
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT id, nombre, COALESCE(tipo, 'reloj') AS tipo, creado, ultimo_uso, version_code, version_nombre "
            "FROM dispositivos "
            "WHERE usuario_id = ? ORDER BY creado",
            (usuario_id,),
        ).fetchall()
    return [_con_estado(fila) for fila in filas]


def _anotar(con, usuario_id: str, id_dispositivo: str, nombre: str, tipo: str, accion: str, origen: str,
            actor: str | None) -> None:
    con.execute(
        "INSERT INTO dispositivos_historial (usuario_id, dispositivo_id, nombre, tipo, accion, origen, actor, cuando) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (usuario_id, id_dispositivo, nombre, tipo, accion, origen, actor, _ahora().isoformat()))


def revocar(usuario_id: str, id_dispositivo: str, origen: str = "app", actor: str | None = None) -> bool:
    """Lo borra y anota quien: origen «aparato» (el propio reloj), «app» (Integraciones) o
    «cuentas» (un superadmin, actor = su id)."""
    origen = origen if origen in ORIGENES else "app"
    with basedatos.conexion() as con:
        fila = con.execute("SELECT nombre, COALESCE(tipo, 'reloj') AS tipo FROM dispositivos WHERE id = ? AND usuario_id = ?",
                           (id_dispositivo, usuario_id)).fetchone()
        cursor = con.execute(
            "DELETE FROM dispositivos WHERE id = ? AND usuario_id = ?",
            (id_dispositivo, usuario_id),
        )
        if cursor.rowcount > 0 and fila is not None:
            _anotar(con, usuario_id, id_dispositivo, fila["nombre"], fila["tipo"], "desvinculado", origen, actor)
    return cursor.rowcount > 0


def historial(usuario_id: str, limite: int = 10) -> list[dict]:
    """Los ultimos vinculos y desvinculos de esta persona, el mas nuevo primero."""
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT dispositivo_id, nombre, tipo, accion, origen, actor, cuando FROM dispositivos_historial "
            "WHERE usuario_id = ? ORDER BY cuando DESC, id DESC LIMIT ?", (usuario_id, limite)).fetchall()
    return [dict(f) for f in filas]


def historiales(limite: int = 5) -> dict[str, list[dict]]:
    """Los de todos (pestana Cuentas): los ultimos `limite` de cada persona."""
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT usuario_id, dispositivo_id, nombre, tipo, accion, origen, actor, cuando FROM dispositivos_historial "
            "ORDER BY cuando DESC, id DESC").fetchall()
    salida: dict[str, list[dict]] = {}
    for f in filas:
        lista = salida.setdefault(f["usuario_id"], [])
        if len(lista) < limite:
            lista.append({k: f[k] for k in f.keys() if k != "usuario_id"})
    return salida
