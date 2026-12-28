"""Las tareas del equipo en el Monitor de Nebo (pestana Tareas): verlas, crearlas, moverlas y reasignarlas.

Solo para las personas de JARVIS_MONITOR_TAREAS_USUARIOS (ids de Jarvis separados por coma): a los demas ni se
les ofrece. Sin lista no entra nadie. Va por el gancho del Monitor: POST {JARVIS_MONITOR_TAREAS_URL} con la
cabecera x-api-key: {JARVIS_MONITOR_TAREAS_CLAVE}. Es una clave aparte de la de los tickets de soporte.

- Se hace de una, sin pedir el si: todo se puede deshacer (moverla de vuelta, reasignarla) y queda en el
  historial de la tarea con el nombre de quien lo pidio. Borrar no se puede desde aqui.
- La persona y la tarea se dicen por su nombre («ponsela a Ana», «la de los pagos»). Si da con varias, se
  devuelven para preguntar cual; nunca se elige una al azar.
- No son las de Google Tasks (google_tareas.py), que son personales de cada quien, ni los tickets (tickets.py).
"""

import os
import re
import threading
import unicodedata

import httpx

URL_POR_DEFECTO = "https://monitor.neboaiconsulting.com/hooks/tareas"
TIEMPO = 10.0
MAX_LISTA = 25

HERRAMIENTAS = ("ver_tareas_monitor", "crear_tarea_monitor", "cambiar_tarea_monitor")
SIN_ACCESO = "No tienes acceso a las tareas del Monitor desde Jarvis."

NOMBRE_ESTADO = {"pendiente": "pendiente", "en_curso": "en progreso", "revision": "en revision", "hecha": "completada"}
_ESTADOS = {
    "pendiente": "pendiente", "pendientes": "pendiente", "por hacer": "pendiente", "sin empezar": "pendiente",
    "en curso": "en_curso", "en progreso": "en_curso", "progreso": "en_curso", "en proceso": "en_curso",
    "proceso": "en_curso", "curso": "en_curso", "empezada": "en_curso", "haciendo": "en_curso",
    "revision": "revision", "en revision": "revision", "revisar": "revision", "por revisar": "revision",
    "hecha": "hecha", "hechas": "hecha", "hecho": "hecha", "completada": "hecha", "completadas": "hecha",
    "completado": "hecha", "completa": "hecha", "terminada": "hecha", "terminadas": "hecha", "lista": "hecha",
    "listo": "hecha", "cerrada": "hecha", "finalizada": "hecha",
}
_PRIORIDADES = {"baja": "baja", "low": "baja", "media": "media", "normal": "media", "medium": "media",
                "alta": "alta", "high": "alta", "urgente": "urgente", "urgent": "urgente"}
_YO = {"yo", "mi", "me", "a mi", "para mi", "conmigo", "mia", "mias"}
_NADIE = {"nadie", "ninguno", "ninguna", "sin asignar", "sin responsable", "a nadie", "sin nadie", "quitar", "libre"}
_VACIAS = {"la", "el", "los", "las", "de", "del", "que", "y", "a", "en", "un", "una", "lo", "con", "para", "por",
           "tarea", "tareas", "esa", "ese", "sobre"}

_crear = threading.Lock()   # la misma orden dos veces seguidas no deja dos tareas


class ErrorTareas(Exception):
    """Algo que se le puede decir a la persona tal cual."""


def _env(nombre: str, por_defecto: str = "") -> str:
    return os.getenv(nombre, "").strip() or por_defecto


def configurado() -> bool:
    return bool(_env("JARVIS_MONITOR_TAREAS_CLAVE"))


def permitido(usuario_id: str) -> bool:
    lista = {u.strip().lower() for u in _env("JARVIS_MONITOR_TAREAS_USUARIOS").split(",") if u.strip()}
    return configurado() and (usuario_id or "").strip().lower() in lista


def _cliente() -> httpx.Client:
    """El cliente HTTP. Las pruebas lo cambian por uno con httpx.MockTransport."""
    return httpx.Client(timeout=TIEMPO)


def _pedir(accion: str, **datos) -> dict:
    escribe = accion != "ver"
    try:
        with _cliente() as http:
            r = http.post(_env("JARVIS_MONITOR_TAREAS_URL", URL_POR_DEFECTO), json={"accion": accion, **datos},
                          headers={"x-api-key": _env("JARVIS_MONITOR_TAREAS_CLAVE")})
    except httpx.HTTPError as error:
        raise ErrorTareas("El Monitor no respondio." + (
            " No se si llego a guardarse: mira con ver_tareas_monitor antes de repetirlo." if escribe else
            " Prueba otra vez en un momento.")) from error
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = {}
    if r.status_code in (401, 404, 429):
        raise ErrorTareas("El Monitor no le acepto la entrada a Jarvis. Hay que revisar la conexion.")
    if r.status_code >= 300 or not isinstance(cuerpo, dict) or not cuerpo.get("ok"):
        motivo = cuerpo.get("error") if isinstance(cuerpo, dict) else ""
        raise ErrorTareas(f"El Monitor no lo acepto: {motivo or f'error {r.status_code}'}.")
    return cuerpo


