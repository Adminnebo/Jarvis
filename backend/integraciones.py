"""Las apps que cada persona conecta a Jarvis: Gmail, WhatsApp y Outlook.

Guarda la conexion (el refresh token cifrado de Gmail y de Microsoft, la cuenta
de Zernio de WhatsApp y del Outlook viejo por Zernio), las reglas de aviso y el horario laboral. No habla con
Google ni con Microsoft: eso es gmail.py, outlook.py y calendario.py. Agregar
otra app = otra entrada en _APPS y su propio modulo.
"""

import hashlib
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import basedatos, evolution_wa, gmail, microsoft, secretos, whatsapp, zernio

_APPS = [
    {"app": "gmail", "nombre": "Google",
     "descripcion": "Gmail, Calendario, Drive, Tareas y Contactos de Google. Jarvis busca, lee y envia "
                    "tus correos, te avisa de los importantes, mira tu agenda y agenda reuniones con "
                    "Meet, lee tus archivos del Drive (sin cambiar nada), y maneja tus tareas y "
                    "contactos. Lo que no marques al conectar queda fuera.",
     "configurado": gmail.configurado},
    {"app": "whatsapp", "nombre": "WhatsApp",
     "descripcion": "Conecta tu WhatsApp Business y sigue usando la app en tu telefono. "
                    "Jarvis lee tus chats, responde con tu permiso y te avisa de lo importante.",
     "configurado": lambda: evolution_wa.configurado() or zernio.configurado()},
    {"app": "outlook", "nombre": "Outlook",
     "descripcion": "Correo y calendario de Microsoft 365 / Outlook.com. Jarvis lee y responde "
                    "tus correos, mira tu agenda, agenda reuniones con Teams y te avisa antes de cada una.",
     "configurado": lambda: microsoft.configurado() or zernio.configurado()},
]

# Con la app propia de Microsoft, por ahora solo el correo (lo demas viene despues).
DESCRIPCION_MICROSOFT = ("Correo de Microsoft 365 / Outlook.com. Jarvis busca, lee y responde tus "
                         "correos (con tu permiso) y te avisa de los importantes.")


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fila(fila) -> dict | None:
    if fila is None:
        return None
    datos = dict(fila)
    datos["token"] = secretos.descifrar(datos["token"]) if datos["token"] else None
    return datos


def conexion(usuario_id: str, app: str = "gmail") -> dict | None:
    with basedatos.conexion() as con:
        return _fila(con.execute(
            "SELECT * FROM integraciones WHERE usuario_id = ? AND app = ?", (usuario_id, app)).fetchone())


def conectados(app: str = "gmail") -> list[dict]:
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT * FROM integraciones WHERE app = ? AND estado = 'conectado' "
            "ORDER BY conectado, usuario_id",
            (app,)).fetchall()
    return [_fila(f) for f in filas]


def guardar_gmail(usuario_id: str, cuenta: str, refresh: str, cursor: str) -> str | None:
    """Guarda la conexion nueva. Devuelve el refresh token anterior (para revocarlo), si habia."""
    anterior = conexion(usuario_id)
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO integraciones (usuario_id, app, cuenta, token, cursor, estado, error, conectado) "
            "VALUES (?, 'gmail', ?, ?, ?, 'conectado', NULL, ?) "
            "ON CONFLICT (usuario_id, app) DO UPDATE SET cuenta = excluded.cuenta, "
            "token = excluded.token, cursor = excluded.cursor, estado = 'conectado', "
            "error = NULL, conectado = excluded.conectado",
            (usuario_id, cuenta, secretos.cifrar(refresh), cursor, _ahora()))
    return anterior["token"] if anterior and anterior["token"] != refresh else None


def mover_cursor(usuario_id: str, cursor: str, app: str = "gmail") -> None:
    with basedatos.conexion() as con:
        con.execute("UPDATE integraciones SET cursor = ? WHERE usuario_id = ? AND app = ?",
                    (cursor, usuario_id, app))


def marcar_desconectado(usuario_id: str, motivo: str, app: str = "gmail") -> None:
    with basedatos.conexion() as con:
        con.execute("UPDATE integraciones SET estado = 'desconectado', error = ? "
                    "WHERE usuario_id = ? AND app = ?", (motivo, usuario_id, app))


