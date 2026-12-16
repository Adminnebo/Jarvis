"""Rutas de la pestaña Recordatorios (/apps/recordatorios). Todo pasa por recordatorios.py,
siempre con el id de quien pide: nadie ve ni toca los recordatorios, lugares o ubicacion de
otra persona."""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import mapas, recordatorios
from .recordatorios import ErrorRecordatorio

WEB = Path(__file__).resolve().parent.parent / "web"

router = APIRouter()


def _error(status: int, mensaje: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje})


def _yo(peticion: Request) -> str:
    return peticion.state.usuario.id


def _quien(peticion: Request):
    return getattr(peticion.state, "usuario", None)


@router.get("/apps/recordatorios")
def pagina():
    return FileResponse(WEB / "apps-recordatorios.html")


@router.get("/api/recordatorios")
def listar(peticion: Request, cuales: str = "proximos"):
    if cuales not in ("proximos", "pasados", "todos"):
        cuales = "proximos"
    return {"recordatorios": recordatorios.listar(_yo(peticion), cuales)}


class Nuevo(BaseModel):
    texto: str = ""
    cuando: str = ""
    lugar: str = ""
    modo: str = ""


def _con_atribucion(peticion: Request, funcion, *args, **kwargs):
    """Lo que se gasta en mapas al crear o editar se anota a quien lo hizo y a su aparato."""
    from . import consumo

    with consumo.atribuir(_quien(peticion), getattr(peticion.state, "dispositivo", "navegador")):
        return funcion(*args, **kwargs)


@router.post("/api/recordatorios")
def crear(peticion: Request, datos: Nuevo):
    try:
        rec = _con_atribucion(peticion, recordatorios.crear, _yo(peticion), datos.texto, datos.cuando,
                              lugar=datos.lugar, modo=datos.modo, usuario=_quien(peticion))
    except ErrorRecordatorio as error:
        return _error(400, str(error))
    return {"recordatorio": recordatorios.obtener(_yo(peticion), rec["id"]), "resumen": rec["resumen"]}


class Cambio(BaseModel):
    texto: str | None = None
    cuando: str | None = None
    lugar: str | None = None
    modo: str | None = None


@router.patch("/api/recordatorios/{id_rec}")
def editar(id_rec: str, peticion: Request, datos: Cambio):
    try:
        rec = _con_atribucion(peticion, recordatorios.editar, _yo(peticion), id_rec, datos.texto, datos.cuando,
                              datos.lugar, datos.modo, usuario=_quien(peticion))
    except ErrorRecordatorio as error:
        return _error(404 if "No encontre" in str(error) else 400, str(error))
    return {"resumen": rec["resumen"]}


class Posponer(BaseModel):
    minutos: int | None = None
    cuando: str = ""


@router.post("/api/recordatorios/{id_rec}/posponer")
def posponer(id_rec: str, peticion: Request, datos: Posponer):
    try:
        rec = recordatorios.posponer(_yo(peticion), id_rec, datos.minutos, datos.cuando)
    except ErrorRecordatorio as error:
        return _error(404 if "No encontre" in str(error) else 400, str(error))
    return {"resumen": rec["resumen"]}


@router.post("/api/recordatorios/{id_rec}/listo")
def listo(id_rec: str, peticion: Request):
    try:
        recordatorios.listo(_yo(peticion), id_rec)
    except ErrorRecordatorio as error:
        return _error(404, str(error))
    return {"ok": True}


@router.post("/api/recordatorios/{id_rec}/cancelar")
def cancelar(id_rec: str, peticion: Request):
    try:
        recordatorios.cancelar(_yo(peticion), id_rec)
    except ErrorRecordatorio as error:
        return _error(404, str(error))
    return {"ok": True}


@router.delete("/api/recordatorios/{id_rec}")
def borrar(id_rec: str, peticion: Request):
    if not recordatorios.borrar(_yo(peticion), id_rec):
        return _error(404, "No encontre ese recordatorio.")
    return {"ok": True}


# ---------------------------------------------------------------- ajustes y lugares