# --------------------------------------------------------------------------
# De lo que se dice a lo que el Monitor entiende
# --------------------------------------------------------------------------

def _plano(texto) -> str:
    sin = unicodedata.normalize("NFD", str(texto or "").casefold())
    return " ".join(re.sub(r"[^a-z0-9ñ ]+", " ", "".join(c for c in sin if not unicodedata.combining(c))).split())


def _estado(texto: str) -> str:
    plano = _plano(str(texto or "").replace("_", " "))
    plano = re.sub(r"^(a|como|en la columna|columna) ", "", plano)
    if plano not in _ESTADOS:
        raise ErrorTareas(f"No conozco el estado «{texto}»: es pendiente, en progreso, en revision o completada.")
    return _ESTADOS[plano]


def _prioridad(texto: str) -> str:
    if _plano(texto) not in _PRIORIDADES:
        raise ErrorTareas(f"No conozco la prioridad «{texto}»: es baja, media, alta o urgente.")
    return _PRIORIDADES[_plano(texto)]


def _fecha(texto: str) -> str | None:
    texto = str(texto or "").strip()
    if _plano(texto) in {"sin fecha", "quitar", "ninguna"}:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        raise ErrorTareas("La fecha va como AAAA-MM-DD (ej. 2027-01-15).")
    return texto


def _por_nombre(lista: list[dict], dicho: str) -> list[dict]:
    """Los de esa lista con ese nombre: exacto, por palabras enteras o, si no, por como empiezan."""
    dichas = _plano(dicho).split()
    if not dichas:
        return []
    exactos = [x for x in lista if _plano(x["nombre"]) == " ".join(dichas)]
    if exactos:
        return exactos
    enteras = [x for x in lista if set(dichas) <= set(_plano(x["nombre"]).split())]   # «Luis» no es «Luisa»
    return enteras or [x for x in lista if all(any(p.startswith(d) for p in _plano(x["nombre"]).split()) for d in dichas)]


def _persona(texto: str, tablero: dict, quien) -> str | None:
    """El id en el Monitor de esa persona; None = sin asignar."""
    plano = _plano(texto)
    if plano in _NADIE:
        return None
    if plano in _YO:
        texto = getattr(quien, "nombre", "") or ""
    usuarios = tablero.get("usuarios") or []
    hallados = _por_nombre(usuarios, texto)
    if len(hallados) != 1:
        nombres = ", ".join(u["nombre"] for u in usuarios)
        raise ErrorTareas(f"No se a quien te refieres con «{texto}». En el Monitor estan: {nombres}.")
    return hallados[0]["id"]


def _proyecto(texto: str, tablero: dict) -> str | None:
    if _plano(texto) in {"ninguno", "sin proyecto", "quitar"}:
        return None
    proyectos = tablero.get("proyectos") or []
    hallados = _por_nombre(proyectos, texto)
    if len(hallados) != 1:
        nombres = ", ".join(p["nombre"] for p in proyectos) or "ninguno"
        raise ErrorTareas(f"No encuentro el proyecto «{texto}». Los que hay: {nombres}.")
    return hallados[0]["id"]


def _nombre(lista: list[dict], id_: str | None, si_no: str) -> str:
    return next((x["nombre"] for x in lista if x["id"] == id_), si_no)


def _linea(t: dict, tablero: dict) -> str:
    partes = [f"«{t['titulo']}»", NOMBRE_ESTADO.get(t["columna"], t["columna"]),
              _nombre(tablero.get("usuarios") or [], t.get("responsable"), "sin asignar"),
              f"prioridad {t['prioridad']}"]
    if t.get("vence"):
        partes.append(f"vence {t['vence']}")
    return "- " + " · ".join(partes) + f" (id {t['id']})"


def _parecidas(tareas: list[dict], dicho: str) -> list[dict]:
    """Las tareas que calzan con lo dicho: por id, titulo exacto, todas las palabras o, si no, las mas parecidas."""
    por_id = [t for t in tareas if t["id"] == str(dicho or "").strip()]
    if por_id:
        return por_id
    plano = _plano(dicho)
    exactas = [t for t in tareas if _plano(t["titulo"]) == plano]
    if exactas:
        return exactas
    palabras = [p for p in plano.split() if p not in _VACIAS]
    if not palabras:
        return []

    def puntos(t: dict) -> int:
        titulo = _plano(t["titulo"]).split()
        return sum(any(x.startswith(p[:max(4, len(p) - 2)]) for x in titulo) for p in palabras)

    con = [(puntos(t), t) for t in tareas]
    mejor = max((n for n, _ in con), default=0)
    if mejor == 0 or mejor * 2 < len(palabras):
        return []
    return [t for n, t in con if n == mejor]