def desconectar(usuario_id: str, app: str = "gmail") -> str | None:
    """Borra el token y devuelve el que habia, para revocarlo en Google."""
    actual = conexion(usuario_id, app)
    if not actual or not actual["token"]:
        return None
    with basedatos.conexion() as con:
        con.execute("UPDATE integraciones SET token = NULL, estado = 'desconectado', error = NULL "
                    "WHERE usuario_id = ? AND app = ?", (usuario_id, app))
        if app == "gmail":
            con.execute("DELETE FROM google_calendario WHERE usuario_id = ?", (usuario_id,))
    return actual["token"]


def conectar_gmail(usuario_id: str, codigo: str) -> str:
    """Termina el OAuth: guarda la conexion desde el historyId de hoy. Devuelve el email."""
    datos = gmail.canjear_codigo(codigo)
    cuenta = gmail.perfil(datos["access_token"])
    anterior = guardar_gmail(usuario_id, cuenta["email"], datos["refresh_token"], cuenta["historyId"])
    with basedatos.conexion() as con:
        if gmail.tiene_calendario(datos):
            con.execute("INSERT INTO google_calendario (usuario_id, concedido) VALUES (?, ?) "
                        "ON CONFLICT (usuario_id) DO UPDATE SET concedido = excluded.concedido",
                        (usuario_id, _ahora()))
        else:
            con.execute("DELETE FROM google_calendario WHERE usuario_id = ?", (usuario_id,))
    if anterior:
        gmail.revocar(anterior)
    return cuenta["email"]


def quitar_calendario_google(usuario_id: str) -> None:
    """Google dijo que no hay permiso: hasta que reconecte, no se le pregunta."""
    with basedatos.conexion() as con:
        con.execute("DELETE FROM google_calendario WHERE usuario_id = ?", (usuario_id,))


def calendario_google(usuario_id: str) -> bool:
    """Si la persona tiene Gmail conectado y dio permiso al calendario."""
    with basedatos.conexion() as con:
        fila = con.execute(
            "SELECT 1 FROM google_calendario g JOIN integraciones i "
            "ON i.usuario_id = g.usuario_id AND i.app = 'gmail' "
            "WHERE g.usuario_id = ? AND i.estado = 'conectado'", (usuario_id,)).fetchone()
    return fila is not None


def reglas(usuario_id: str) -> dict:
    from .avisos_seguimiento import HORAS_DEFECTO

    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM reglas_aviso WHERE usuario_id = ?", (usuario_id,)).fetchone()
    if fila is None:
        return {"reglas": "", "activo": True, "al_tocar": "voz", "seguimiento_horas": HORAS_DEFECTO, "dedica": ""}
    horas = fila["seguimiento_horas"]
    return {"reglas": fila["reglas"], "activo": bool(fila["activo"]), "al_tocar": fila["al_tocar"] or "voz",
            "seguimiento_horas": HORAS_DEFECTO if horas is None else horas, "dedica": fila["dedica"] or ""}


def guardar_reglas(usuario_id: str, texto: str, activo: bool, al_tocar: str | None = None,
                   seguimiento_horas: int | None = None, dedica: str | None = None) -> dict:
    """al_tocar: que hace la app al tocar un aviso, "voz" (Jarvis escuchando) o "abrir" (el chat o
    correo). seguimiento_horas: cuando recordar lo que nadie contesto (0 = nunca). dedica: su trabajo, con sus palabras.
    None = como estaba.
    Lanza ValueError si no es una de las opciones."""
    from .avisos_seguimiento import OPCIONES

    if al_tocar not in (None, "voz", "abrir"):
        raise ValueError("Al tocar un aviso: «voz» o «abrir».")
    if seguimiento_horas is not None and seguimiento_horas not in OPCIONES:
        raise ValueError(f"El recordatorio va en horas: {', '.join(map(str, OPCIONES))}.")
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO reglas_aviso (usuario_id, reglas, activo, al_tocar, seguimiento_horas, dedica) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (usuario_id) DO UPDATE SET reglas = excluded.reglas, whatsapp = NULL, "
            "activo = excluded.activo, al_tocar = COALESCE(excluded.al_tocar, al_tocar), "
            "seguimiento_horas = COALESCE(excluded.seguimiento_horas, seguimiento_horas), "
            "dedica = COALESCE(excluded.dedica, dedica)",
            (usuario_id, (texto or "").strip()[:2000], int(bool(activo)), al_tocar, seguimiento_horas,
             None if dedica is None else " ".join(dedica.split())[:300]))
    return reglas(usuario_id)


