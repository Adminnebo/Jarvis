"""Google Tasks de cada persona, con el token de su conexion de Google (gmail.TAREAS).

Jarvis las lista, y crea o completa en dos pasos como todo lo que cambia algo: la
herramienta prepara y describe el cambio; confirmar_tarea lo hace solo despues del "si".
Las tareas de una reunion se mandan con el boton de la reunion (mandar_de_reunion), que
recuerda cuales ya mando cada persona para no duplicarlas.

Las tareas no se guardan en la base: se piden a Google cada vez.
"""

import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import httpx

from . import basedatos, gmail, integraciones

URL = "https://tasks.googleapis.com/tasks/v1"
VIGENCIA = 600            # lo que dura una tarea preparada esperando el "si"
MAX_LISTAS = 20
MAX_TAREAS = 100          # por lista
_cliente = httpx.Client(timeout=30)
_candado = threading.Lock()


class ErrorTareas(Exception):
    """Algo que se le puede decir a la persona tal cual."""

    def __init__(self, mensaje: str, sin_permiso: bool = False, apagado: bool = False,
                 sin_google: bool = False):
        super().__init__(mensaje)
        self.sin_permiso = sin_permiso
        self.apagado = apagado
        self.sin_google = sin_google   # no tiene Google conectado (o Google retiro el acceso)


SIN_GOOGLE = "No tienes Google conectado: conectalo en Integraciones para usar tus tareas."
SIN_PERMISO = ("Jarvis todavia no puede ver tus tareas de Google: en Integraciones, tarjeta "
               "Google, toca Agregar permisos y marca la casilla de las tareas.")
APAGADO = ("Las tareas de Google todavia no estan activadas en Jarvis (falta encender la "
           "Tasks API en Google Cloud). Avisale a Nebo.")


def _http() -> httpx.Client:
    return _cliente   # las pruebas lo reemplazan por uno con MockTransport


def _api(metodo: str, ruta: str, token: str, **kwargs) -> dict:
    try:
        r = _http().request(metodo, URL + ruta, headers={"authorization": f"Bearer {token}"}, **kwargs)
    except httpx.HTTPError as error:
        raise ErrorTareas(f"No se pudo hablar con Google Tasks: {error}") from error
    if r.status_code < 400:
        return r.json() if r.content else {}
    try:
        error = r.json().get("error") or {}
    except ValueError:
        error = {}
    razones = {d.get("reason") for d in error.get("details") or [] if isinstance(d, dict)}
    razones |= {e.get("reason") for e in error.get("errors") or [] if isinstance(e, dict)}
    if r.status_code == 403 and ("SERVICE_DISABLED" in razones or "accessNotConfigured" in razones):
        raise ErrorTareas(APAGADO, apagado=True)
    if r.status_code == 403:
        raise ErrorTareas(SIN_PERMISO, sin_permiso=True)
    if r.status_code == 401:
        raise ErrorTareas("Google retiro el acceso: vuelve a conectar Google en Integraciones.", sin_google=True)
    if r.status_code == 404:
        raise ErrorTareas("Esa tarea o esa lista ya no existe en Google Tasks.")
    raise ErrorTareas(f"Google Tasks respondio {r.status_code}.")


def token(usuario_id: str) -> str:
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        raise ErrorTareas(SIN_GOOGLE, sin_google=True)
    try:
        acceso = gmail.token_de_acceso(conexion["token"])
        dados = gmail.permisos(conexion["token"])
    except gmail.ErrorGmail as error:
        if error.revocado:
            integraciones.marcar_desconectado(usuario_id, str(error))
        raise ErrorTareas(str(error), sin_google=error.revocado) from error
    if gmail.TAREAS not in dados:
        raise ErrorTareas(SIN_PERMISO, sin_permiso=True)
    return acceso


# ---------------------------------------------------------------- lectura

def listas(acceso: str) -> list[dict]:
    datos = _api("GET", "/users/@me/lists", acceso, params={"maxResults": MAX_LISTAS})
    return [{"id": x["id"], "titulo": x.get("title") or "(sin nombre)"} for x in datos.get("items") or []]


