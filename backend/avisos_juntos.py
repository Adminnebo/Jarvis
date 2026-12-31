"""Cuando sale cada aviso que cuenta Jarvis, y si sale solo o junto con otros.

Solo para quien tiene esos avisos (avisos_texto.encendida):

- Un hilo o un chat con un aviso sin ver no acumula: el nuevo lo reemplaza y cuenta las dos cosas.
- Lo urgente sale enseguida y solo. Lo importante sin prisa espera ESPERA por si llega algo mas.
- Al cumplirse la espera, con JUNTAR o mas sin mostrar sale una sola notificacion que las cuenta por orden de
  urgencia (avisos_texto.redactar_juntos); con menos, cada una la suya.
- Si caen varios urgentes casi a la vez, el primero sale solo y los que siguen se juntan sin esperar mas de un minuto.

Todo lo que espera esta en la base (avisos.sale, avisos.original) desde antes de escribir su texto: un reinicio no
pierde nada, la primera vuelta saca lo que ya tocaba. Lo que la persona abre mientras tanto ya no sale.

De lo que sale junto no se paga el texto completo de cada cosa: se escribe la primera vez que se abre la lista
(completar), que mientras tanto ya muestra el resumen de una linea.
"""

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import avisos, avisos_seguimiento, avisos_texto, basedatos, push_firebase

ESPERA = timedelta(minutes=3)
JUNTAR = 3
RAFAGA = timedelta(seconds=60)          # un urgente a menos de esto de otro ya no sale solo
ESPERA_RAFAGA = timedelta(seconds=30)   # con la vuelta (CADA) y lo que tarde en escribirse, no pasa de un minuto
CADA = 5
MAX_INTENTOS = 2                        # de escribirlo con IA antes de sacarlo sencillo
MAX_COMPLETAR = 4
MAX_PREVIOS = 4                         # avisos sin ver del mismo hilo que se le recuerdan al modelo
DIAS_ORIGINAL = 2                       # lo que se guarda el correo de algo que nadie abrio
PREFIJO = "rs"

_candado = threading.Lock()
_sacando: set[str] = set()              # avisos que se estan escribiendo ahora
_completando: dict[str, threading.Lock] = {}
_ultima_limpieza = 0.0


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(cuando: datetime) -> str:
    return cuando.isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Llega algo importante
# --------------------------------------------------------------------------

def recibir(usuario, usuario_id: str, app: str, correo: dict, hilo: str | None, ref: str, resumen: str, urgente: bool) -> None:
    """Lo guarda y, si le toca salir ya, lo saca."""
    from . import entrega

    al_telefono = app == "whatsapp" or entrega.canales(usuario_id)["telefono"]
    original = {k: correo[k] for k in ("id", "de", "para", "cc", "cuando", "asunto", "sin_leer") if correo.get(k) is not None}
    original["texto"] = (correo.get("texto") or "")[:avisos_texto.MAX_ORIGINAL]
    ahora, id_aviso = _ahora(), uuid.uuid4().hex[:12]
    with _candado, basedatos.conexion() as con:
        del_hilo = [f for f in con.execute(
            "SELECT id, urgente, sale FROM avisos WHERE usuario_id = ? AND app = ? AND hilo = ? AND visto = 0 "
            "AND sale IS NOT NULL", (usuario_id, app, hilo or "")) if f["id"] not in _sacando]
        urgente = urgente or any(f["urgente"] for f in del_hilo)
        ya = not al_telefono or urgente and not con.execute(
            "SELECT 1 FROM avisos WHERE usuario_id = ? AND urgente = 1 AND (salio > ? OR sale IS NOT NULL AND visto = 0 "
            f"AND id NOT IN ({','.join('?' * len(del_hilo)) or repr('')}))",
            (usuario_id, _iso(ahora - RAFAGA), *(f["id"] for f in del_hilo))).fetchone()
        sale = min([_iso(ahora if ya else ahora + (ESPERA_RAFAGA if urgente else ESPERA)), *(f["sale"] for f in del_hilo)])
        nuevo = con.execute(
            "INSERT OR IGNORE INTO avisos (id, usuario_id, app, ref, hilo, remitente, asunto, resumen, tipo, creado, telefono, "
            "urgente, sale, salio, original) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'correo', ?, ?, ?, ?, ?, ?)",
            (id_aviso, usuario_id, app, ref, hilo, (correo.get("de") or "")[:200], (correo.get("asunto") or "")[:300],
             resumen[:avisos.MAX_RESUMEN], _iso(ahora), int(al_telefono), int(urgente), sale,
             _iso(ahora) if ya and al_telefono else None, json.dumps(original, ensure_ascii=False))).rowcount == 1
        if not nuevo:
            return
        _reemplazar(con, [f["id"] for f in del_hilo], id_aviso)   # todavia no habian salido: salen dentro de este
        if ya:
            _sacando.add(id_aviso)
    if ya:
        try:
            _sacar_solo(_leer(id_aviso), usuario)
        finally:
            _soltar([id_aviso])