def catalogo(usuario_id: str) -> list[dict]:
    salida = []
    for app in _APPS:
        actual = conexion(usuario_id, app["app"])
        salida.append({
            "app": app["app"], "nombre": app["nombre"], "descripcion": app["descripcion"],
            "disponible": app["configurado"](),
            "estado": actual["estado"] if actual else "sin_conectar",
            "cuenta": actual["cuenta"] if actual else None,
            "error": actual["error"] if actual else None,
            "calendario": calendario_google(usuario_id) if app["app"] == "gmail" else None,
        })
        if app["app"] == "gmail" and actual and actual["estado"] == "conectado" and actual["token"]:
            salida[-1]["permisos"] = _partes_de_google(actual["token"])
        if app["app"] == "outlook":
            # Calendario y horario: solo el Outlook por Zernio. Con la app propia, el correo.
            salida[-1]["calendario"] = bool(cuenta_outlook(usuario_id))
            if microsoft.configurado():
                salida[-1]["descripcion"] = DESCRIPCION_MICROSOFT
            if actual and actual["estado"] == "conectado" and actual["token"]:
                salida[-1]["permisos"] = _partes_de_microsoft(usuario_id)
        if app["app"] == "whatsapp" and evolution_wa.configurado():
            # Con Evolution se vincula como WhatsApp Web: QR o codigo, sin Facebook.
            salida[-1]["vincular"] = True
            salida[-1]["descripcion"] = DESCRIPCION_EVOLUTION
    return salida


def _partes_de_google(token: str) -> list[dict] | None:
    """Que concedio en Google; None si Google no contesta ahora (la tarjeta sale igual)."""
    try:
        return gmail.partes_concedidas(token)
    except Exception:   # revocado, sin red...: es solo para mostrar, no debe tumbar el panel
        return None


def _partes_de_microsoft(usuario_id: str) -> list[dict] | None:
    from . import outlook   # outlook importa este modulo

    try:
        return outlook.partes(usuario_id)
    except Exception:   # noqa: BLE001 - es solo para mostrar, no debe tumbar el panel
        return None


DESCRIPCION_EVOLUTION = ("Vincula tu WhatsApp escaneando un codigo QR, como WhatsApp Web. Sirve con "
                         "WhatsApp normal o Business. Jarvis lee tus chats, responde con tu permiso "
                         "y te avisa de lo importante.")


# --------------------------------------------------------------------------
# Las cuentas conectadas de cada persona, para que Jarvis las conozca
# --------------------------------------------------------------------------

def cuentas_conectadas(usuario_id: str) -> list[dict]:
    """Las apps que esta persona tiene conectadas ahora, con su direccion o numero.

    Solo las suyas y solo las de estado 'conectado'. Sale todo de la base local:
    no le pregunta nada a Google ni a Microsoft, asi que se puede llamar en cada
    turno (y siempre esta al dia: conectar o desconectar se nota en el siguiente). [{app, nombre, cuenta, partes}]; cuenta es '' si no
    se sabe la direccion.
    """
    with basedatos.conexion() as con:
        filas = {f["app"]: f for f in con.execute(
            "SELECT app, cuenta, token FROM integraciones WHERE usuario_id = ? AND estado = 'conectado'",
            (usuario_id,)).fetchall()}
    salida = []
    if "gmail" in filas:
        partes = ["correo"]
        if calendario_google(usuario_id):
            partes.append("calendario")
        refresh = secretos.descifrar(filas["gmail"]["token"]) if filas["gmail"]["token"] else ""
        dados = gmail.permisos_guardados(refresh) if refresh else None
        if dados:   # solo si ya se sabe (Google lo dice al renovar); si no, no se pregunta
            partes += [nombre for permiso, nombre in ((gmail.DRIVE, "Drive"), (gmail.TAREAS, "tareas"),
                                                      (gmail.CONTACTOS, "contactos")) if permiso in dados]
        salida.append({"app": "gmail", "nombre": "Gmail (Google)",
                       "cuenta": _direccion(filas["gmail"]["cuenta"]), "partes": partes})
    if "outlook" in filas:
        # Por Zernio da correo y calendario; con la app propia (token de Microsoft), el correo.
        partes = ["correo", "calendario"] if cuenta_outlook(usuario_id) else ["correo"]
        salida.append({"app": "outlook", "nombre": "Outlook (Microsoft)",
                       "cuenta": _direccion(filas["outlook"]["cuenta"]), "partes": partes})
    if "whatsapp" in filas:
        numero = filas["whatsapp"]["cuenta"] or ""
        salida.append({"app": "whatsapp", "nombre": "WhatsApp",
                       "cuenta": numero if any(c.isdigit() for c in numero) else "", "partes": []})
    return salida