@router.get("/api/recordatorios-ajustes")
def ver_ajustes(peticion: Request):
    usuario_id = _yo(peticion)
    u = recordatorios.ubicacion(usuario_id)
    return {"ajustes": recordatorios.ajustes(usuario_id), "lugares": recordatorios.lugares(usuario_id),
            "ubicacion": ({"cuando": u["cuando"], "fuente": u["fuente"], "precision_m": u["precision_m"]}
                          if u else None),
            "mapas": mapas.describir()}


@router.put("/api/recordatorios-ajustes")
def guardar_ajustes(peticion: Request, datos: dict):
    try:
        return {"ajustes": recordatorios.guardar_ajustes(_yo(peticion), datos)}
    except ErrorRecordatorio as error:
        return _error(400, str(error))


class Lugar(BaseModel):
    nombre: str = ""
    direccion: str = ""
    lat: float | None = None
    lon: float | None = None


@router.post("/api/recordatorios-lugares")
def guardar_lugar(peticion: Request, datos: Lugar):
    try:
        lugar = _con_atribucion(peticion, recordatorios.guardar_lugar, _yo(peticion), datos.nombre, datos.direccion,
                                datos.lat, datos.lon, usuario=_quien(peticion))
    except ErrorRecordatorio as error:
        return _error(400, str(error))
    return {"lugar": lugar}


@router.delete("/api/recordatorios-lugares/{id_lugar}")
def borrar_lugar(id_lugar: str, peticion: Request):
    if not recordatorios.borrar_lugar(_yo(peticion), id_lugar):
        return _error(404, "No existe ese lugar.")
    return {"ok": True}


# ---------------------------------------------------------------- ubicacion

class Ubicacion(BaseModel):
    lat: float
    lon: float
    precision: float | None = None
    fuente: str = ""


@router.post("/api/recordatorios-ubicacion")
def recibir_ubicacion(peticion: Request, datos: Ubicacion):
    """La manda la app (navegador o APK). Si la persona no lo encendio, no se guarda nada."""
    try:
        guardada = recordatorios.guardar_ubicacion(_yo(peticion), datos.lat, datos.lon, datos.precision,
                                                   datos.fuente)
    except ErrorRecordatorio as error:
        return _error(400, str(error))
    if not guardada:
        return JSONResponse(status_code=409, content={"error": "Compartir ubicacion esta apagado.", "apagado": True})
    return {"ok": True}


@router.delete("/api/recordatorios-ubicacion")
def borrar_ubicacion(peticion: Request):
    """Borra la ultima ubicacion y las direcciones buscadas (no los lugares guardados a mano)."""
    recordatorios.borrar_ubicacion(_yo(peticion))
    return {"ok": True}


@router.get("/api/recordatorios-interpretar")
def interpretar(peticion: Request, cuando: str = ""):
    """Vista previa de «mañana a las 9» mientras se escribe."""
    from datetime import datetime

    usuario_id = _yo(peticion)
    zona = recordatorios.zona_de(usuario_id)
    ahora = datetime.now(zona)
    momento = recordatorios.interpretar(cuando, ahora, recordatorios._hora_manana(recordatorios.ajustes(usuario_id)))  # noqa: SLF001
    if momento is None:
        return {"entendido": False}
    return {"entendido": True, "cuando": momento.isoformat(), "legible": recordatorios.legible(momento, ahora),
            "pasado": momento < ahora}


# ---------------------------------------------------------------- mensajes programados

@router.get("/api/mensajes-programados")
def mensajes(peticion: Request, cuales: str = "pendientes"):
    """Los WhatsApp que la persona pidio mandar mas tarde (mensajes_programados.py): solo los suyos."""
    from . import mensajes_programados

    if cuales not in ("pendientes", "pasados"):
        cuales = "pendientes"
    return {"mensajes": mensajes_programados.listar(_yo(peticion), cuales)}


@router.post("/api/mensajes-programados/{id_msg}/cancelar")
def cancelar_mensaje(id_msg: str, peticion: Request):
    from . import mensajes_programados

    try:
        mensajes_programados.cancelar(_yo(peticion), id_msg)
    except mensajes_programados.ErrorMensaje as error:
        return _error(404 if "No encontre" in str(error) else 409, str(error))
    return {"ok": True}
