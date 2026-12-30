"""Rutas de la vista de calendario (/apps/calendario). Con la sesion de la persona y
siempre sobre SUS calendarios: Google (el token de su Gmail, apps_calendario.py) y
Outlook (por Zernio, apps_calendario_outlook.py; sus ids empiezan por «o:»).

Con las dos cuentas se piden a la vez y se juntan. Si una falla, la otra sale igual y la
que fallo va en `fallas`, con su nombre; el error solo corta cuando no queda ninguna."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import apps_calendario, gmail, integraciones, microsoft, outlook, zernio
from . import apps_calendario_outlook as aco
from .google_calendario import ErrorGoogleCalendario

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_DIAS = 62
VIDA_LISTA = 300

router = APIRouter()
_cache_calendarios: dict[tuple[str, str], tuple[float, list[dict]]] = {}
NOMBRE = {"google": "Google", "outlook": "Outlook"}
CONECTAR = {"google": "/integraciones/gmail/conectar", "outlook": "/integraciones/outlook/conectar"}


def _error(status: int, mensaje: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje, **extra})


class _Fallo(Exception):
    """`sin_calendario`: la cuenta esta bien pero nunca dio permiso al calendario (no es una falla
    si la otra cuenta si lo tiene)."""

    def __init__(self, respuesta: JSONResponse, mensaje: str = "", reconectar: bool = False,
                 sin_calendario: bool = False):
        super().__init__(mensaje)
        self.respuesta, self.mensaje = respuesta, mensaje
        self.reconectar, self.sin_calendario = reconectar, sin_calendario


def _sin_cuenta(cuenta: str, mensaje: str, *, sin_calendario: bool = False, **extra) -> _Fallo:
    """409: falta conectar (o reconectar) esa cuenta."""
    return _Fallo(_error(409, mensaje, conectar=True, cuenta=cuenta, **extra), mensaje, reconectar=True,
                  sin_calendario=sin_calendario)


def _acceso(peticion: Request) -> tuple[str, dict, set[str]]:
    """(token, conexion de Gmail, permisos) de quien pide, o _Fallo."""
    usuario_id = peticion.state.usuario.id
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        raise _sin_cuenta("google", "Conecta tu Google para ver tu calendario.")
    try:
        token = gmail.token_de_acceso(conexion["token"])
        permisos = gmail.permisos(conexion["token"])
    except gmail.ErrorGmail as error:
        if not error.revocado:
            raise _Fallo(_error(502, "Google no respondió. Inténtalo en un momento."),
                         "Google no respondió.") from error
        integraciones.marcar_desconectado(usuario_id, str(error))
        raise _sin_cuenta("google", "Google retiró el acceso: vuelve a conectar.") from error
    if gmail.CALENDARIO not in permisos:
        raise _sin_cuenta("google", "Reconecta tu Google y marca la casilla del calendario.",
                          sin_calendario=True, reconectar=True)
    return token, conexion, permisos


def _outlook(peticion: Request) -> tuple[str, str, str]:
    """(cuenta de Zernio, direccion, zona) de quien pide, o _Fallo."""
    usuario_id = peticion.state.usuario.id
    cuenta_id = integraciones.cuenta_outlook(usuario_id)
    if not cuenta_id:
        raise _sin_cuenta("outlook", "Conecta tu Outlook para ver tu calendario.")
    return cuenta_id, outlook.direccion(usuario_id), integraciones.horario(usuario_id)["zona"]


def _traducir(peticion: Request, error: Exception) -> _Fallo:
    """Cualquier error de una cuenta, dicho para la persona."""
    if isinstance(error, _Fallo):
        return error
    if isinstance(error, ErrorGoogleCalendario):
        if error.revocado or error.sin_permiso:
            return _sin_cuenta("google", "Reconecta tu Google para usar el calendario.", reconectar=True)
        return _Fallo(_error(502, str(error)), f"Google no respondió: {error}")
    if isinstance(error, zernio.ErrorZernio):
        # Sin permiso solo para el calendario: su correo sigue bien, asi que no se da por desconectado.
        if error.codigo == "account_scope_missing":
            return _sin_cuenta("outlook", "A tu Outlook le falta el permiso del calendario: vuelve a conectarlo.",
                               reconectar=True)
        mensaje = str(outlook.explicar(peticion.state.usuario.id, error))
        if error.status == 412 or (error.codigo or "") in outlook.PERDIDO:
            return _sin_cuenta("outlook", mensaje, reconectar=True)
        return _Fallo(_error(502, mensaje), mensaje)
    if isinstance(error, httpx.HTTPError):
        return _Fallo(_error(502, "No hubo respuesta. Inténtalo en un momento."), "No hubo respuesta.")
    raise error


def _manejar(funcion):
    import functools

    @functools.wraps(funcion)
    def envuelta(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        except aco.NoSePuede as error:
            return _error(400, str(error))
        except (_Fallo, ErrorGoogleCalendario, zernio.ErrorZernio, httpx.HTTPError) as error:
            peticion = kwargs.get("peticion") or next(a for a in args if isinstance(a, Request))
            return _traducir(peticion, error).respuesta
    return envuelta


def _guardados(peticion: Request, cuenta: str, leer) -> list[dict]:
    clave = (peticion.state.usuario.id, cuenta)
    guardada = _cache_calendarios.get(clave)
    if guardada and time.time() - guardada[0] < VIDA_LISTA:
        return guardada[1]
    lista = leer()
    _cache_calendarios[clave] = (time.time(), lista)
    return lista


def _calendarios(peticion: Request, token: str, conexion: dict, permisos: set[str]) -> list[dict]:
    if gmail.CALENDARIOS not in permisos:
        return [{"id": "primary", "nombre": conexion["cuenta"], "color": "#039be5", "texto": "#000000",
                 "principal": True, "puede_editar": True}]
    return _guardados(peticion, "google", lambda: apps_calendario.calendarios(token))


def _calendarios_outlook(peticion: Request, cuenta_id: str) -> list[dict]:
    return _guardados(peticion, f"outlook:{cuenta_id}", lambda: aco.calendarios(cuenta_id))


def _exigir(lista: list[dict], calendario: str) -> None:
    propio = next((c for c in lista if c["id"] == calendario), None)
    if not propio or not propio["puede_editar"]:
        mensaje = "No puedes cambiar eventos de ese calendario."
        raise _Fallo(_error(403, mensaje), mensaje)


def _escribible(peticion: Request, token: str, conexion: dict, permisos: set[str], calendario: str) -> None:
    _exigir(_calendarios(peticion, token, conexion, permisos), calendario)


def _outlook_escribible(peticion: Request, calendario: str) -> tuple[str, str, str]:
    cuenta_id, direccion, zona = _outlook(peticion)
    _exigir(_calendarios_outlook(peticion, cuenta_id), calendario)
    return cuenta_id, direccion, zona


# --------------------------------------------------------------------------
# Las dos cuentas a la vez
# --------------------------------------------------------------------------

def _cuentas(usuario_id: str) -> list[str]:
    conexion = integraciones.conexion(usuario_id)
    google = bool(conexion and conexion["estado"] == "conectado" and conexion["token"])
    return (["google"] if google else []) + (["outlook"] if integraciones.cuenta_outlook(usuario_id) else [])


def _falla(cuenta: str, mensaje: str, reconectar: bool = False) -> dict:
    return {"cuenta": cuenta, "nombre": NOMBRE[cuenta], "mensaje": mensaje,
            "enlace": CONECTAR[cuenta] if reconectar else None}


def _reunir(peticion: Request, tareas: dict) -> tuple[dict, list[dict]]:
    """Corre la tarea de cada cuenta en paralelo: ({cuenta: resultado}, fallas). Si ninguna
    salio, el error de la que mas dice."""
    def una(par):
        try:
            return par[0], par[1](), None
        except (_Fallo, ErrorGoogleCalendario, zernio.ErrorZernio, httpx.HTTPError) as error:
            return par[0], None, _traducir(peticion, error)

    with ThreadPoolExecutor(max_workers=2) as grupo:
        partes = list(grupo.map(una, tareas.items()))
    fallos = [(cuenta, fallo) for cuenta, _, fallo in partes if fallo]
    if fallos and len(fallos) == len(partes):
        raise min(fallos, key=lambda f: f[1].sin_calendario)[1]
    return ({cuenta: valor for cuenta, valor, fallo in partes if not fallo},
            [_falla(cuenta, fallo.mensaje, fallo.reconectar) for cuenta, fallo in fallos if not fallo.sin_calendario])


@router.get("/apps/calendario")
def pagina():
    return FileResponse(WEB / "apps-calendario.html")


def _perdida(usuario_id: str, app: str) -> bool:
    """Si esa cuenta se cayo sola (cuando la persona la quita, no queda error)."""
    conexion = integraciones.conexion(usuario_id, app)
    return bool(conexion and conexion["estado"] != "conectado" and conexion["error"])


@router.get("/api/apps/calendario/estado")
def estado(peticion: Request):
    """Las cuentas con calendario y, aparte, las que hay que reconectar."""
    usuario_id = peticion.state.usuario.id
    con_outlook = bool(integraciones.cuenta_outlook(usuario_id))
    cuentas, fallas, lista, reconectar = [], [], True, False
    if "google" in _cuentas(usuario_id):
        try:
            _, conexion, permisos = _acceso(peticion)
            lista = gmail.CALENDARIOS in permisos
            cuentas.append({"id": "google", "nombre": "Google", "cuenta": conexion["cuenta"]})
        except (_Fallo, httpx.HTTPError) as error:
            fallo = _traducir(peticion, error)
            if not fallo.reconectar:   # Google no respondio: sigue siendo su cuenta, y lo dira la lista
                conexion = integraciones.conexion(usuario_id)
                cuentas.append({"id": "google", "nombre": "Google", "cuenta": conexion["cuenta"]})
            else:
                reconectar = True
                if not fallo.sin_calendario:
                    fallas.append(_falla("google", fallo.mensaje, True))
    elif con_outlook and _perdida(usuario_id, "gmail"):
        fallas.append(_falla("google", "Tu Google se desconectó.", True))
    if con_outlook:
        cuentas.append({"id": "outlook", "nombre": "Outlook", "cuenta": outlook.direccion(usuario_id)})
    elif _perdida(usuario_id, "outlook"):
        fallas.append(_falla("outlook", "Tu Outlook se desconectó.", True))
    salida = {
        "conectado": bool(cuentas), "cuentas": cuentas, "fallas": fallas, "lista": lista,
        # La app de Microsoft de Jarvis solo pide el correo: el calendario de Outlook va por Zernio.
        "outlook_disponible": zernio.configurado() and not microsoft.configurado(),
    }
    if not cuentas and reconectar:
        salida["reconectar"] = True
    return salida


@router.get("/api/apps/calendario/calendarios")
@_manejar
def calendarios(peticion: Request):
    def google():
        return _calendarios(peticion, *_acceso(peticion))

    def de_outlook():
        return _calendarios_outlook(peticion, _outlook(peticion)[0])

    tareas = {"google": google, "outlook": de_outlook}
    cuentas = _cuentas(peticion.state.usuario.id) or ["google"]   # sin ninguna: el error que pide conectar
    listas, fallas = _reunir(peticion, {c: tareas[c] for c in cuentas})
    return {"calendarios": [{**c, "cuenta": cuenta} for cuenta, lista in listas.items() for c in lista],
            "fallas": fallas}


def _fecha(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


@router.get("/api/apps/calendario/eventos")
@_manejar
def eventos(peticion: Request, desde: str, hasta: str, calendarios: str = ""):
    try:
        if (_fecha(hasta) - _fecha(desde)).days > MAX_DIAS:
            return _error(400, "El rango es demasiado largo.")
    except ValueError:
        return _error(400, "Fechas no validas.")
    pedidos = [c for c in calendarios.split(",") if c]

    def elegidos(lista):   # solo calendarios de la persona
        propios = {c["id"]: c["puede_editar"] for c in lista}
        return [(c, propios[c]) for c in pedidos or propios if c in propios]

    def sin_leer(cuenta, lista, fallidos):
        nombres = ", ".join(f"«{c['nombre']}»" for c in lista if c["id"] in fallidos)
        return [_falla(cuenta, f"No se pudo leer {nombres}.")] if nombres else []

    def google():
        token, conexion, permisos = _acceso(peticion)
        lista, fallidos = _calendarios(peticion, token, conexion, permisos), []
        encontrados = apps_calendario.eventos_de(token, elegidos(lista), desde, hasta, fallidos=fallidos)
        return encontrados, sin_leer("google", lista, fallidos)

    def de_outlook():
        cuenta_id, direccion, zona = _outlook(peticion)
        lista, fallidos = _calendarios_outlook(peticion, cuenta_id), []
        encontrados, viejo = aco.eventos_de(cuenta_id, elegidos(lista), desde, hasta, zona, direccion,
                                            fallidos=fallidos)
        avisos = sin_leer("outlook", lista, fallidos)
        if viejo:
            avisos.append(_falla("outlook", "No responde ahora: se ve lo último que se leyó."))
        return encontrados, avisos

    tareas = {"google": google, "outlook": de_outlook}
    cuentas = _cuentas(peticion.state.usuario.id) or ["google"]
    if pedidos:   # una cuenta sin ningun calendario a la vista no se consulta
        cuentas = [c for c in cuentas if any(aco.es(p) == (c == "outlook") for p in pedidos)]
    listas, fallas = _reunir(peticion, {c: tareas[c] for c in cuentas})
    return {"eventos": [{**e, "cuenta": cuenta} for cuenta, (lista, _) in listas.items() for e in lista],
            "fallas": fallas + [f for _, avisos in listas.values() for f in avisos]}


class Evento(BaseModel):
    calendario: str = "primary"
    titulo: str | None = None
    inicio: str | None = None
    fin: str | None = None
    todo_el_dia: bool | None = None
    invitados: list[str] | None = None
    meet: bool | None = None
    ubicacion: str | None = None
    descripcion: str | None = None
    aviso_min: int | None = None


@router.post("/api/apps/calendario/eventos")
@_manejar
def crear(peticion: Request, datos: Evento):
    if not datos.inicio or not datos.fin:
        return _error(400, "Falta cuándo es.")
    campos = datos.model_dump(exclude_none=True, exclude={"calendario"})
    campos.setdefault("titulo", "")
    if aco.es(datos.calendario):
        cuenta_id, direccion, zona = _outlook_escribible(peticion, datos.calendario)
        return {**aco.crear(cuenta_id, datos.calendario, campos, zona, direccion), "cuenta": "outlook"}
    token, conexion, permisos = _acceso(peticion)
    _escribible(peticion, token, conexion, permisos, datos.calendario)
    return {**apps_calendario.crear(token, datos.calendario, campos), "cuenta": "google"}


@router.patch("/api/apps/calendario/eventos/{calendario}/{evento_id}")
@_manejar
def cambiar(calendario: str, evento_id: str, peticion: Request, datos: Evento, todos: int = 0):
    campos = datos.model_dump(exclude_none=True, exclude={"calendario"})
    if aco.es(calendario):
        cuenta_id, direccion, zona = _outlook_escribible(peticion, calendario)
        return aco.cambiar(cuenta_id, calendario, evento_id, campos, zona, todos=bool(todos), direccion=direccion)
    token, conexion, permisos = _acceso(peticion)
    _escribible(peticion, token, conexion, permisos, calendario)
    return apps_calendario.cambiar(token, calendario, evento_id, campos, todos=bool(todos))


@router.delete("/api/apps/calendario/eventos/{calendario}/{evento_id}")
@_manejar
def borrar(calendario: str, evento_id: str, peticion: Request, todos: int = 0):
    if aco.es(calendario):
        cuenta_id, _, zona = _outlook_escribible(peticion, calendario)
        aco.borrar(cuenta_id, calendario, evento_id, zona, todos=bool(todos))
        return {"ok": True}
    token, conexion, permisos = _acceso(peticion)
    _escribible(peticion, token, conexion, permisos, calendario)
    apps_calendario.borrar(token, calendario, evento_id, todos=bool(todos))
    return {"ok": True}


class Respuesta(BaseModel):
    respuesta: str


@router.post("/api/apps/calendario/eventos/{calendario}/{evento_id}/respuesta")
@_manejar
def responder(calendario: str, evento_id: str, peticion: Request, datos: Respuesta):
    if aco.es(calendario):
        try:
            return aco.responder(_outlook(peticion)[0], calendario, evento_id, datos.respuesta)
        except ValueError as error:
            return _error(400, str(error))
    token, _, _ = _acceso(peticion)
    try:
        return apps_calendario.responder(token, calendario, evento_id, datos.respuesta)
    except ValueError as error:
        return _error(400, str(error))