def _reemplazar(con, ids: list[str], por: str) -> None:
    con.executemany("UPDATE avisos SET visto = 1, reemplazado_por = ?, original = NULL WHERE id = ? AND visto = 0",
                    [(por, i) for i in ids])


def _leer(id_aviso: str) -> dict:
    with basedatos.conexion() as con:
        return dict(con.execute("SELECT * FROM avisos WHERE id = ?", (id_aviso,)).fetchone())


def _soltar(ids: list[str]) -> None:
    with _candado:
        _sacando.difference_update(ids)


def _correo_de(f: dict) -> dict:
    try:
        datos = json.loads(f["original"] or "{}")
    except ValueError:
        datos = {}
    return {"de": f["remitente"] or "", "asunto": f["asunto"] or "", "texto": f["resumen"] or "", **datos}


def _previos(f: dict) -> list[dict]:
    """Los avisos del mismo hilo o chat que este reemplaza, del mas viejo al mas nuevo: los que siguen sin ver y los
    que se juntaron con el antes de salir."""
    if not f["hilo"]:
        return []
    with basedatos.conexion() as con:
        filas = [dict(x) for x in con.execute(
            "SELECT * FROM avisos WHERE usuario_id = ? AND app = ? AND hilo = ? AND tipo = 'correo' AND visto = 0 "
            "AND sale IS NULL AND id != ?", (f["usuario_id"], f["app"], f["hilo"], f["id"]))]
        por = [f["id"]]
        while por:
            juntados = [dict(x) for x in con.execute(
                f"SELECT * FROM avisos WHERE reemplazado_por IN ({','.join('?' * len(por))})", por)]
            filas += juntados
            por = [x["id"] for x in juntados]
    return sorted(filas, key=lambda x: x["creado"])


def _contado(f: dict) -> str:
    return (avisos.leer_ayuda(f["ayuda"]) or {}).get("texto") or f["resumen"] or ""


# --------------------------------------------------------------------------
# Sale
# --------------------------------------------------------------------------

def _sumar_intento(ids: list[str]) -> None:
    with basedatos.conexion() as con:
        con.executemany("UPDATE avisos SET intentos = intentos + 1 WHERE id = ?", [(i,) for i in ids])