def _vence(texto: str | None) -> str:
    """"2026-12-12T00:00:00.000Z" -> "2026-12-12" (Google solo guarda el dia)."""
    return (texto or "")[:10]


def _tarea(t: dict, lista: dict) -> dict:
    return {"id": t["id"], "lista_id": lista["id"], "lista": lista["titulo"],
            "titulo": (t.get("title") or "").strip() or "(sin titulo)", "notas": (t.get("notes") or "").strip(),
            "vence": _vence(t.get("due")), "hecha": t.get("status") == "completed",
            "hecha_el": (t.get("completed") or "")[:10], "padre": t.get("parent") or "",
            "posicion": t.get("position") or ""}


def de_la_lista(acceso: str, lista: dict, max_tareas: int = 300) -> list[dict]:
    """Todas las tareas de una lista, hechas incluidas, en el orden de Google (la pestaña Tareas).
    Las hechas que Google esconde al "borrar completadas" no salen."""
    salida, pagina = [], None
    while len(salida) < max_tareas:
        params = {"showCompleted": "true", "showHidden": "false", "maxResults": MAX_TAREAS}
        if pagina:
            params["pageToken"] = pagina
        datos = _api("GET", f"/lists/{lista['id']}/tasks", acceso, params=params)
        salida.extend(_tarea(t, lista) for t in datos.get("items") or [] if not t.get("deleted"))
        pagina = datos.get("nextPageToken")
        if not pagina:
            break
    # Como en Google: las de arriba son las de menor posicion; las subtareas, debajo de su madre.
    salida.sort(key=lambda t: t["posicion"])
    madres = [t for t in salida if not t["padre"]]
    hijas = {}
    for t in salida:
        if t["padre"]:
            hijas.setdefault(t["padre"], []).append(t)
    ordenadas = []
    for m in madres:
        ordenadas.append(m)
        ordenadas.extend(hijas.pop(m["id"], []))
    for sueltas in hijas.values():   # la madre no vino (borrada o escondida): al final
        ordenadas.extend(sueltas)
    return ordenadas


def pendientes(usuario_id: str, lista: str = "") -> list[dict]:
    """Las tareas sin completar de todas sus listas (o de la que se llame como `lista`),
    las que vencen primero arriba y las sin fecha al final."""
    acceso = token(usuario_id)
    todas = listas(acceso)
    if lista:
        elegidas = [x for x in todas if x["titulo"].lower() == lista.strip().lower()]
        if not elegidas:
            nombres = ", ".join(x["titulo"] for x in todas) or "ninguna"
            raise ErrorTareas(f"No tienes una lista «{lista}» en Google Tasks. Tus listas: {nombres}.")
        todas = elegidas
    salida = []
    for x in todas:
        datos = _api("GET", f"/lists/{x['id']}/tasks", acceso,
                     params={"showCompleted": "false", "showHidden": "false", "maxResults": MAX_TAREAS})
        salida.extend(_tarea(t, x) for t in datos.get("items") or [] if t.get("status") != "completed")
    salida.sort(key=lambda t: (not t["vence"], t["vence"]))
    return salida


def _buscar_por_id(acceso: str, tarea_id: str) -> dict:
    """La tarea con ese id en cualquiera de sus listas (Jarvis solo conoce el id)."""
    for x in listas(acceso):
        try:
            return _tarea(_api("GET", f"/lists/{x['id']}/tasks/{tarea_id}", acceso), x)
        except ErrorTareas as error:
            if error.sin_permiso or error.apagado:
                raise
    raise ErrorTareas("No encontre esa tarea en tus listas de Google Tasks. Pide ver_tareas para tener el id.")


# ---------------------------------------------------------------- escritura