def cuentas_para_prompt(usuario_id: str, nombre: str) -> str:
    """El bloque de las instrucciones (texto y voz) con las cuentas conectadas de quien habla."""
    cuentas = cuentas_conectadas(usuario_id)
    if not cuentas and not any(app["configurado"]() for app in _APPS):
        return ""   # este Jarvis no tiene integraciones: no hay nada que contar
    if not cuentas:
        return (f"\n\nCuentas conectadas de {nombre}: ninguna (ni Gmail, ni Outlook, ni WhatsApp). "
                "Si pide algo de eso, dile que lo conecte en Integraciones.")
    lineas = []
    for c in cuentas:
        cuenta = c["cuenta"] or ("conectado, sin numero registrado" if c["app"] == "whatsapp"
                                 else "conectado, no tengo la direccion")
        partes = f" ({', '.join(c['partes'])})" if c["partes"] else ""
        lineas.append(f"- {c['nombre']}: {cuenta}{partes}")
    return (f"\n\nCuentas conectadas de {nombre} (son suyas; no le preguntes la direccion):\n"
            + "\n".join(lineas) + "\n"
            "- \"Mi gmail\" o \"mi Google\" es la cuenta de Gmail de arriba y \"mi outlook\" o \"mi "
            "hotmail\" la de Outlook, aunque la direccion sea de otro dominio. Si pide mandar algo a su "
            "gmail o a su outlook, esa direccion es el destinatario; \"desde mi outlook\" o \"desde mi "
            "gmail\" va en `desde`. Si dice solo \"mi correo\" y tiene los dos, pregunta cual.\n"
            "- Si pide Gmail, Outlook o WhatsApp y no esta en esta lista, no esta conectado: dile que "
            "lo conecte en Integraciones.")


def _direccion(cuenta: str | None) -> str:
    """La direccion tal cual, o '' si lo guardado no es un correo (Zernio a veces da solo un id)."""
    cuenta = (cuenta or "").strip()
    return cuenta if "@" in cuenta else ""


# --------------------------------------------------------------------------
# WhatsApp (Zernio): perfil propio de cada persona y la cuenta conectada
# --------------------------------------------------------------------------

def cuenta_zernio(usuario_id: str) -> dict | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM zernio_cuentas WHERE usuario_id = ?", (usuario_id,)).fetchone()
    return dict(fila) if fila else None


def usuario_de_cuenta(cuenta_id: str) -> str | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT usuario_id FROM zernio_cuentas WHERE cuenta_id = ?", (cuenta_id,)).fetchone()
    return fila["usuario_id"] if fila else None


def iniciar_whatsapp(usuario_id: str, nombre: str) -> str:
    return perfil_zernio(usuario_id, nombre)


def perfil_zernio(usuario_id: str, nombre: str) -> str:
    """El perfil de Zernio de la persona (lo crea la primera vez). Lo comparten
    WhatsApp y Outlook. Lanza zernio.ErrorZernio."""
    actual = cuenta_zernio(usuario_id)
    if actual:
        return actual["perfil_id"]
    perfil = zernio.perfil_de(usuario_id, nombre)
    with basedatos.conexion() as con:
        con.execute("INSERT INTO zernio_cuentas (usuario_id, perfil_id, actualizado) VALUES (?, ?, ?) "
                    "ON CONFLICT (usuario_id) DO UPDATE SET perfil_id = excluded.perfil_id, "
                    "actualizado = excluded.actualizado", (usuario_id, perfil, _ahora()))
    return perfil