def _sacar_solo(f: dict, usuario) -> None:
    usuario_id, app, hilo, correo = f["usuario_id"], f["app"], f["hilo"], _correo_de(f)
    previos = _previos(f)
    ayuda = None
    if usuario is not None and f["intentos"] < MAX_INTENTOS:
        _sumar_intento([f["id"]])
        ayuda = avisos_texto.redactar(usuario, usuario_id, app, correo, hilo, [_contado(p) for p in previos[-MAX_PREVIOS:]])
    texto = ayuda["texto"] if ayuda else _sencillo(f, previos)
    with basedatos.conexion() as con:
        salio = con.execute(
            "UPDATE avisos SET sale = NULL, salio = ?, resumen = ?, ayuda = ?, original = CASE WHEN ? THEN NULL ELSE original END "
            "WHERE id = ? AND visto = 0 AND sale IS NOT NULL",
            (_iso(_ahora()), texto[:avisos.MAX_RESUMEN], json.dumps(ayuda, ensure_ascii=False) if ayuda else None,
             bool(ayuda), f["id"])).rowcount == 1
        if salio:
            _reemplazar(con, [p["id"] for p in previos], f["id"])
    if not salio:
        return   # lo leyo mientras se escribia
    if ayuda:
        avisos.en_la_conversacion(usuario_id, f["id"], ayuda["texto"], avisos.sobre_que(f))
    if f["telefono"]:
        push_firebase.senal(usuario_id)
        avisos._web_push(usuario_id, f["id"], f["ref"], hilo, f["remitente"], texto, "correo", app, bool(ayuda),
                         tag=f"{'wa' if app == 'whatsapp' else app}:{hilo or f['ref']}"[:120])   # el navegador tambien lo reemplaza
    _seguir(f, correo, ayuda)


def _sencillo(f: dict, previos: list[dict]) -> str:
    """Sin IA: el resumen de una linea y, si reemplaza a otro, lo que decia."""
    antes = _contado(previos[-1]).split("\n\n")[0] if previos else ""
    return f"{f['resumen']}\n\nAntes: {antes}" if antes else f["resumen"]


def _seguir(f: dict, correo: dict, ayuda: dict | None) -> None:
    try:
        avisos_seguimiento.programar(f["usuario_id"], f["app"], correo, f["hilo"], f["ref"], ayuda)
    except Exception as error:  # noqa: BLE001 - el aviso ya salio
        print(f"  AVISO: no se anoto el seguimiento: {type(error).__name__}")


def _sacar_juntos(filas: list[dict], usuario) -> None:
    """Una sola notificacion por todas. Los avisos quedan en la campanita, cada uno con lo suyo."""
    usuario_id = filas[0]["usuario_id"]
    filas = sorted(filas, key=lambda f: (not f["urgente"], f["creado"]))
    previos = {f["id"]: _previos(f) for f in filas}
    cosas = [{**_correo_de(f), "app": f["app"], "resumen": f["resumen"], "urgente": bool(f["urgente"]),
              "previos": [_contado(p) for p in previos[f["id"]][-MAX_PREVIOS:]]} for f in filas]
    dicho = None
    if usuario is not None and max(f["intentos"] for f in filas) < MAX_INTENTOS:
        _sumar_intento([f["id"] for f in filas])
        dicho = avisos_texto.redactar_juntos(usuario, cosas, avisos_texto.perfil(usuario_id))
    id_resumen, ahora = PREFIJO + uuid.uuid4().hex[:10], _iso(_ahora())
    with basedatos.conexion() as con:
        quedan = [i for i, f in enumerate(filas) if con.execute(
            "UPDATE avisos SET sale = NULL, salio = ?, resumen_id = ? WHERE id = ? AND visto = 0 AND sale IS NOT NULL",
            (ahora, id_resumen, f["id"])).rowcount]
        if not quedan:
            return
        for i in quedan:
            _reemplazar(con, [p["id"] for p in previos[filas[i]["id"]]], filas[i]["id"])
        if dicho and len(quedan) == len(filas):
            texto = dicho["texto"]
            orden = dicho["orden"] + list(range(len(dicho["orden"]), len(filas)))
        else:   # no se pudo escribir, o leyo alguna mientras tanto
            texto = avisos_texto.sencillo_juntos(avisos_texto.nombre_de_pila(usuario), [cosas[i] for i in quedan])
            orden = quedan
        con.execute("INSERT INTO avisos_resumenes (id, usuario_id, texto, orden, creado) VALUES (?, ?, ?, ?, ?)",
                    (id_resumen, usuario_id, texto, json.dumps([filas[i]["id"] for i in orden]), ahora))
    avisos.en_la_conversacion(usuario_id, id_resumen, texto, "Junta varios: " + "; ".join(
        avisos.sobre_que(filas[i]) for i in orden))
    push_firebase.senal(usuario_id)
    _web_push_juntos(usuario_id, id_resumen, texto)
    for i in (dicho or {}).get("esperan", []):
        if i in quedan:
            _seguir(filas[i], cosas[i], {"espera": True})