def _fecha(texto: str) -> str:
    """"2026-12-12" (o una hora completa) -> lo que pide Google en `due`."""
    texto = (texto or "").strip()
    if not texto:
        return ""
    try:
        dia = date.fromisoformat(texto[:10])
    except ValueError as error:
        raise ErrorTareas("La fecha tiene que venir como 2026-12-12.") from error
    return datetime(dia.year, dia.month, dia.day, tzinfo=timezone.utc).isoformat().replace("+00:00", ".000Z")


def crear(acceso: str, titulo: str, notas: str = "", vence: str = "", lista_id: str = "@default") -> dict:
    cuerpo = {"title": titulo[:1024]}
    if notas:
        cuerpo["notes"] = notas[:8192]
    if vence:
        cuerpo["due"] = vence
    return _api("POST", f"/lists/{lista_id}/tasks", acceso, json=cuerpo)


def completar(acceso: str, lista_id: str, tarea_id: str) -> dict:
    return _api("PATCH", f"/lists/{lista_id}/tasks/{tarea_id}", acceso, json={"status": "completed"})


def cambiar(acceso: str, lista_id: str, tarea_id: str, *, titulo: str | None = None, notas: str | None = None,
            vence: str | None = None, hecha: bool | None = None) -> dict:
    """Cambia solo lo que viene. vence="" quita la fecha; hecha=False la vuelve a pendiente."""
    cuerpo: dict = {}
    if titulo is not None:
        if not titulo.strip():
            raise ErrorTareas("La tarea necesita un título.")
        cuerpo["title"] = titulo.strip()[:1024]
    if notas is not None:
        cuerpo["notes"] = notas.strip()[:8192]
    if vence is not None:
        cuerpo["due"] = _fecha(vence) or None
    if hecha is not None:
        cuerpo.update({"status": "completed"} if hecha else {"status": "needsAction", "completed": None})
    if not cuerpo:
        raise ErrorTareas("No hay nada que cambiar.")
    return _api("PATCH", f"/lists/{lista_id}/tasks/{tarea_id}", acceso, json=cuerpo)


def borrar(acceso: str, lista_id: str, tarea_id: str) -> None:
    _api("DELETE", f"/lists/{lista_id}/tasks/{tarea_id}", acceso)


# ---------------------------------------------------------------- en dos pasos (Jarvis)

@dataclass
class Pendiente:
    tipo: str          # "crear" o "completar"
    datos: dict
    creado: float = field(default_factory=time.time)


_pendientes: dict[str, Pendiente] = {}


def _guardar(usuario_id: str, pendiente: Pendiente) -> None:
    with _candado:
        _pendientes[usuario_id] = pendiente


def preparar_crear(usuario_id: str, titulo: str, notas: str = "", fecha: str = "", lista: str = "") -> str:
    titulo = (titulo or "").strip()
    if not titulo:
        raise ErrorTareas("Falta qué hay que hacer (el título de la tarea).")
    vence = _fecha(fecha)
    acceso = token(usuario_id)
    lista_id, nombre = "@default", ""
    if lista.strip():
        todas = listas(acceso)
        elegida = next((x for x in todas if x["titulo"].lower() == lista.strip().lower()), None)
        if elegida is None:
            nombres = ", ".join(x["titulo"] for x in todas) or "ninguna"
            raise ErrorTareas(f"No tienes una lista «{lista}» en Google Tasks. Tus listas: {nombres}.")
        lista_id, nombre = elegida["id"], elegida["titulo"]
    _guardar(usuario_id, Pendiente("crear", {"titulo": titulo, "notas": notas.strip(), "vence": vence,
                                             "lista_id": lista_id, "lista": nombre}))
    detalle = (f" para el {fecha.strip()[:10]}" if vence else "") + (f" en la lista «{nombre}»" if nombre else "")
    return (f"Listo para crear la tarea «{titulo}»{detalle}" + (f" con la nota «{notas.strip()}»" if notas.strip() else "")
            + ". Pregúntale a la persona y llama a confirmar_tarea SOLO si dice que sí.")


