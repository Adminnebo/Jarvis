"""Rutas de la pestaña Tareas (/apps/tareas): las listas de Google Tasks de quien
pide, con el token de su conexion de Google. Todo pasa por google_tareas.py; aqui
no se guarda nada (las tareas se piden a Google cada vez)."""

import functools
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import google_tareas, integraciones
from .google_tareas import ErrorTareas

WEB = Path(__file__).resolve().parent.parent / "web"

router = APIRouter()


def _error(status: int, mensaje: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje, **extra})


def _manejar(funcion):
    """ErrorTareas -> la respuesta que entiende la pagina: 409 con conectar/reconectar
    (lleva a Integraciones), 503 si la Tasks API esta apagada, 502 lo demas."""
    @functools.wraps(funcion)
    def envuelta(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        except ErrorTareas as error:
            if error.sin_google:
                return _error(409, str(error), conectar=True)
            if error.sin_permiso:
                return _error(409, str(error), conectar=True, reconectar=True)
            if error.apagado:
                return _error(503, str(error), apagado=True)
            return _error(502, str(error))
    return envuelta


def _lista(acceso: str, lista_id: str) -> dict:
    """La lista, solo si es de la persona (si no, 404 como Google)."""
    lista = next((x for x in google_tareas.listas(acceso) if x["id"] == lista_id), None)
    if lista is None:
        raise ErrorTareas("Esa lista ya no existe en Google Tasks.")
    return lista


@router.get("/apps/tareas")
def pagina():
    return FileResponse(WEB / "apps-tareas.html")


@router.get("/api/apps/tareas/estado")
@_manejar
def estado(peticion: Request):
    usuario_id = peticion.state.usuario.id
    try:
        google_tareas.token(usuario_id)
    except ErrorTareas as error:
        return {"conectado": False, "reconectar": error.sin_permiso, "apagado": error.apagado,
                "mensaje": str(error)}
    return {"conectado": True, "cuenta": (integraciones.conexion(usuario_id) or {}).get("cuenta") or ""}


@router.get("/api/apps/tareas/listas")
@_manejar
def listas(peticion: Request):
    return {"listas": google_tareas.listas(google_tareas.token(peticion.state.usuario.id))}


@router.get("/api/apps/tareas/listas/{lista_id}")
@_manejar
def tareas(lista_id: str, peticion: Request):
    acceso = google_tareas.token(peticion.state.usuario.id)
    return {"tareas": google_tareas.de_la_lista(acceso, _lista(acceso, lista_id))}


class Nueva(BaseModel):
    titulo: str
    notas: str = ""
    vence: str = ""


@router.post("/api/apps/tareas/listas/{lista_id}")
@_manejar
def crear(lista_id: str, peticion: Request, datos: Nueva):
    if not datos.titulo.strip():
        return _error(400, "Escribe qué hay que hacer.")
    acceso = google_tareas.token(peticion.state.usuario.id)
    lista = _lista(acceso, lista_id)
    creada = google_tareas.crear(acceso, datos.titulo.strip(), datos.notas.strip(),
                                 google_tareas._fecha(datos.vence), lista["id"])
    return google_tareas._tarea(creada, lista)


class Cambio(BaseModel):
    titulo: str | None = None
    notas: str | None = None
    vence: str | None = None
    hecha: bool | None = None


@router.patch("/api/apps/tareas/listas/{lista_id}/{tarea_id}")
@_manejar
def cambiar(lista_id: str, tarea_id: str, peticion: Request, datos: Cambio):
    acceso = google_tareas.token(peticion.state.usuario.id)
    lista = _lista(acceso, lista_id)
    cambiada = google_tareas.cambiar(acceso, lista["id"], tarea_id, **datos.model_dump(exclude_none=True))
    return google_tareas._tarea({"id": tarea_id, **cambiada}, lista)


@router.delete("/api/apps/tareas/listas/{lista_id}/{tarea_id}")
@_manejar
def borrar(lista_id: str, tarea_id: str, peticion: Request):
    acceso = google_tareas.token(peticion.state.usuario.id)
    google_tareas.borrar(acceso, _lista(acceso, lista_id)["id"], tarea_id)
    return {"ok": True}