def _web_push_juntos(usuario_id: str, id_resumen: str, texto: str) -> None:
    from . import push_web

    push_web.avisar(usuario_id, {"id": id_resumen, "titulo": avisos.nombre_del_asistente(usuario_id), "texto": texto,
                                 "tag": f"resumen:{id_resumen}", "url": f"/?aviso={id_resumen}"})


# --------------------------------------------------------------------------
# Lo que ya le toca salir
# --------------------------------------------------------------------------

def sacar_lo_que_toca(usuario_id: str) -> None:
    from . import dispositivos

    with _candado:
        ahora = _iso(_ahora())
        with basedatos.conexion() as con:
            filas = [dict(f) for f in con.execute(
                "SELECT * FROM avisos WHERE usuario_id = ? AND sale IS NOT NULL AND visto = 0 ORDER BY creado, rowid", (usuario_id,))
                     if f["id"] not in _sacando]
        if not any(f["sale"] <= ahora for f in filas):
            return
        tomados = [f["id"] for f in filas]
        _sacando.update(tomados)
    try:
        filas = [f for f in filas if not _leido_fuera(f)]
        urgentes = [f for f in filas if f["urgente"]]
        usuario = dispositivos.usuario_para(usuario_id)
        if len(filas) >= JUNTAR or len(urgentes) >= 2:   # dos urgentes que esperan: ya salio otro solo antes
            _sacar_juntos(filas, usuario)
            return
        if not any(f["sale"] <= ahora and not f["urgente"] for f in filas):
            _soltar([f["id"] for f in filas if not f["urgente"]])   # siguen esperando lo suyo
            filas = urgentes
        for f in sorted(filas, key=lambda f: not f["urgente"]):
            _sacar_solo(f, usuario)
    finally:
        _soltar(tomados)


def _leido_fuera(f: dict) -> bool:
    """Lo abrio en Gmail o en Outlook mientras esperaba. Solo si al llegar estaba sin leer y no fue Jarvis quien lo
    marco (recordatorios.py lee correos por su cuenta). Si no se puede saber, no se leyo."""
    from . import correos_leidos, gmail, integraciones, microsoft, outlook

    correo = _correo_de(f)
    if correo.get("sin_leer") is not True or not correo.get("id"):
        return False
    try:
        if f["app"] == "gmail":
            token = gmail.token_de_acceso(integraciones.conexion(f["usuario_id"])["token"])
            leido = "UNREAD" not in (gmail._api("GET", f"/messages/{correo['id']}", token, params={"format": "minimal"}).get("labelIds") or [])
        else:
            leido = microsoft._api("GET", f"/me/messages/{correo['id']}", outlook.token(f["usuario_id"]),
                                   params={"$select": "isRead"}).get("isRead") is True
        if not leido or correos_leidos.marcas(f["usuario_id"], f["app"], [correo["id"]]):
            return False
    except Exception as error:  # noqa: BLE001 - ante la duda, sale
        print(f"  AVISO: no se pudo ver si un correo ya se leyo: {type(error).__name__}")
        return False
    return avisos.marcar_visto(f["usuario_id"], f["id"])


# --------------------------------------------------------------------------
# El texto completo de lo que salio junto, al abrir la lista
# --------------------------------------------------------------------------