def guardar_whatsapp(usuario_id: str, cuenta_id: str, cuenta: str) -> None:
    with basedatos.conexion() as con:
        # Un numero que se conecta en otra persona deja de ser del anterior.
        con.execute("UPDATE zernio_cuentas SET cuenta_id = NULL WHERE cuenta_id = ? AND usuario_id != ?",
                    (cuenta_id, usuario_id))
        con.execute("UPDATE zernio_cuentas SET cuenta_id = ?, actualizado = ? WHERE usuario_id = ?",
                    (cuenta_id, _ahora(), usuario_id))
        con.execute(
            "INSERT INTO integraciones (usuario_id, app, cuenta, token, cursor, estado, error, conectado) "
            "VALUES (?, 'whatsapp', ?, NULL, NULL, 'conectado', NULL, ?) "
            "ON CONFLICT (usuario_id, app) DO UPDATE SET cuenta = excluded.cuenta, "
            "estado = 'conectado', error = NULL, conectado = excluded.conectado",
            (usuario_id, cuenta, _ahora()))


def desconectar_whatsapp(usuario_id: str) -> str | None:
    """Suelta la cuenta y devuelve su id (para borrarla en Zernio). El perfil se conserva."""
    actual = cuenta_zernio(usuario_id)
    if not actual or not actual["cuenta_id"]:
        return None
    with basedatos.conexion() as con:
        con.execute("UPDATE zernio_cuentas SET cuenta_id = NULL, actualizado = ? WHERE usuario_id = ?",
                    (_ahora(), usuario_id))
        con.execute("UPDATE integraciones SET estado = 'desconectado', error = NULL "
                    "WHERE usuario_id = ? AND app = 'whatsapp'", (usuario_id,))
    return actual["cuenta_id"]


# --------------------------------------------------------------------------
# Outlook (Zernio): la cuenta de Microsoft de cada persona
# --------------------------------------------------------------------------

def guardar_outlook(usuario_id: str, cuenta_id: str, correo: str) -> None:
    """Conecta la cuenta. El cursor arranca ahora: no se avisa de correo viejo."""
    ahora = _ahora()
    with basedatos.conexion() as con:
        # Una cuenta que se conecta en otra persona deja de ser de la anterior.
        for fila in con.execute("SELECT usuario_id FROM outlook_cuentas WHERE cuenta_id = ? "
                                "AND usuario_id != ?", (cuenta_id, usuario_id)).fetchall():
            con.execute("UPDATE integraciones SET estado = 'desconectado', error = NULL "
                        "WHERE usuario_id = ? AND app = 'outlook'", (fila["usuario_id"],))
        con.execute("DELETE FROM outlook_cuentas WHERE cuenta_id = ? AND usuario_id != ?",
                    (cuenta_id, usuario_id))
        con.execute("INSERT INTO outlook_cuentas (usuario_id, cuenta_id, actualizado) VALUES (?, ?, ?) "
                    "ON CONFLICT (usuario_id) DO UPDATE SET cuenta_id = excluded.cuenta_id, "
                    "actualizado = excluded.actualizado", (usuario_id, cuenta_id, ahora))
        con.execute(
            "INSERT INTO integraciones (usuario_id, app, cuenta, token, cursor, estado, error, conectado) "
            "VALUES (?, 'outlook', ?, NULL, ?, 'conectado', NULL, ?) "
            "ON CONFLICT (usuario_id, app) DO UPDATE SET cuenta = excluded.cuenta, "
            "cursor = excluded.cursor, estado = 'conectado', error = NULL, conectado = excluded.conectado",
            (usuario_id, correo, ahora, ahora))


