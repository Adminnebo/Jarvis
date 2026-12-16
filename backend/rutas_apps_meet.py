"""Rutas de la pestaña Meet (/apps/meet): las proximas videollamadas de quien pide y
crear un Google Meet o un Teams. Siempre con la sesion de la persona y sobre SU calendario; aqui no
se guarda nada. Ver meet.py."""

import functools
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import bot_meet, integraciones, meet

WEB = Path(__file__).resolve().parent.parent / "web"

router = APIRouter()


def _error(status: int, mensaje: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje, **extra})


def _manejar(funcion):
    """ErrorMeet -> 409 con conectar/reconectar (lleva a Integraciones) o 400."""
    @functools.wraps(funcion)
    def envuelta(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        except meet.ErrorMeet as error:
            if error.conectar:
                return _error(409, str(error), conectar=True, reconectar=error.reconectar)
            return _error(400, str(error))
    return envuelta


@router.get("/apps/meet")
def pagina():
    return FileResponse(WEB / "apps-meet.html")


@router.get("/api/apps/meet/estado")
def estado(peticion: Request):
    usuario_id = peticion.state.usuario.id
    outlook = bool(integraciones.cuenta_outlook(usuario_id))
    correo_outlook = (integraciones.conexion(usuario_id, "outlook") or {}).get("cuenta") or "" if outlook else ""
    # plataformas: con que puede crear (Meet con Google, Teams con Outlook por Zernio).
    salida = {"google": False, "outlook": outlook, "cuenta": correo_outlook, "grabar": bot_meet.configurado(),
              "plataformas": ["teams"] if outlook else []}
    try:
        meet.token(usuario_id)
    except meet.ErrorMeet as error:
        salida.update(conectado=outlook, reconectar=error.reconectar, mensaje=str(error))
        return salida
    cuenta = (integraciones.conexion(usuario_id) or {}).get("cuenta") or ""
    salida.update(conectado=True, google=True, cuenta=" · ".join(x for x in (cuenta, correo_outlook) if x),
                  plataformas=["meet", *salida["plataformas"]])
    return salida


@router.get("/api/apps/meet/reuniones")
@_manejar
def reuniones(peticion: Request):
    return meet.proximas(peticion.state.usuario.id)


class Nueva(BaseModel):
    titulo: str = ""
    inicio: str = ""          # vacio = ahora; si no, ISO (con zona, o en la hora de la persona)
    minutos: int = 30
    invitados: list[str] = []
    descripcion: str = ""
    con: str = ""             # "meet" o "teams"; vacio = la que tenga (Meet si tiene las dos)


@router.post("/api/apps/meet/reuniones")
@_manejar
def crear(peticion: Request, datos: Nueva):
    usuario_id = peticion.state.usuario.id
    inicio = None
    if datos.inicio.strip():
        try:
            inicio = datetime.fromisoformat(datos.inicio.strip().replace("Z", "+00:00"))
        except ValueError:
            return _error(400, "No entiendo la hora.")
        if inicio.tzinfo is None:
            inicio = inicio.replace(tzinfo=meet._zona(usuario_id))
    invitados = meet.correos(datos.invitados)
    malos = [x for x in datos.invitados if x.strip() and not meet.correos([x])]
    if malos:
        return _error(400, f"Esto no es un correo: {malos[0]}")
    con = meet.elegir_plataforma(usuario_id, datos.con)
    return meet.crear(usuario_id, datos.titulo, inicio, datos.minutos, invitados, datos.descripcion, con=con)


class Grabar(BaseModel):
    enlace: str
    titulo: str = ""
    inicio: str
    fin: str


@router.post("/api/apps/meet/grabar")
@_manejar
def grabar(peticion: Request, datos: Grabar):
    """El bot de Jarvis graba ese Meet (queda en la pestaña Reuniones)."""
    return {"mensaje": meet.grabar(peticion.state.usuario.id, datos.enlace, datos.titulo, datos.inicio, datos.fin)}
