"""La estructura comun de Jarvis (/): el resumen de contadores de la barra y la barra
de abajo del celular de cada persona (barra.py).

Cada minuto la barra pide cuantos chats y correos hay sin leer y cual es el
proximo evento de hoy. Todo es opcional: si una integracion falta o falla, ese
contador viene en None y la barra no lo muestra."""

import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import apps_calendario, barra, correos_leidos, correos_sin_leer, evolution_wa, gmail, integraciones

VIDA = 45

router = APIRouter()
_cache: dict[str, tuple[float, dict, str]] = {}


def _whatsapp(usuario_id: str) -> int | None:
    from . import whatsapp_chats

    instancia = whatsapp_chats._instancia(usuario_id)
    if not instancia:
        return None
    return sum(int(c.get("no_leidos") or 0) for c in evolution_wa.chats(instancia, 200))


def _correo(usuario_id: str) -> int | None:
    """Conversaciones sin leer en Recibidos, sumando Gmail y Outlook, con lo que la persona
    marco en Jarvis (correos_leidos.py). None si no tiene correo o no se pudo contar."""
    cuentas = [n for n in correos_sin_leer.contar_todos(usuario_id).values() if n is not None]
    return sum(cuentas) if cuentas else None


def _google(usuario_id: str) -> dict | None:
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        return None
    token = gmail.token_de_acceso(conexion["token"])
    proximo = None
    if gmail.CALENDARIO in gmail.permisos(conexion["token"]):
        ahora = datetime.now(timezone.utc)
        for e in apps_calendario.eventos(token, "primary", ahora.isoformat(), (ahora + timedelta(hours=18)).isoformat()):
            if e["todo_el_dia"]:
                continue
            if datetime.fromisoformat(e["inicio"].replace("Z", "+00:00")) >= ahora:
                proximo = {"titulo": e["titulo"], "inicio": e["inicio"]}
                break
    return proximo


@router.get("/api/apps/resumen")
def resumen(peticion: Request):
    usuario_id = peticion.state.usuario.id
    guardado = _cache.get(usuario_id)
    marcas = correos_leidos.version(usuario_id)   # marcar un correo en Jarvis cambia el globo ya
    if guardado and time.time() - guardado[0] < VIDA and guardado[2] == marcas:
        return guardado[1]
    datos = {"whatsapp": None, "correo": None, "calendario": None}
    try:
        datos["whatsapp"] = _whatsapp(usuario_id)
    except Exception:  # noqa: BLE001 - un contador caido no tumba la barra
        pass
    try:
        datos["correo"] = _correo(usuario_id)
    except Exception:  # noqa: BLE001
        pass
    try:
        datos["calendario"] = _google(usuario_id)
    except Exception:  # noqa: BLE001
        pass
    _cache[usuario_id] = (time.time(), datos, marcas)
    return datos


# --------------------------------------------------------------------------
# La barra de abajo del celular y el orden del menu «Más» (barra.py)
# --------------------------------------------------------------------------

class Barra(BaseModel):
    barra: list[str | None] = Field(default_factory=list, max_length=10)
    orden: list[str] = Field(default_factory=list, max_length=100)


def _respuesta(datos: dict) -> dict:
    return {**datos, "espacios": barra.ESPACIOS, "elementos": barra.ELEMENTOS}


@router.get("/api/estructura/barra")
def leer_barra(peticion: Request):
    usuario = peticion.state.usuario
    return _respuesta(barra.leer(usuario.id, usuario.rol))


@router.put("/api/estructura/barra")
def guardar_barra(peticion: Request, datos: Barra):
    usuario = peticion.state.usuario
    if any(e is not None and len(e) > 40 for e in datos.barra) or any(len(e) > 40 for e in datos.orden):
        return JSONResponse(status_code=400, content={"error": "Id demasiado largo."})
    try:
        return _respuesta(barra.guardar(usuario.id, usuario.rol, datos.barra, datos.orden))
    except barra.ErrorBarra as error:
        return JSONResponse(status_code=400, content={"error": str(error)})


@router.delete("/api/estructura/barra")
def restablecer_barra(peticion: Request):
    usuario = peticion.state.usuario
    return _respuesta(barra.restablecer(usuario.id, usuario.rol))