def guardar_outlook_microsoft(usuario_id: str, correo: str, refresh: str) -> None:
    """Conecta con la app propia de Microsoft (sin Zernio): el refresh token va cifrado
    en integraciones. Si tenia una cuenta por Zernio, esa se suelta. El cursor arranca
    ahora: no se avisa de correo viejo."""
    ahora = _ahora()
    with basedatos.conexion() as con:
        con.execute("DELETE FROM outlook_cuentas WHERE usuario_id = ?", (usuario_id,))
        con.execute(
            "INSERT INTO integraciones (usuario_id, app, cuenta, token, cursor, estado, error, conectado) "
            "VALUES (?, 'outlook', ?, ?, ?, 'conectado', NULL, ?) "
            "ON CONFLICT (usuario_id, app) DO UPDATE SET cuenta = excluded.cuenta, token = excluded.token, "
            "cursor = excluded.cursor, estado = 'conectado', error = NULL, conectado = excluded.conectado",
            (usuario_id, correo, secretos.cifrar(refresh), ahora, ahora))


def cambiar_token(usuario_id: str, app: str, refresh: str) -> None:
    """Microsoft da un refresh token nuevo en cada renovacion: se guarda el nuevo."""
    with basedatos.conexion() as con:
        con.execute("UPDATE integraciones SET token = ? WHERE usuario_id = ? AND app = ?",
                    (secretos.cifrar(refresh), usuario_id, app))


def corto_de_hilo(usuario_id: str, conversacion: str) -> str:
    """Un id corto y estable para un hilo de Graph (el de Graph es muy largo)."""
    corto = hashlib.sha256(f"{usuario_id}:{conversacion}".encode()).hexdigest()[:12]
    with basedatos.conexion() as con:
        con.execute("INSERT OR IGNORE INTO outlook_hilos (usuario_id, corto, conversacion) VALUES (?, ?, ?)",
                    (usuario_id, corto, conversacion))
    return corto


def hilo_de_corto(usuario_id: str, corto: str) -> str | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT conversacion FROM outlook_hilos WHERE usuario_id = ? AND corto = ?",
                           (usuario_id, corto)).fetchone()
    return fila["conversacion"] if fila else None


def cuenta_outlook(usuario_id: str) -> str | None:
    """El accountId de Zernio, solo si la conexion esta en pie."""
    with basedatos.conexion() as con:
        fila = con.execute(
            "SELECT o.cuenta_id FROM outlook_cuentas o JOIN integraciones i "
            "ON i.usuario_id = o.usuario_id AND i.app = 'outlook' "
            "WHERE o.usuario_id = ? AND i.estado = 'conectado'", (usuario_id,)).fetchone()
    return fila["cuenta_id"] if fila else None


def usuario_de_outlook(cuenta_id: str) -> str | None:
    """De quien es una cuenta (aunque este desconectada: el webhook la necesita)."""
    with basedatos.conexion() as con:
        fila = con.execute("SELECT usuario_id FROM outlook_cuentas WHERE cuenta_id = ?",
                           (cuenta_id,)).fetchone()
    return fila["usuario_id"] if fila else None


def desconectar_outlook(usuario_id: str) -> str | None:
    """Suelta la cuenta (y borra el token de Microsoft, si era con la app propia).
    Devuelve el id de Zernio, si era por Zernio, para borrarla alla. El perfil se conserva."""
    with basedatos.conexion() as con:
        fila = con.execute("SELECT cuenta_id FROM outlook_cuentas WHERE usuario_id = ?",
                           (usuario_id,)).fetchone()
        con.execute("DELETE FROM outlook_cuentas WHERE usuario_id = ?", (usuario_id,))
        con.execute("DELETE FROM outlook_hilos WHERE usuario_id = ?", (usuario_id,))
        con.execute("UPDATE integraciones SET token = NULL, estado = 'desconectado', error = NULL "
                    "WHERE usuario_id = ? AND app = 'outlook'", (usuario_id,))
    return fila["cuenta_id"] if fila else None


# --------------------------------------------------------------------------
# Horario laboral (para los huecos libres del calendario)
# --------------------------------------------------------------------------

HORARIO_DEFECTO = {"inicio": "08:00", "fin": "18:00", "dias": [1, 2, 3, 4, 5],
                   "zona": "America/Santo_Domingo"}
_HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def horario(usuario_id: str) -> dict:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM horario_laboral WHERE usuario_id = ?", (usuario_id,)).fetchone()
    if not fila:
        return {**HORARIO_DEFECTO, "dias": list(HORARIO_DEFECTO["dias"])}
    return {"inicio": fila["inicio"], "fin": fila["fin"],
            "dias": [int(d) for d in fila["dias"].split(",") if d], "zona": fila["zona"]}