def preparar_completar(usuario_id: str, tarea_id: str) -> str:
    acceso = token(usuario_id)
    t = _buscar_por_id(acceso, (tarea_id or "").strip())
    if t["hecha"]:
        raise ErrorTareas(f"«{t['titulo']}» ya estaba completada.")
    _guardar(usuario_id, Pendiente("completar", {"lista_id": t["lista_id"], "tarea_id": t["id"], "titulo": t["titulo"]}))
    return (f"Listo para marcar como hecha «{t['titulo']}»" + (f" (lista {t['lista']})" if t["lista"] else "")
            + ". Pregúntale a la persona y llama a confirmar_tarea SOLO si dice que sí.")


def confirmar(usuario_id: str) -> str:
    with _candado:
        pendiente = _pendientes.pop(usuario_id, None)   # un "si" repetido no hace nada dos veces
    if pendiente is None or time.time() - pendiente.creado > VIGENCIA:
        raise ErrorTareas("No hay ninguna tarea pendiente de confirmar (o pasaron más de 10 minutos).")
    acceso = token(usuario_id)
    d = pendiente.datos
    if pendiente.tipo == "crear":
        crear(acceso, d["titulo"], d["notas"], d["vence"], d["lista_id"])
        return f"Listo: creé la tarea «{d['titulo']}» en tu Google Tasks."
    completar(acceso, d["lista_id"], d["tarea_id"])
    return f"Listo: «{d['titulo']}» quedó como hecha."


# ---------------------------------------------------------------- tareas de una reunion

def mandadas(reunion_id: str, usuario_id: str) -> set[int]:
    """Los numeros (posicion en reuniones.tareas) de las que esta persona ya mando."""
    with basedatos.conexion() as con:
        filas = con.execute("SELECT indice FROM reunion_tareas_google WHERE reunion_id = ? AND usuario_id = ?",
                            (reunion_id, usuario_id)).fetchall()
    return {f[0] for f in filas}


def _anotar(reunion_id: str, usuario_id: str, indice: int, tarea: dict) -> None:
    with basedatos.conexion() as con:
        con.execute("INSERT OR IGNORE INTO reunion_tareas_google (reunion_id, usuario_id, indice, tarea_id, creada) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (reunion_id, usuario_id, indice, tarea.get("id") or "",
                     datetime.now(timezone.utc).isoformat(timespec="seconds")))


def titulo_de(t: dict) -> str:
    que = (t.get("que") or "").strip()
    quien = (t.get("quien") or "").strip()
    return f"{quien}: {que}" if quien and quien != "?" else que


def mandar_de_reunion(usuario_id: str, reunion: dict, tareas: list[dict], enlace: str) -> dict:
    """Crea en su lista principal las tareas de la reunion que todavia no mando.

    `tareas` son las de la reunion con los nombres ya puestos (reuniones.con_nombres_puestos).
    Devuelve {creadas, ya_estaban, mandadas: [indices]}. Si Google falla a la mitad, las
    que alcanzo a crear quedan anotadas y el error dice cuantas."""
    ya = mandadas(reunion["id"], usuario_id)
    faltan = [(i, t) for i, t in enumerate(tareas) if i not in ya and titulo_de(t)]
    if not faltan:
        return {"creadas": 0, "ya_estaban": len(ya), "mandadas": sorted(ya)}
    acceso = token(usuario_id)
    cuando = (reunion.get("inicio") or "")[:10]
    origen = f"De la reunión «{reunion.get('titulo') or 'Reunión'}»" + (f" del {cuando}" if cuando else "")
    creadas = 0
    for i, t in faltan:
        notas = [origen]
        if t.get("cuando"):
            notas.insert(0, f"Para: {t['cuando']}")
        if enlace:
            notas.append(enlace)
        try:
            hecha = crear(acceso, titulo_de(t), "\n".join(notas))
        except ErrorTareas as error:
            if creadas:
                raise ErrorTareas(f"Mandé {creadas} y Google rechazó las demás: {error}") from error
            raise
        _anotar(reunion["id"], usuario_id, i, hecha)
        creadas += 1
    return {"creadas": creadas, "ya_estaban": len(ya), "mandadas": sorted(mandadas(reunion["id"], usuario_id))}
