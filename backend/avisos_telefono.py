"""Las notificaciones del telefono (APK v6+, movil/.../Avisos.java): los avisos sin ver.

El telefono se conecta a /api/avisos/telefono (Server-Sent Events) y
recibe la lista entera de avisos de WhatsApp sin ver cada vez que cambia. Con esa lista
muestra lo nuevo y quita de la barra lo que ya no esta: un aviso deja de estar cuando
queda visto, y queda visto al leer ese chat (en el WhatsApp del telefono, que Evolution
cuenta con un READ, o en Jarvis) o al tocar la notificacion.

Mandar la lista entera (y no "lo nuevo") hace que reconectar sea solo volver a mirar.
Decision de Ed (2026-12-08): solo los avisos importantes de WhatsApp, no cada mensaje.
Jarvis pasivo (2026-12-16): tambien lo que Jarvis le entrega a la persona (entrega.py: el
resumen «Al día», recordatorios) si ella dejo encendido el canal del telefono. Esos llevan
"canal": "jarvis" y un id que empieza con «jv».

APK v15, sin notificacion fija (Ed, 2026-12-17: nada permanente en la barra): la conexion en
vivo solo queda abierta con la app en pantalla. Con la app cerrada el telefono revisa cada
15 min con una consulta suelta (/api/avisos/telefono/pendientes, la misma lista, mas lo que
tiene hora para sus alarmas: telefono_programados.py). Cada item lleva una «clave» (la misma
de la alarma) para no mostrar dos veces lo mismo. Se anota cuando se supo de cada telefono
(telefono_contacto) para ver en Integraciones y en Cuentas si le estan llegando.

Reuniones (2026-12-17): el aviso de una reunion que empieza (calendario.py, Google u Outlook)
tambien va al telefono, con el mismo canal del telefono de entrega.py. Lleva "canal": "jarvis",
"tipo": "reunion" y jid vacio: al tocarlo, la web abre el Calendario.

Correos y lo demas (2026-12-30): los avisos de Gmail y Outlook, «reconecta tu…», las salas y los
resumenes de reuniones tambien van al telefono, con el mismo canal del telefono de entrega.py.

APK v16 (2026-12-30): con la app cerrada, una señal sin contenido por Firebase (push_firebase.py)
le dice que venga a buscar la lista ya. La revision de cada 15 min queda de respaldo.

APK v17: un correo importante trae «detalle» (lo que se ve al desplegar la notificacion: resumen, por
que y que se sugiere) y «respuestas» (sus botones; con ellas va tambien «Responder»). El boton solo
abre la app con el borrador. Los APK de antes no miran esas claves y siguen con «texto».
"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone

from . import avisos, basedatos, entrega, push_firebase, whatsapp_agenda

DIAS = 2              # lo mas viejo que se notifica
MAXIMO = 20
REVISAR_CADA = 3.0    # segundos entre miradas a la base
LATIDO = 40.0         # el telefono corta si no oye nada en 100 s
ANOTAR_CADA = 300.0   # mientras la conexion sigue abierta, cada cuanto se anota «en linea»
# Mas que esto sin saber del telefono: algo lo frena. Con el telefono quieto (Doze) Android
# espacia la revision de cada 15 min; 3 h ya no es normal salvo de noche.
SIN_CONTACTO = timedelta(hours=3)
COMO = {"conectado", "en_linea", "consulta"}
# Lo que el APK v15 dice de sus permisos (EstadoTelefono.java): solo estas claves.
# alarmas_exactas: si Android deja poner las alarmas a la hora justa (recordatorios, reuniones).
ESTADO_SI_NO = ("avisos", "notificaciones", "canal_jarvis", "canal_whatsapp", "bateria", "alarmas_exactas",
                "microfono", "lentes_cerca", "lentes_voz")
# Los lentes (por el telefono, lentes/EstadoLentes.kt): si la app esta registrada en Meta AI.
LENTES_REGISTRO = {"registrado", "conectando", "desconectando", "sin_conectar", "no_disponible"}
APARATO = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MAX_APARATOS = 5   # por persona: los mas viejos se borran


def pendientes(usuario_id: str) -> list[dict]:
    """Los avisos de WhatsApp sin ver de los ultimos dias, el mas nuevo primero."""
    desde = (datetime.now(timezone.utc) - timedelta(days=DIAS)).isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        filas = [dict(f) for f in con.execute(
            "SELECT id, hilo, remitente, resumen, creado, ayuda FROM avisos WHERE usuario_id = ? AND app = 'whatsapp' "
            "AND visto = 0 AND sale IS NULL AND resumen_id IS NULL AND creado >= ? ORDER BY creado DESC LIMIT ?",
            (usuario_id, desde, MAXIMO))]
    agenda = whatsapp_agenda.nombres(usuario_id) if filas else {}
    salida = []
    jarvis = _nombre_si_habla(usuario_id, filas)
    for f in filas:
        remitente = str(f["remitente"] or "")
        telefono = re.search(r"\(\+(\d+)\)\s*$", remitente)
        nombre = None
        for clave in (whatsapp_agenda.normalizar(telefono.group(1)) if telefono else "", f["hilo"]):
            if clave and clave in agenda:
                nombre = agenda[clave]
                break
        if not nombre:
            nombre = re.sub(r"\s*\(\+\d+\)\s*$", "", remitente).strip() or "WhatsApp"
        salida.append({"id": f["id"], "jid": f["hilo"], "nombre": nombre,
                       "texto": str(f["resumen"] or "")[:650], "creado": f["creado"],
                       **_ayuda_para_el_telefono(f, jarvis)})
    salida += entrega.para_el_telefono(usuario_id, dias=DIAS, maximo=MAXIMO)
    salida += reuniones_para_el_telefono(usuario_id)
    salida += los_demas_para_el_telefono(usuario_id, desde)
    salida += resumenes_para_el_telefono(usuario_id, desde)
    salida.sort(key=lambda a: a["creado"], reverse=True)
    return salida[:MAXIMO]


def sin_enlaces(resumen: str) -> str:
    """El resumen de la campanita sin las lineas con enlaces (Grabar / No grabar): en la barra no se tocan."""
    lineas = [l for l in str(resumen or "").splitlines() if "http" not in l]
    return "\n".join(lineas).strip()[:650]   # cabe entero un aviso contado por Jarvis (avisos_texto)


def reuniones_para_el_telefono(usuario_id: str) -> list[dict]:
    """Los avisos de reuniones sin ver, si la persona dejo encendido el canal del telefono."""
    if not entrega.canales(usuario_id)["telefono"]:
        return []
    # Una reunion que ya empezo hace rato no sirve en la barra: solo las de las ultimas 3 horas.
    desde = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT id, app, ref, remitente, resumen, creado FROM avisos WHERE usuario_id = ? AND tipo = 'reunion' "
            "AND visto = 0 AND creado >= ? ORDER BY creado DESC LIMIT ?", (usuario_id, desde, MAXIMO)).fetchall()
    return [{"id": f["id"], "jid": "", "nombre": f"📅 {f['remitente'] or 'Reunión'}",
             "texto": sin_enlaces(f["resumen"]), "creado": f["creado"], "canal": "jarvis",
             "tipo": "reunion", "clave": f"{f['app']}:{f['ref']}"} for f in filas]


def los_demas_para_el_telefono(usuario_id: str, desde: str) -> list[dict]:
    """Correos importantes, «reconecta tu…», salas y resumenes de reuniones, sin ver. Antes solo
    llegaban al telefono por la copia de WhatsApp, que ya no existe (2026-12-30). Con telefono = 1:
    los de antes de este cambio no lo tienen y no salen todos de golpe al actualizar."""
    if not entrega.canales(usuario_id)["telefono"]:
        return []
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT id, app, ref, hilo, remitente, resumen, creado, tipo, ayuda FROM avisos WHERE usuario_id = ? "
            "AND app NOT IN ('whatsapp', 'jarvis') AND tipo != 'reunion' AND telefono = 1 AND visto = 0 "
            "AND sale IS NULL AND resumen_id IS NULL AND creado >= ? ORDER BY creado DESC LIMIT ?", (usuario_id, desde, MAXIMO)).fetchall()
    jarvis = _nombre_si_habla(usuario_id, filas)
    return [{"id": f["id"], "jid": "", "nombre": avisos.titulo_corto(f["app"], f["tipo"], f["remitente"]),
             "texto": sin_enlaces(f["resumen"]), "creado": f["creado"], "canal": "jarvis",
             "tipo": f["tipo"], "clave": f"{f['app']}:{f['ref']}", **_ayuda_para_el_telefono(f, jarvis)} for f in filas]


def resumenes_para_el_telefono(usuario_id: str, desde: str) -> list[dict]:
    """Una sola notificacion por varios avisos que llegaron juntos (avisos_juntos): se quita sola cuando ya no queda
    ninguno sin ver. Al tocarla se abre la campanita (avisos.al_tocar)."""
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT id, texto, creado FROM avisos_resumenes r WHERE usuario_id = ? AND visto = 0 AND creado >= ? "
            "AND EXISTS (SELECT 1 FROM avisos WHERE resumen_id = r.id AND visto = 0) ORDER BY creado DESC LIMIT ?",
            (usuario_id, desde, MAXIMO)).fetchall()
    jarvis = avisos.nombre_del_asistente(usuario_id) if filas else ""
    return [{"id": f["id"], "jid": "", "nombre": jarvis, "texto": f["texto"], "creado": f["creado"], "canal": "jarvis",
             "tipo": "resumen", "clave": f"resumen:{f['id']}", "detalle": f["texto"].replace("\n\n", "\n")} for f in filas]


def _nombre_si_habla(usuario_id: str, filas) -> str:
    """El nombre del asistente, solo si hace falta para alguno de estos avisos."""
    return avisos.nombre_del_asistente(usuario_id) if any(f["ayuda"] for f in filas) else ""


def _ayuda_para_el_telefono(f, jarvis: str) -> dict:
    """Un aviso que cuenta Jarvis (avisos_texto): va a su nombre y con sus botones (APK v17+). {} si es sencillo.
    Los botones y «Responder» abren la app: desde la notificacion no se manda nada."""
    ayuda = avisos.leer_ayuda(f["ayuda"])
    if not ayuda or not ayuda.get("texto"):
        return {}
    return {"nombre": jarvis, "detalle": ayuda["texto"].replace("\n\n", "\n"),   # la linea vacia le quita sitio al texto
            "acciones": [{"clave": a["clave"], "texto": a["texto"]} for a in avisos.acciones(ayuda)]}


def vistos_del_hilo(usuario_id: str, app: str, identificador: str) -> int:
    """Se abrio ese correo en Jarvis (por el id de su hilo o el suyo): sus avisos quedan vistos, tambien los que
    esperaban para salir. Solo con los avisos que cuenta Jarvis; a los demas les siguen como siempre."""
    if not identificador or not avisos.avisos_texto.encendida(usuario_id):
        return 0
    corto = identificador.removeprefix("o:")
    with basedatos.conexion() as con:
        cuantos = con.execute(
            "UPDATE avisos SET visto = 1 WHERE usuario_id = ? AND app = ? AND tipo = 'correo' AND visto = 0 AND "
            "(hilo IN (?, ?) OR hilo IN (SELECT hilo FROM avisos WHERE usuario_id = ? AND app = ? AND ref = ?))",
            (usuario_id, app, corto, f"o:{corto}", usuario_id, app, corto)).rowcount
    if cuantos:
        push_firebase.senal(usuario_id, nuevo=False)
    return cuantos


def vistos_del_chat(usuario_id: str, jid: str) -> int:
    """Marca vistos los avisos de WhatsApp de un chat (se leyo). Devuelve cuantos."""
    if not jid:
        return 0
    with basedatos.conexion() as con:
        cuantos = con.execute("UPDATE avisos SET visto = 1 WHERE usuario_id = ? AND app = 'whatsapp' "
                              "AND hilo = ? AND visto = 0", (usuario_id, jid)).rowcount
    if cuantos:
        push_firebase.senal(usuario_id, nuevo=False)   # que se quiten de la barra del telefono
    return cuantos


async def flujo(usuario_id: str, peticion, revisar: float = REVISAR_CADA, latido: float = LATIDO,
                anotar: float = ANOTAR_CADA):
    """Server-Sent Events: la lista cada vez que cambia (y la primera vez siempre)."""
    anterior = None
    callado = 0.0
    sin_anotar = 0.0
    while not await peticion.is_disconnected():
        lista = await asyncio.to_thread(pendientes, usuario_id)
        if lista != anterior:
            anterior = lista
            callado = 0.0
            yield f"data: {json.dumps({'avisos': lista}, ensure_ascii=False)}\n\n"
        elif callado >= latido:
            callado = 0.0
            yield ": latido\n\n"
        if sin_anotar >= anotar:
            sin_anotar = 0.0
            await asyncio.to_thread(_anotar_sin_fallar, usuario_id, "en_linea")
        await asyncio.sleep(revisar)
        callado += revisar
        sin_anotar += revisar


# --------------------------------------------------------------------------
# Cuando se supo del telefono de cada persona
# --------------------------------------------------------------------------

def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def anotar_contacto(usuario_id: str, como: str, version: int | None = None) -> None:
    """El servicio del telefono abrio la conexion (conectado), sigue con ella abierta
    (en_linea) o hizo la consulta de respaldo (consulta). version: la del APK si la dijo."""
    if not usuario_id or como not in COMO:
        return
    cuando = _ahora().isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        con.execute(f"INSERT INTO telefono_contacto (usuario_id, {como}, version) VALUES (?, ?, ?) "
                    f"ON CONFLICT (usuario_id) DO UPDATE SET {como} = excluded.{como}, "
                    "version = COALESCE(excluded.version, telefono_contacto.version)",
                    (usuario_id, cuando, version))


def anotar_desde(usuario_id: str, como: str, cabeceras) -> None:
    """Lo mismo, leyendo la version de la app de la cabecera X-Jarvis-Movil-Version."""
    from . import movil_version

    _anotar_sin_fallar(usuario_id, como, movil_version.leer_cabecera(cabeceras))


def _anotar_sin_fallar(usuario_id: str, como: str, version: int | None = None) -> None:
    try:
        anotar_contacto(usuario_id, como, version)
    except Exception as error:  # noqa: BLE001 - anotar nunca corta los avisos
        print(f"  AVISO: no pude anotar el contacto del telefono: {error}")


def _resumen(fila) -> dict:
    momentos = [m for m in (fila["conectado"], fila["en_linea"], fila["consulta"]) if m]
    ultimo = max(momentos) if momentos else None
    minutos = None
    if ultimo:
        try:
            minutos = max(0, int((_ahora() - datetime.fromisoformat(ultimo)).total_seconds() // 60))
        except ValueError:
            minutos = None
    return {"ultimo": ultimo, "minutos": minutos, "conectado": fila["conectado"], "en_linea": fila["en_linea"],
            "consulta": fila["consulta"], "version": fila["version"],
            "alerta": minutos is not None and minutos * 60 > SIN_CONTACTO.total_seconds()}


def contacto(usuario_id: str) -> dict:
    """Lo ultimo que se supo del telefono de esta persona. ultimo None: nunca (o APK < v15
    que tampoco abrio la conexion desde que existe esta tabla)."""
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM telefono_contacto WHERE usuario_id = ?", (usuario_id,)).fetchone()
    if fila is None:
        return {"ultimo": None, "minutos": None, "conectado": None, "en_linea": None, "consulta": None,
                "version": None, "alerta": False}
    return _resumen(fila)


def contactos() -> dict[str, dict]:
    """El de todos (pestana Cuentas, solo superadmins)."""
    with basedatos.conexion() as con:
        filas = con.execute("SELECT * FROM telefono_contacto").fetchall()
    return {f["usuario_id"]: _resumen(f) for f in filas}


# --------------------------------------------------------------------------
# Como tiene cada telefono los permisos (APK v15+)
# --------------------------------------------------------------------------

def _texto(valor, largo: int = 40) -> str | None:
    limpio = re.sub(r"[^A-Za-z0-9 _.+()-]", "", str(valor or ""))[:largo].strip()
    return limpio or None


def _entero(valor, maximo: int) -> int | None:
    if isinstance(valor, bool) or not isinstance(valor, int) or not 0 <= valor <= maximo:
        return None
    return valor


def limpiar_estado(datos: dict) -> dict:
    """Solo lo conocido y con el tipo esperado: lo demas se descarta (nada de identificadores)."""
    estado = {}
    for clave in ESTADO_SI_NO:
        if isinstance(datos.get(clave), bool):
            estado[clave] = datos[clave]
    for clave, maximo in (("version", 10**6), ("android", 999)):
        numero = _entero(datos.get(clave), maximo)
        if numero is not None:
            estado[clave] = numero
    for clave in ("fabricante", "modelo"):
        texto = _texto(datos.get(clave))
        if texto:
            estado[clave] = texto
    if datos.get("lentes_registro") in LENTES_REGISTRO:
        estado["lentes_registro"] = datos["lentes_registro"]
    return estado


def guardar_estado(usuario_id: str, aparato: str, datos: dict) -> dict:
    """Lo que dijo un aparato de esta persona (reemplaza lo anterior de ese aparato)."""
    if not usuario_id or not APARATO.match(str(aparato or "")):
        raise ValueError("aparato invalido")
    if not isinstance(datos, dict):
        raise ValueError("estado invalido")
    estado = limpiar_estado(datos)
    cuando = _ahora().isoformat(timespec="seconds")
    with basedatos.conexion() as con:
        # Cuando se vieron los lentes conectados al telefono por ultima vez: si ahora no estan,
        # se queda el momento de antes (para decir «lentes: sin contacto hace 2 h»).
        anterior = con.execute("SELECT estado FROM telefono_aparatos WHERE usuario_id = ? AND aparato = ?",
                               (usuario_id, aparato)).fetchone()
        if estado.get("lentes_cerca"):
            estado["lentes_visto"] = cuando
        elif anterior:
            try:
                visto = json.loads(anterior["estado"]).get("lentes_visto")
            except ValueError:
                visto = None
            if visto:
                estado["lentes_visto"] = visto
        con.execute("INSERT INTO telefono_aparatos (usuario_id, aparato, estado, reportado) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (usuario_id, aparato) DO UPDATE SET estado = excluded.estado, "
                    "reportado = excluded.reportado", (usuario_id, aparato, json.dumps(estado), cuando))
        con.execute("DELETE FROM telefono_aparatos WHERE usuario_id = ? AND aparato NOT IN ("
                    "SELECT aparato FROM telefono_aparatos WHERE usuario_id = ? ORDER BY reportado DESC LIMIT ?)",
                    (usuario_id, usuario_id, MAX_APARATOS))
    push_firebase.guardar_token(usuario_id, aparato, datos.get("token_push"))
    return {**estado, "reportado": cuando}


def _minutos_desde(momento: str | None) -> int | None:
    if not momento:
        return None
    try:
        return max(0, int((_ahora() - datetime.fromisoformat(momento)).total_seconds() // 60))
    except ValueError:
        return None


def _aparato(fila) -> dict:
    try:
        estado = json.loads(fila["estado"])
    except ValueError:
        estado = {}
    salida = {**estado, "reportado": fila["reportado"], "minutos": _minutos_desde(fila["reportado"])}
    if estado.get("lentes_visto"):
        salida["lentes_minutos"] = _minutos_desde(estado["lentes_visto"])
    return salida


def aparatos(usuario_id: str) -> list[dict]:
    """Los aparatos de esta persona, el que reporto mas reciente primero. [] = app vieja (< v15)."""
    with basedatos.conexion() as con:
        filas = con.execute("SELECT * FROM telefono_aparatos WHERE usuario_id = ? ORDER BY reportado DESC",
                            (usuario_id,)).fetchall()
    return [_aparato(f) for f in filas]


def diagnostico(usuario_id: str) -> dict:
    """Ultimo contacto + como tiene los permisos cada aparato (Integraciones › Avisos)."""
    return {**contacto(usuario_id), "aparatos": aparatos(usuario_id)}


def diagnosticos() -> dict[str, dict]:
    """El de todos los que alguna vez tuvieron telefono (pestana Cuentas, solo superadmins)."""
    salida = {uid: {**c, "aparatos": []} for uid, c in contactos().items()}
    with basedatos.conexion() as con:
        filas = con.execute("SELECT * FROM telefono_aparatos ORDER BY reportado DESC").fetchall()
    vacio = {"ultimo": None, "minutos": None, "conectado": None, "en_linea": None, "consulta": None,
             "version": None, "alerta": False}
    for f in filas:
        salida.setdefault(f["usuario_id"], {**vacio, "aparatos": []})["aparatos"].append(_aparato(f))
    return salida
