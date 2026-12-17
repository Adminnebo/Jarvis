"""La clave propia de Jarvis de cada persona y la pestaña «Cuentas» del superadmin.

Por qué existe (pedido de Ed, 2026-12-16): quien entra con el correo de los paneles usa
la contraseña de Supabase, y esa la conoce o la puede cambiar Nebo (crearon las
cuentas, administran el proyecto, tienen la service role). Cambiarla en Supabase no
arregla nada: Nebo la podría volver a fijar. Así que cada persona crea una clave SOLO
PARA JARVIS, que se guarda aquí como hash scrypt (no se puede revertir) y que nadie de
Nebo puede ver ni poner. Un superadmin solo puede obligar a crear una nueva o quitar el
acceso; nunca fijar una conocida.

Cómo queda el acceso de una cuenta (personas: ids `sb-` de los paneles y `u-` de las
cuentas de organización; las claves de variables de entorno y los puentes no entran):

- Sin marca y sin clave propia: exactamente como hoy.
- «Debe cambiar la clave»: entra con lo de siempre (la del panel) y solo ve la pantalla
  «Crea tu clave de Jarvis»; toda /api/* responde 403 {"codigo": "debe_cambiar_clave"}.
  Los aparatos vinculados (reloj, lentes) siguen andando: no usan la clave.
- Con clave propia: entra con su correo y ESA clave. La del panel ya no abre Jarvis (ni
  por /acceso/cuenta, ni por el botón del panel, ni en el widget sin su «pase»).
- Desactivada: no entra por ningún lado, aparatos incluidos.

Nada de esto se enciende solo: lo enciende un superadmin desde la pestaña Cuentas.
JARVIS_CLAVES_PROPIAS=apagado lo apaga entero (vuelve a como era antes), para una
emergencia.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
from datetime import datetime, timezone

from . import basedatos

SUPERADMINS = "JARVIS_SUPERADMINS"
INTERRUPTOR = "JARVIS_CLAVES_PROPIAS"

LARGO_MINIMO = 10
LARGO_MAXIMO = 200

# scrypt de la librería estándar (OpenSSL): ~0,1 s y 32 MB por intento. Caro a propósito.
_N, _R, _P = 2 ** 15, 8, 1
_MEMORIA = 64 * 1024 * 1024

PASE = "X-Jarvis-Pase"
DURACION_PASE = 30 * 24 * 3600

# Rutas que se pueden pedir aunque falte la clave: el widget pide su pase con ellas.
LIBRES_SIN_CLAVE = ("/api/acceso/pase",)


class ErrorDeClave(ValueError):
    """Lo que escribió la persona no sirve; el mensaje es para ella."""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sello_nuevo() -> str:
    """Cerrar las sesiones de alguien es cambiarle el sello: su cookie y su pase van
    firmados con el, asi que los de antes dejan de valer en el acto (acceso._firma)."""
    return secrets.token_hex(16)


def encendido() -> bool:
    """El interruptor de emergencia. Por defecto encendido (pero sin marcas no hace nada)."""
    return os.getenv(INTERRUPTOR, "").strip().lower() not in ("0", "no", "apagado", "off", "false")


def superadmins() -> set[str]:
    """Los ids de JARVIS_SUPERADMINS (sb-<uuid>, u-<id>...). Por id y no por nombre ni
    correo: el nombre lo puede cambiar cualquiera en su perfil del panel."""
    return {s.strip() for s in os.getenv(SUPERADMINS, "").split(",") if s.strip()}


def es_superadmin(id_usuario: str | None) -> bool:
    return bool(id_usuario) and id_usuario in superadmins()


def es_persona(id_usuario: str | None) -> bool:
    """Solo a estas se les puede pedir clave propia: las de los paneles y las de organización."""
    from . import cuentas, supabase_sesion
    return bool(id_usuario) and id_usuario.startswith((supabase_sesion.PREFIJO, cuentas.PREFIJO))


# --------------------------------------------------------------------------
# El hash
# --------------------------------------------------------------------------

def hashear(clave: str) -> str:
    sal = secrets.token_bytes(16)
    derivado = hashlib.scrypt(clave.encode("utf-8"), salt=sal, n=_N, r=_R, p=_P,
                              maxmem=_MEMORIA, dklen=32)
    return f"scrypt${_N}${_R}${_P}${sal.hex()}${derivado.hex()}"


def verificar(clave: str, guardado: str | None) -> bool:
    try:
        tipo, n, r, p, sal, derivado = (guardado or "").split("$")
        if tipo != "scrypt":
            return False
        calculado = hashlib.scrypt((clave or "").encode("utf-8"), salt=bytes.fromhex(sal), n=int(n),
                                   r=int(r), p=int(p), maxmem=_MEMORIA, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calculado.hex(), derivado)


# --------------------------------------------------------------------------
# La tabla
# --------------------------------------------------------------------------

def fila(id_usuario: str) -> dict | None:
    with basedatos.conexion() as con:
        f = con.execute("SELECT * FROM cuentas_jarvis WHERE usuario_id = ?", (id_usuario,)).fetchone()
    return dict(f) if f else None


def _forzada_desde(con, organizacion_id: str | None) -> str | None:
    if not organizacion_id:
        return None
    f = con.execute("SELECT desde FROM claves_organizacion WHERE organizacion_id = ?",
                    (organizacion_id,)).fetchone()
    return f["desde"] if f else None


def _email_del_panel(id_usuario: str) -> str | None:
    """El correo de alguien de los paneles, del perfil ya leido (revalidar lo lee cada minuto)."""
    from . import supabase_sesion
    if not id_usuario.startswith(supabase_sesion.PREFIJO) or not supabase_sesion.configurado():
        return None
    try:
        datos = supabase_sesion.perfil_cacheado(id_usuario[len(supabase_sesion.PREFIJO):])
    except Exception:  # noqa: BLE001 - sin correo se anota igual
        return None
    return (datos or {}).get("email") or None


def registrar(usuario, email: str | None = None, acceso_ahora: bool = False) -> dict:
    """Anota (o actualiza) la cuenta en el registro y devuelve su fila.

    Una cuenta que aparece por primera vez en una organización a la que un superadmin le
    exigió clave propia nace con la marca puesta: así la regla alcanza también a quien
    todavía no había entrado cuando se encendió. Los superadmins no: ellos se la ponen a sí
    mismos uno por uno, y así siempre queda alguien que puede apagarlo.
    """
    ahora = _ahora()
    if not email:
        email = _email_del_panel(usuario.id)
    with basedatos.conexion() as con:
        existente = con.execute("SELECT * FROM cuentas_jarvis WHERE usuario_id = ?",
                                (usuario.id,)).fetchone()
        if existente is None:
            marca = 1 if (_forzada_desde(con, usuario.organizacion_id) and es_persona(usuario.id)
                          and not es_superadmin(usuario.id)) else 0
            # Si nace marcada, tambien se le cierran las sesiones que traia de antes: la clave
            # nueva la crea quien vuelva a entrar con la del panel, no una cookie vieja.
            con.execute(
                "INSERT INTO cuentas_jarvis (usuario_id, nombre, email, organizacion_id, rol, "
                "primer_acceso, ultimo_acceso, debe_cambiar, sello) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (usuario.id, usuario.nombre, (email or "").strip().lower() or None,
                 usuario.organizacion_id, usuario.rol, ahora if acceso_ahora else None,
                 ahora if acceso_ahora else None, marca, _sello_nuevo() if marca else ""),
            )
        else:
            con.execute(
                "UPDATE cuentas_jarvis SET nombre = ?, email = COALESCE(?, email), "
                "organizacion_id = ?, rol = ?, primer_acceso = COALESCE(primer_acceso, ?), "
                "ultimo_acceso = COALESCE(?, ultimo_acceso) WHERE usuario_id = ?",
                (usuario.nombre, (email or "").strip().lower() or None, usuario.organizacion_id,
                 usuario.rol, ahora if acceso_ahora else None, ahora if acceso_ahora else None,
                 usuario.id),
            )
        f = con.execute("SELECT * FROM cuentas_jarvis WHERE usuario_id = ?", (usuario.id,)).fetchone()
    return dict(f)


_ultimo_anotado: dict[str, float] = {}
_candado = threading.Lock()


def anotar_uso(usuario, email: str | None = None) -> None:
    """El «último acceso» de la pestaña. Una escritura cada 5 minutos por persona, no una
    por pedido."""
    if not encendido() or not usuario or not es_persona(usuario.id):
        return
    ahora = time.monotonic()
    with _candado:
        if ahora - _ultimo_anotado.get(usuario.id, -1e9) < 300:
            return
        _ultimo_anotado[usuario.id] = ahora
    try:
        registrar(usuario, email=email, acceso_ahora=True)
    except Exception as fallo:  # noqa: BLE001 - un registro de menos no deja a nadie afuera
        print(f"  No se pudo anotar el acceso de {usuario.id}: {type(fallo).__name__}")


def olvidar_cache() -> None:
    with _candado:
        _ultimo_anotado.clear()


# --------------------------------------------------------------------------
# Lo que se revisa en cada pedido
# --------------------------------------------------------------------------

def sello(id_usuario: str) -> str:
    """El sello de las sesiones de esta cuenta. Vacio mientras nadie las haya cerrado: la
    firma de la cookie queda igual que antes de que existiera esto."""
    with basedatos.conexion() as con:
        f = con.execute("SELECT sello FROM cuentas_jarvis WHERE usuario_id = ?", (id_usuario,)).fetchone()
    return (f["sello"] or "") if f else ""


def bloqueo(usuario, via: str, pase_valido: bool = False) -> tuple[str, str] | None:
    """(codigo, mensaje) si esta persona no puede seguir por esta vía, o None si sí.

    via: "navegador" (cookie), "aparato" (reloj/lentes con su token) o "panel" (el widget
    con el token de Supabase).
    """
    if not encendido() or usuario is None:
        return None
    f = fila(usuario.id)
    if not f and es_persona(usuario.id) and usuario.rol != "sin-confirmar":
        # La primera vez que se la ve: si su organizacion ya tiene la regla, nace marcada.
        f = registrar(usuario)
    if not f:
        return None
    if f["desactivada"]:
        return ("cuenta_desactivada", "Tu acceso a Jarvis está desactivado. Pídeselo a quien administra.")
    if via == "aparato":
        return None   # el reloj y los lentes no usan la clave: siguen andando
    if f["debe_cambiar"]:
        return ("debe_cambiar_clave", "Por seguridad, crea tu clave de Jarvis antes de seguir.")
    if via == "panel" and f["clave_hash"] and not pase_valido:
        return ("falta_clave_jarvis", "Escribe tu clave de Jarvis para usarlo en el panel.")
    return None


def tiene_clave(id_usuario: str) -> bool:
    f = fila(id_usuario)
    return bool(f and f["clave_hash"])


def al_entrar(usuario, email: str | None = None) -> tuple[str, str] | None:
    """Tras validar a alguien con la contraseña de siempre (panel o cuenta de organización):
    None si se le da la sesión; si no, (codigo, mensaje para la pantalla de entrada).

    Con clave propia, la de siempre ya no basta: tiene que escribir la suya.
    """
    if not encendido() or not es_persona(usuario.id):
        return None
    f = registrar(usuario, email=email, acceso_ahora=True)
    if f["desactivada"]:
        return ("cuenta_desactivada", "Tu acceso a Jarvis está desactivado. Pídeselo a quien administra.")
    if f["clave_hash"] and not f["debe_cambiar"]:
        return ("usa_tu_clave", "Esta cuenta ya tiene su propia clave de Jarvis. Entra con tu correo y "
                "esa clave, no con la del panel. Si no la recuerdas, pide que te obliguen a crear una nueva.")
    return None


# --------------------------------------------------------------------------
# Intentos (la clave propia no pasa por Supabase, que limitaba los intentos)
# --------------------------------------------------------------------------

_INTENTOS_MAX = 8
_INTENTOS_VENTANA = 15 * 60
_intentos: dict[str, list[float]] = {}


def _bloqueado_por_intentos(clave: str) -> bool:
    ahora = time.monotonic()
    with _candado:
        recientes = [t for t in _intentos.get(clave, []) if ahora - t < _INTENTOS_VENTANA]
        _intentos[clave] = recientes
        return len(recientes) >= _INTENTOS_MAX


def _anotar_fallo(clave: str) -> None:
    with _candado:
        _intentos.setdefault(clave, []).append(time.monotonic())


def limpiar_intentos() -> None:
    with _candado:
        _intentos.clear()


class Demasiados(Exception):
    pass


def entrar_con_clave(email: str, clave: str):
    """La persona que tiene esta clave propia, o None. Revisa que siga teniendo permiso
    (perfil del panel o cuenta de organización): la clave sola no da un acceso perdido."""
    from . import dispositivos

    if not encendido():
        return None
    email = (email or "").strip().lower()
    if not email or not clave:
        return None
    if _bloqueado_por_intentos(email):
        raise Demasiados()

    with basedatos.conexion() as con:
        if con.execute("SELECT 1 FROM cuentas_jarvis WHERE clave_hash IS NOT NULL LIMIT 1").fetchone() is None:
            return None   # nadie tiene clave propia: el login sigue exactamente como antes
        filas = con.execute(
            "SELECT usuario_id, clave_hash FROM cuentas_jarvis WHERE email = ? AND clave_hash IS NOT NULL "
            "AND debe_cambiar = 0 AND desactivada = 0", (email,)).fetchall()

    for f in filas:
        if verificar(clave, f["clave_hash"]):
            try:
                usuario = dispositivos.usuario_para(f["usuario_id"])
            except Exception:  # noqa: BLE001 - no poder comprobar es no entrar
                usuario = None
            if usuario is not None and es_persona(usuario.id):
                return usuario
            return None
    if filas:
        _anotar_fallo(email)
    else:
        # Sin cuenta con clave propia: igual se cuesta un hash, para que el tiempo de
        # respuesta no diga qué correos la tienen.
        verificar(clave, "scrypt$32768$8$1$00$00")
    return None


# --------------------------------------------------------------------------
# Crear la clave
# --------------------------------------------------------------------------

def _igual_a_la_del_panel(usuario, email: str | None, clave: str) -> bool:
    from . import cuentas, supabase_sesion

    if usuario.id.startswith(cuentas.PREFIJO):
        crudo = cuentas.id_crudo(usuario.id)
        with basedatos.conexion() as con:
            f = con.execute("SELECT password_hash FROM usuarios WHERE id = ?", (crudo,)).fetchone()
        return bool(f and cuentas._verificar(clave, f["password_hash"]))
    if usuario.id.startswith(supabase_sesion.PREFIJO) and email:
        # Se prueba entrar al panel con la clave nueva: si entra, es la misma. Si Supabase no
        # responde, no se bloquea a la persona por eso.
        return bool(supabase_sesion.token_con_password(email, clave))
    return False


def crear_clave(usuario, clave: str, confirmacion: str) -> None:
    """La persona crea su clave. Solo para sí misma: no hay forma de fijar la de otro."""
    f = fila(usuario.id)
    if not f or not f["debe_cambiar"]:
        raise ErrorDeClave("No hace falta crear una clave ahora.")
    clave = clave or ""
    if len(clave) < LARGO_MINIMO:
        raise ErrorDeClave(f"La clave necesita al menos {LARGO_MINIMO} caracteres.")
    if len(clave) > LARGO_MAXIMO:
        raise ErrorDeClave("La clave es demasiado larga.")
    if clave != (confirmacion or ""):
        raise ErrorDeClave("Las dos claves no coinciden.")
    if f["clave_hash"] and verificar(clave, f["clave_hash"]):
        raise ErrorDeClave("Tiene que ser distinta de la anterior.")
    email = f["email"] or _email_del_panel(usuario.id)
    if not email:
        # Sin correo no podria entrar despues con su clave: mejor no dejarla a medias.
        raise ErrorDeClave("No encontramos tu correo para asociarle la clave. Avisa a quien administra.")
    if _igual_a_la_del_panel(usuario, email, clave):
        raise ErrorDeClave("No uses la misma contraseña del panel: crea una solo para Jarvis.")

    with basedatos.conexion() as con:
        con.execute(
            "UPDATE cuentas_jarvis SET clave_hash = ?, debe_cambiar = 0, clave_cambiada = ?, "
            "sello = ?, email = ? WHERE usuario_id = ?",
            (hashear(clave), _ahora(), _sello_nuevo(), email.strip().lower(), usuario.id),
        )
    auditar(usuario, "clave_creada", usuario.id, usuario.nombre, "La persona creó su clave de Jarvis.")


# --------------------------------------------------------------------------
# El pase del widget (Jarvis dentro de un panel): prueba que escribió su clave
# --------------------------------------------------------------------------

def _firma_pase(id_usuario: str, caduca: int) -> str:
    from . import acceso
    cuerpo = f"pase.{id_usuario}.{caduca}.{sello(id_usuario)}".encode("utf-8")
    return hmac.new(acceso.clave_de_sesion(), cuerpo, hashlib.sha256).hexdigest()


def crear_pase(id_usuario: str) -> str:
    caduca = int(time.time()) + DURACION_PASE
    crudo = f"{id_usuario}.{caduca}.{_firma_pase(id_usuario, caduca)}"
    return base64.urlsafe_b64encode(crudo.encode("utf-8")).decode("ascii")


def pase_valido(valor: str | None, id_usuario: str) -> bool:
    try:
        crudo = base64.urlsafe_b64decode((valor or "").encode("ascii")).decode("utf-8")
        id_pase, caduca_texto, firma = crudo.rsplit(".", 2)
        caduca = int(caduca_texto)
    except (ValueError, UnicodeDecodeError):
        return False
    if id_pase != id_usuario or caduca < time.time():
        return False
    if not hmac.compare_digest(firma, _firma_pase(id_pase, caduca)):
        return False
    return True


def pedir_pase(usuario, clave: str) -> str:
    f = fila(usuario.id)
    if not f or not f["clave_hash"] or f["debe_cambiar"] or f["desactivada"]:
        raise ErrorDeClave("Esta cuenta no usa clave propia ahora.")
    if _bloqueado_por_intentos(usuario.id):
        raise ErrorDeClave("Demasiados intentos. Espera unos minutos.")
    if not verificar(clave, f["clave_hash"]):
        _anotar_fallo(usuario.id)
        raise ErrorDeClave("Clave incorrecta.")
    return crear_pase(usuario.id)


# --------------------------------------------------------------------------
# Auditoría
# --------------------------------------------------------------------------

def auditar(actor, accion: str, objetivo_id: str | None, objetivo_nombre: str | None,
            detalle: str = "") -> None:
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO auditoria_cuentas (cuando, actor_id, actor_nombre, accion, objetivo_id, "
            "objetivo_nombre, detalle) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_ahora(), actor.id, actor.nombre, accion, objetivo_id, objetivo_nombre, detalle),
        )


def auditoria(limite: int = 200) -> list[dict]:
    with basedatos.conexion() as con:
        filas = con.execute("SELECT cuando, actor_nombre, accion, objetivo_nombre, detalle "
                            "FROM auditoria_cuentas ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
    return [dict(f) for f in filas]


# --------------------------------------------------------------------------
# Las acciones del superadmin
# --------------------------------------------------------------------------

class ErrorDeAccion(ValueError):
    pass


def _de_persona(id_usuario: str) -> dict:
    if not es_persona(id_usuario):
        raise ErrorDeAccion("Esa cuenta no está en la lista.")
    f = fila(id_usuario)
    if not f:
        sincronizar(forzar=True)   # alguien con acceso que todavia no estaba en el registro
        f = fila(id_usuario)
    if not f:
        raise ErrorDeAccion("Esa cuenta no está en la lista.")
    return f


def forzar_cambio(actor, id_usuario: str) -> None:
    f = _de_persona(id_usuario)
    with basedatos.conexion() as con:
        con.execute("UPDATE cuentas_jarvis SET debe_cambiar = 1, sello = ? WHERE usuario_id = ?",
                    (_sello_nuevo(), id_usuario))
    auditar(actor, "forzar_cambio", id_usuario, f["nombre"], "Debe crear una clave nueva; sesiones cerradas.")


def quitar_obligacion(actor, id_usuario: str) -> None:
    f = _de_persona(id_usuario)
    with basedatos.conexion() as con:
        con.execute("UPDATE cuentas_jarvis SET debe_cambiar = 0 WHERE usuario_id = ?", (id_usuario,))
    auditar(actor, "quitar_obligacion", id_usuario, f["nombre"],
            "Ya no tiene que crear clave nueva." + ("" if f["clave_hash"] else " Vuelve a entrar con la del panel."))


def cambiar_activa(actor, id_usuario: str, activa: bool) -> None:
    f = _de_persona(id_usuario)
    if not activa and id_usuario == actor.id:
        raise ErrorDeAccion("No puedes desactivarte a ti mismo.")
    with basedatos.conexion() as con:
        if activa:
            con.execute("UPDATE cuentas_jarvis SET desactivada = 0 WHERE usuario_id = ?", (id_usuario,))
        else:
            con.execute("UPDATE cuentas_jarvis SET desactivada = 1, sello = ? WHERE usuario_id = ?",
                        (_sello_nuevo(), id_usuario))
    auditar(actor, "activar" if activa else "desactivar", id_usuario, f["nombre"],
            "Acceso a Jarvis activado." if activa else "Acceso a Jarvis quitado (aparatos incluidos).")


def cerrar_sesiones(actor, id_usuario: str) -> None:
    f = _de_persona(id_usuario)
    with basedatos.conexion() as con:
        con.execute("UPDATE cuentas_jarvis SET sello = ? WHERE usuario_id = ?",
                    (_sello_nuevo(), id_usuario))
    auditar(actor, "cerrar_sesiones", id_usuario, f["nombre"], "Sesiones del navegador y del panel cerradas.")


def quitar_dispositivo(actor, id_usuario: str, id_dispositivo: str) -> bool:
    from . import dispositivos
    f = fila(id_usuario)
    nombre_aparato = next((d["nombre"] for d in dispositivos.dispositivos_de(id_usuario)
                           if d["id"] == id_dispositivo), None)
    if nombre_aparato is None or not dispositivos.revocar(id_usuario, id_dispositivo, origen="cuentas",
                                                          actor=getattr(actor, "id", None)):
        return False
    auditar(actor, "quitar_dispositivo", id_usuario, f["nombre"] if f else id_usuario,
            f"Aparato quitado: {nombre_aparato}.")
    return True


def forzar_organizacion(actor, organizacion_id: str, nombre: str) -> int:
    """Marca a todas las cuentas activas de la organización (menos los superadmins) y deja
    la regla puesta para las que entren después por primera vez."""
    with basedatos.conexion() as con:
        con.execute("INSERT INTO claves_organizacion (organizacion_id, desde, por) VALUES (?, ?, ?) "
                    "ON CONFLICT(organizacion_id) DO UPDATE SET desde = excluded.desde, por = excluded.por",
                    (organizacion_id, _ahora(), actor.id))
        filas = con.execute("SELECT usuario_id FROM cuentas_jarvis WHERE organizacion_id = ? "
                            "AND desactivada = 0", (organizacion_id,)).fetchall()
        marcadas = 0
        for f in filas:
            if es_persona(f["usuario_id"]) and not es_superadmin(f["usuario_id"]):
                con.execute("UPDATE cuentas_jarvis SET debe_cambiar = 1, sello = ? "
                            "WHERE usuario_id = ?", (_sello_nuevo(), f["usuario_id"]))
                marcadas += 1
    auditar(actor, "forzar_cambio_organizacion", None, nombre,
            f"{marcadas} cuentas deben crear clave nueva (los superadmins no se tocan).")
    return marcadas


def quitar_regla_organizacion(actor, organizacion_id: str, nombre: str) -> int:
    """Deshace lo de arriba para quien todavía no creó su clave (vuelven a entrar como antes)."""
    with basedatos.conexion() as con:
        con.execute("DELETE FROM claves_organizacion WHERE organizacion_id = ?", (organizacion_id,))
        cursor = con.execute("UPDATE cuentas_jarvis SET debe_cambiar = 0 WHERE organizacion_id = ? "
                             "AND debe_cambiar = 1 AND clave_hash IS NULL", (organizacion_id,))
    auditar(actor, "quitar_regla_organizacion", None, nombre,
            f"{cursor.rowcount} cuentas sin clave propia vuelven a entrar con la del panel.")
    return cursor.rowcount


# --------------------------------------------------------------------------
# La lista de la pestaña
# --------------------------------------------------------------------------

_sincronizado = {"cuando": 0.0, "en_panel": None}


def sincronizar(forzar: bool = False) -> set[str] | None:
    """Suma al registro a quienes tienen acceso aunque no hayan entrado todavía: las
    cuentas de organización (tabla usuarios) y los perfiles del panel con permiso de
    Jarvis. Devuelve los ids del panel que hoy tienen permiso (None si Supabase no
    respondió). Como mucho una vez por minuto."""
    from . import acceso, cuentas, supabase_sesion

    if not forzar and time.monotonic() - _sincronizado["cuando"] < 60:
        return _sincronizado["en_panel"]

    with basedatos.conexion() as con:
        locales = con.execute("SELECT id, nombre, email, organizacion_id FROM usuarios").fetchall()
    for f in locales:
        registrar(acceso.Usuario(f"{cuentas.PREFIJO}{f['id']}", f["nombre"], "usuario",
                                 organizacion_id=f["organizacion_id"]), email=f["email"])

    en_panel: set[str] | None = None
    try:
        perfiles = supabase_sesion.perfiles_de_jarvis() if supabase_sesion.configurado() else None
    except Exception as fallo:  # noqa: BLE001 - la lista sale igual con lo que ya se conoce
        print(f"  No se pudo leer el directorio de los paneles: {type(fallo).__name__}")
        perfiles = None
    if perfiles is not None:
        en_panel = set()
        for datos in perfiles:
            usuario = supabase_sesion.usuario_de_perfil(datos)
            if usuario is not None:
                registrar(usuario, email=datos.get("email"))
                en_panel.add(usuario.id)

    _sincronizado.update(cuando=time.monotonic(), en_panel=en_panel)
    return en_panel


def olvidar_sincronizacion() -> None:
    _sincronizado.update(cuando=0.0, en_panel=None)


def listado() -> dict:
    """Todo lo que ve la pestaña. Nunca lleva un hash ni una clave."""
    from . import acceso, cuentas, dispositivos

    en_panel = sincronizar()
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute("SELECT * FROM cuentas_jarvis ORDER BY nombre COLLATE NOCASE")]
        organizaciones = {f["id"]: f["nombre"] for f in con.execute("SELECT id, nombre FROM organizaciones")}
        reglas = {f["organizacion_id"]: f["desde"] for f in con.execute("SELECT * FROM claves_organizacion")}
        aparatos: dict[str, list] = {}
        for d in con.execute("SELECT id, usuario_id, nombre, COALESCE(tipo, 'reloj') AS tipo, creado, "
                             "ultimo_uso, version_code, version_nombre FROM dispositivos ORDER BY creado"):
            # Con «minutos» y «conectado» (dispositivos._con_estado): el medidor de la pestaña Cuentas.
            completo = dispositivos._con_estado(d)
            aparatos.setdefault(d["usuario_id"], []).append(
                {k: completo[k] for k in ("id", "nombre", "tipo", "creado", "ultimo_uso", "version_nombre",
                                          "minutos", "conectado")})

    from . import supabase_sesion
    personas = []
    for f in filas:
        if not es_persona(f["usuario_id"]):
            continue
        es_panel = f["usuario_id"].startswith(supabase_sesion.PREFIJO)
        personas.append({
            "id": f["usuario_id"],
            "nombre": f["nombre"],
            "email": f["email"],
            "organizacion_id": f["organizacion_id"],
            "organizacion": organizaciones.get(f["organizacion_id"]) or "Sin organización",
            "origen": "panel" if es_panel else "cuenta de Jarvis",
            "rol": "superadmin" if es_superadmin(f["usuario_id"]) else
                   ("administra" if f["rol"] == "admin" else "usuario"),
            "activa": not f["desactivada"],
            "con_permiso": None if (not es_panel or en_panel is None) else f["usuario_id"] in en_panel,
            "tiene_clave_propia": bool(f["clave_hash"]),
            "clave_cambiada": f["clave_cambiada"],
            "debe_cambiar": bool(f["debe_cambiar"]),
            "ultimo_acceso": f["ultimo_acceso"],
            "dispositivos": aparatos.get(f["usuario_id"], []),
        })

    grupos: dict[str, dict] = {}
    for p in personas:
        clave = p["organizacion_id"] or ""
        g = grupos.setdefault(clave, {"id": clave, "nombre": p["organizacion"], "cuentas": 0,
                                       "pendientes": 0, "con_clave": 0, "regla_desde": reglas.get(clave)})
        g["cuentas"] += 1
        g["pendientes"] += p["debe_cambiar"]
        g["con_clave"] += p["tiene_clave_propia"]

    servidor = [{"id": u.id, "nombre": u.nombre, "rol": u.rol,
                 "puente": cuentas.es_puente(u.id),
                 "dispositivos": aparatos.get(u.id, [])}
                for u in acceso.usuarios() if (u.id != "admin" or acceso.protegido())]

    return {"cuentas": personas, "organizaciones": sorted(grupos.values(), key=lambda g: g["nombre"]),
            "servidor": servidor, "auditoria": auditoria(), "encendido": encendido(),
            "directorio_ok": en_panel is not None}