def guardar_horario(usuario_id: str, inicio: str, fin: str, dias, zona: str) -> dict:
    """Lanza ValueError con un mensaje para la persona si algo no cuadra."""
    inicio, fin = (inicio or "").strip(), (fin or "").strip()
    zona = (zona or "").strip() or HORARIO_DEFECTO["zona"]
    if not _HORA.match(inicio) or not _HORA.match(fin):
        raise ValueError("Las horas van como 08:00.")
    if inicio >= fin:
        raise ValueError("La hora de salida tiene que ser despues de la de entrada.")
    try:
        lista = sorted({int(d) for d in dias})
    except (TypeError, ValueError):
        raise ValueError("Los dias van del 1 (lunes) al 7 (domingo).") from None
    if not lista or any(d < 1 or d > 7 for d in lista):
        raise ValueError("Marca al menos un dia, del 1 (lunes) al 7 (domingo).")
    try:
        ZoneInfo(zona)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"No conozco la zona horaria {zona}.") from None
    with basedatos.conexion() as con:
        con.execute("INSERT INTO horario_laboral (usuario_id, inicio, fin, dias, zona) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (usuario_id) DO UPDATE SET inicio = excluded.inicio, fin = excluded.fin, "
                    "dias = excluded.dias, zona = excluded.zona",
                    (usuario_id, inicio, fin, ",".join(str(d) for d in lista), zona))
    return horario(usuario_id)


# --------------------------------------------------------------------------
# WhatsApp (Evolution): la instancia de cada persona
# --------------------------------------------------------------------------

def instancia_evolution(usuario_id: str) -> dict | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM evolution_instancias WHERE usuario_id = ?", (usuario_id,)).fetchone()
    return dict(fila) if fila else None


def preparar_evolution(usuario_id: str) -> dict:
    """La instancia de la persona (nombre y secreto del webhook); la anota la primera vez."""
    import secrets as _secrets

    actual = instancia_evolution(usuario_id)
    if actual:
        return actual
    with basedatos.conexion() as con:
        con.execute("INSERT INTO evolution_instancias (usuario_id, instancia, clave, actualizado) "
                    "VALUES (?, ?, ?, ?)",
                    (usuario_id, evolution_wa.nombre_instancia(usuario_id), _secrets.token_urlsafe(32), _ahora()))
    return instancia_evolution(usuario_id)


def usuario_de_clave(clave: str) -> tuple[str, str] | None:
    """(usuario_id, instancia) del webhook que trae esta clave."""
    if not clave:
        return None
    with basedatos.conexion() as con:
        fila = con.execute("SELECT usuario_id, instancia FROM evolution_instancias WHERE clave = ?",
                           (clave,)).fetchone()
    return (fila["usuario_id"], fila["instancia"]) if fila else None


def conectar_evolution(usuario_id: str, numero: str) -> None:
    cuenta = whatsapp.legible(numero) if numero else "tu WhatsApp"
    with basedatos.conexion() as con:
        con.execute("UPDATE evolution_instancias SET numero = ?, actualizado = ? WHERE usuario_id = ?",
                    (numero or None, _ahora(), usuario_id))
        con.execute(
            "INSERT INTO integraciones (usuario_id, app, cuenta, token, cursor, estado, error, conectado) "
            "VALUES (?, 'whatsapp', ?, NULL, NULL, 'conectado', NULL, ?) "
            "ON CONFLICT (usuario_id, app) DO UPDATE SET cuenta = excluded.cuenta, "
            "estado = 'conectado', error = NULL, conectado = excluded.conectado",
            (usuario_id, cuenta, _ahora()))


def borrar_evolution(usuario_id: str) -> str | None:
    """Olvida la instancia y devuelve su nombre (para borrarla en Evolution)."""
    actual = instancia_evolution(usuario_id)
    if not actual:
        return None
    with basedatos.conexion() as con:
        con.execute("DELETE FROM evolution_instancias WHERE usuario_id = ?", (usuario_id,))
        con.execute("UPDATE integraciones SET estado = 'desconectado', error = NULL "
                    "WHERE usuario_id = ? AND app = 'whatsapp'", (usuario_id,))
    return actual["instancia"]
