"""Rutas de las notificaciones Web Push (push_web.py): la clave publica, suscribir y
borrar el navegador de quien pide, y una prueba a sus propios navegadores. Todo es de
peticion.state.usuario: nadie suscribe ni prueba en nombre de otro."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import push_web

router = APIRouter()


def _error(status: int, mensaje: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje})


async def _cuerpo(peticion: Request) -> dict:
    try:
        datos = await peticion.json()
    except ValueError:
        return {}
    return datos if isinstance(datos, dict) else {}


@router.get("/api/push/config")
def config():
    """Sin claves VAPID en el servidor, disponible=False y la web no ofrece nada."""
    disponible = push_web.configurado()
    return {"disponible": disponible, "clave_publica": push_web.clave_publica() if disponible else None}


@router.post("/api/push/suscribir")
async def suscribir(peticion: Request):
    if not push_web.configurado():
        return _error(503, "Las notificaciones no están configuradas en el servidor.")
    datos = await _cuerpo(peticion)
    try:
        push_web.suscribir(peticion.state.usuario.id, datos.get("suscripcion"),
                           peticion.headers.get("user-agent", ""))
    except push_web.ErrorSuscripcion as error:
        return _error(400, str(error))
    return {"ok": True}


@router.post("/api/push/estado")
async def estado(peticion: Request):
    """Si este navegador (su endpoint) ya esta guardado para esta persona."""
    endpoint = str((await _cuerpo(peticion)).get("endpoint") or "")
    return {"suscrito": bool(endpoint) and push_web.suscrito(peticion.state.usuario.id, endpoint)}


@router.post("/api/push/borrar")
async def borrar(peticion: Request):
    endpoint = str((await _cuerpo(peticion)).get("endpoint") or "")
    return {"ok": push_web.borrar(peticion.state.usuario.id, endpoint)}


@router.post("/api/push/probar")
def probar(peticion: Request):
    """Una notificacion de prueba a los navegadores de quien la pide (de nadie mas)."""
    if not push_web.configurado():
        return _error(503, "Las notificaciones no están configuradas en el servidor.")
    enviados = push_web.mandar(peticion.state.usuario.id, {
        "id": "", "titulo": "Jarvis", "texto": "Así te llegan los avisos de Jarvis.", "url": "/", "tag": "prueba"})
    return {"ok": enviados > 0, "enviados": enviados}