def _una(tablero: dict, dicho: str) -> dict:
    """La tarea de la que hablan. Las completadas solo cuentan si no hay una abierta que calce."""
    tareas = tablero.get("tareas") or []
    halladas = (_parecidas([t for t in tareas if t["columna"] != "hecha"], dicho)
                or _parecidas([t for t in tareas if t["columna"] == "hecha"], dicho))
    if not halladas:
        raise ErrorTareas(f"No encuentro una tarea como «{dicho}» en el Monitor. Pidele otra pista del titulo.")
    if len(halladas) > 1:
        lista = "\n".join(_linea(t, tablero) for t in halladas[:6])
        raise ErrorTareas(f"Hay {len(halladas)} que calzan con «{dicho}». Pregunta cual (por el titulo) y repite "
                          f"con su id:\n{lista}")
    return halladas[0]


# --------------------------------------------------------------------------
# Lo que hacen las herramientas
# --------------------------------------------------------------------------

# Lo de hoy, en el orden de la vista «Hoy» del Monitor (que lo decide el, no Jarvis).
_HOY = (("vencida", "Vencidas"), ("ahora", "Para hoy"), ("revision", "En revision, falta el visto bueno"))
_PESO = {"urgente": 0, "alta": 1, "media": 2, "baja": 3}


def _de_hoy(tareas: list[dict], tablero: dict) -> str:
    partes, vistas = [], 0
    for clave, titulo in _HOY:
        grupo = sorted((t for t in tareas if t.get("hoy") == clave), key=lambda t: _PESO.get(t["prioridad"], 2))
        if grupo:
            vistas += len(grupo)
            partes.append(f"{titulo} ({len(grupo)}):\n" + "\n".join(_linea(t, tablero) for t in grupo[:12])
                          + (f"\n(y {len(grupo) - 12} mas)" if len(grupo) > 12 else ""))
    otras = sum(t["columna"] != "hecha" for t in tareas) - vistas
    empezadas = sum(t.get("hoy") == "empezada" for t in tareas)
    resto = (f"Ademas hay {otras} abiertas que no tocan hoy" + (f" ({empezadas} ya en progreso)" if empezadas else "")
             + "; dilo en pocas palabras, sin listarlas.") if otras > 0 else ""
    if not partes:
        return f"Nada para hoy en el Monitor. {resto}".strip()
    return ("Lo de hoy en el Monitor. Di cuantas son y las mas importantes primero, corto; los ids no se leen.\n"
            + "\n".join(partes) + (f"\n{resto}" if resto else ""))


def ver(quien, estado: str = "", persona: str = "", buscar: str = "") -> str:
    tablero = _pedir("ver")
    tareas = tablero.get("tareas") or []
    if _plano(estado) in {"hoy", "para hoy", "de hoy"}:
        if persona.strip() and _plano(persona) not in {"todos", "todas", "equipo"}:
            de = _persona(persona, tablero, quien)
            tareas = [t for t in tareas if (t.get("responsable") or None) == de]
        return _de_hoy(tareas, tablero)
    # «¿que tiene pendiente Ana?» es todo lo que le falta, tambien lo que esta en progreso o en revision.
    if estado.strip() and _plano(estado) not in {"todas", "todo", "abiertas", "pendiente", "pendientes"}:
        columna = _estado(estado)
        tareas = [t for t in tareas if t["columna"] == columna]
    elif _plano(estado) not in {"todas", "todo"} and not buscar.strip():
        tareas = [t for t in tareas if t["columna"] != "hecha"]
    if persona.strip() and _plano(persona) not in {"todos", "todas", "equipo"}:
        de = _persona(persona, tablero, quien)
        tareas = [t for t in tareas if (t.get("responsable") or None) == de]
    if buscar.strip():
        tareas = _parecidas(tareas, buscar)
    if not tareas:
        return "No hay tareas asi en el Monitor."
    lineas = [_linea(t, tablero) for t in tareas[:MAX_LISTA]]
    if len(tareas) > MAX_LISTA:
        lineas.append(f"(y {len(tareas) - MAX_LISTA} mas)")
    if len(tareas) == 1 and tareas[0].get("descripcion"):
        lineas.append(f"  Detalle: {tareas[0]['descripcion']}")
    return (f"{len(tareas)} tareas del Monitor (hoy es {tablero.get('hoy')}). Resume: cuantas y las importantes; los "
            "ids no se leen.\n" + "\n".join(lineas))