def completar(usuario_id: str, id_aviso: str) -> dict | None:
    """El aviso con su texto completo, escrito ahora si faltaba. None si no es suyo. Si no se puede escribir,
    vuelve como estaba, con su resumen de una linea."""
    from . import dispositivos

    with _candado:
        candado = _completando.setdefault(id_aviso, threading.Lock())
    with candado:   # abrir la lista dos veces no lo paga dos veces
        with basedatos.conexion() as con:
            fila = con.execute("SELECT * FROM avisos WHERE id = ? AND usuario_id = ? AND sale IS NULL", (id_aviso, usuario_id)).fetchone()
        if fila is None:
            return None
        f = dict(fila)
        usuario = dispositivos.usuario_para(usuario_id)
        if f["original"] and not f["ayuda"] and not f["visto"] and usuario is not None and f["intentos"] < MAX_COMPLETAR:
            _sumar_intento([id_aviso])
            correo = _correo_de(f)
            ayuda = avisos_texto.redactar(usuario, usuario_id, f["app"], correo, f["hilo"], [_contado(p) for p in _previos(f)[-MAX_PREVIOS:]])
            if ayuda:
                f.update(ayuda=json.dumps(ayuda, ensure_ascii=False), resumen=ayuda["texto"])
                with basedatos.conexion() as con:
                    con.execute("UPDATE avisos SET ayuda = ?, resumen = ?, original = NULL WHERE id = ?", (f["ayuda"], f["resumen"], id_aviso))
                if not avisos_seguimiento.anotado(usuario_id, f["app"], f["hilo"], f["ref"]):
                    _seguir(f, correo, ayuda)
    return {"id": id_aviso, "resumen": f["resumen"], "ayuda": avisos.leer_ayuda(f["ayuda"]),
            "acciones": avisos.acciones(avisos._con_botones(f))}


# --------------------------------------------------------------------------
# El reloj
# --------------------------------------------------------------------------

def _con_algo_que_toca() -> list[str]:
    with basedatos.conexion() as con:
        return [f["usuario_id"] for f in con.execute(
            "SELECT DISTINCT usuario_id FROM avisos WHERE sale <= ? AND visto = 0", (_iso(_ahora()),))]


def _limpiar_originales() -> None:
    """El correo guardado de lo que ya se vio, o de lo que nadie abrio en DIAS_ORIGINAL, no hace falta."""
    global _ultima_limpieza
    if time.monotonic() - _ultima_limpieza < 3600 and _ultima_limpieza:
        return
    _ultima_limpieza = time.monotonic()
    with basedatos.conexion() as con:
        con.execute("UPDATE avisos SET original = NULL WHERE original IS NOT NULL AND (visto = 1 OR sale IS NULL AND creado < ?)",
                    (_iso(_ahora() - timedelta(days=DIAS_ORIGINAL)),))
    with _candado:
        _completando.clear()


def _seguro(usuario_id: str) -> None:
    try:
        sacar_lo_que_toca(usuario_id)
    except Exception as error:  # noqa: BLE001 - lo de una persona no frena a las demas; se intenta en la proxima vuelta
        print(f"  AVISO: fallo sacar los avisos de {usuario_id}: {type(error).__name__}")


def una_vuelta(ejecutor=None) -> None:
    for usuario_id in _con_algo_que_toca():
        if ejecutor:
            ejecutor.submit(_seguro, usuario_id)   # escribir el de una persona no atrasa los de las demas
        else:
            _seguro(usuario_id)
    _limpiar_originales()


def arrancar() -> None:
    ejecutor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="avisos-juntos")

    def vigilar() -> None:
        while True:
            try:
                una_vuelta(ejecutor)
            except Exception as error:  # noqa: BLE001
                print(f"  AVISO: fallo la vuelta de los avisos juntos: {type(error).__name__}")
            time.sleep(CADA)

    threading.Thread(target=vigilar, name="avisos-juntos", daemon=True).start()