def crear(quien, titulo: str, descripcion: str = "", asignar_a: str = "", prioridad: str = "", vence: str = "",
          estado: str = "", proyecto: str = "") -> str:
    titulo = " ".join(str(titulo or "").split())[:200]
    if not titulo:
        raise ErrorTareas("Falta el titulo de la tarea.")
    with _crear:
        tablero = _pedir("ver")
        igual = next((t for t in tablero.get("tareas") or []
                      if t["columna"] != "hecha" and _plano(t["titulo"]) == _plano(titulo)), None)
        if igual:
            return ("Ya hay una tarea abierta con ese titulo, no hice otra. Si querian cambiarla, usa "
                    f"cambiar_tarea_monitor:\n{_linea(igual, tablero)}")
        tarea: dict = {"titulo": titulo, "descripcion": str(descripcion or "").strip(),
                       "responsable": _persona(asignar_a, tablero, quien) if asignar_a.strip() else None}
        if prioridad.strip():
            tarea["prioridad"] = _prioridad(prioridad)
        if vence.strip():
            tarea["vence"] = _fecha(vence)
        if estado.strip():
            tarea["columna"] = _estado(estado)
        if proyecto.strip():
            tarea["proyecto"] = _proyecto(proyecto, tablero)
        hecha = _pedir("crear", tarea=tarea, quien=quien.nombre)["tarea"]
    return f"Creada en el Monitor. Dilo en una frase corta, con a quien quedo:\n{_linea(hecha, tablero)}"


def cambiar(quien, tarea: str, estado: str = "", asignar_a: str = "", prioridad: str = "", vence: str = "",
            titulo: str = "", descripcion: str = "", proyecto: str = "") -> str:
    tablero = _pedir("ver")
    # Todo se entiende antes de tocar nada: si un dato no vale, la tarea queda como estaba.
    columna = _estado(estado) if estado.strip() else ""
    cambios: dict = {}
    if asignar_a.strip():
        cambios["responsable"] = _persona(asignar_a, tablero, quien)
    if prioridad.strip():
        cambios["prioridad"] = _prioridad(prioridad)
    if vence.strip():
        cambios["vence"] = _fecha(vence)
    if titulo.strip():
        cambios["titulo"] = " ".join(titulo.split())[:200]
    if descripcion.strip():
        cambios["descripcion"] = descripcion.strip()
    if proyecto.strip():
        cambios["proyecto"] = _proyecto(proyecto, tablero)
    if not columna and not cambios:
        raise ErrorTareas("Falta que cambiarle: el estado, a quien va, la prioridad, la fecha o el texto.")
    t = _una(tablero, tarea)
    cambios = {k: v for k, v in cambios.items() if (t.get(k) or None) != v}
    if columna == t["columna"]:
        columna = ""
    if not columna and not cambios:
        return f"Ya estaba asi, no cambie nada:\n{_linea(t, tablero)}"
    despues = t
    if cambios:
        despues = _pedir("editar", id=t["id"], cambios=cambios, quien=quien.nombre)["tarea"]
    if columna:
        try:
            despues = _pedir("mover", id=t["id"], columna=columna, quien=quien.nombre)["tarea"]
        except ErrorTareas as error:
            if cambios:
                raise ErrorTareas(f"Le cambie los datos, pero no se movio a {NOMBRE_ESTADO[columna]}. {error}") from error
            raise
    return f"Hecho en el Monitor. Dilo en una frase corta:\n{_linea(despues, tablero)}"


def para_prompt(nombre_usuario: str) -> str:
    return f"""

Tareas del equipo en el Monitor (el «Monitor EC2», el tablero de Nebo):
- `crear_tarea_monitor`, `cambiar_tarea_monitor` (moverla a en progreso, en revision o completada, y
  reasignarla) y `ver_tareas_monitor`. Son para «agrega una tarea al monitor», «ponle a [alguien del
  equipo] la tarea de...», «pasa la de... a revision», «dame las tareas del equipo».
- «¿Que tengo pendiente hoy?», «¿que me toca?», «¿que tengo para hoy?»: llama a `ver_tareas_monitor` con
  estado «hoy» y persona «yo». Si pregunta por reuniones o por su agenda, eso sale del calendario.
- Hazlo de una, sin pedir el si: se puede deshacer. Si no dice para quien es, creala sin asignar y dilo;
  no lo preguntes. Si pide varias, crea cada una. Si dice «para mi», asignasela a {nombre_usuario}.
- Si hay varias tareas que calzan, pregunta cual por el titulo. No se pueden borrar desde aqui.
- «Mis tareas de Google», «mi lista» y los recordatorios siguen con sus herramientas; algo que falla y va
  a soporte es un ticket. Si {nombre_usuario} dice «monitor», «el tablero» o nombra a alguien del equipo, es aqui."""
