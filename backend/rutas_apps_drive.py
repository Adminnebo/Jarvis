"""Rutas de la pestaña Drive (/apps/drive). Con la sesion de la persona y siempre sobre SU
Google Drive (el token de su Google), SOLO LECTURA: listar, buscar, datos de un archivo, la
ruta de carpetas, la miniatura y una vista previa de imagenes y PDF. Ver google_drive.py."""

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from . import google_drive
from .google_drive import ErrorDrive

WEB = Path(__file__).resolve().parent.parent / "web"

router = APIRouter()


def _error(error: ErrorDrive) -> JSONResponse:
    if error.sin_google:
        return JSONResponse(status_code=409, content={"error": str(error), "conectar": True})
    if error.sin_permiso:
        return JSONResponse(status_code=409, content={"error": str(error), "conectar": True, "reconectar": True})
    if error.apagado:
        return JSONResponse(status_code=503, content={"error": str(error)})
    if error.no_existe:
        return JSONResponse(status_code=404, content={"error": str(error)})
    return JSONResponse(status_code=502, content={"error": str(error)})


def _manejar(funcion):
    import functools

    @functools.wraps(funcion)
    def envuelta(*args, **kwargs):
        try:
            return funcion(*args, **kwargs)
        except ErrorDrive as error:
            return _error(error)
    return envuelta


@router.get("/apps/drive")
def pagina():
    return FileResponse(WEB / "apps-drive.html")


@router.get("/api/apps/drive/archivos")
@_manejar
def archivos(peticion: Request, vista: str = "mia", carpeta: str = "", q: str = "", pagina: str = ""):
    usuario_id = peticion.state.usuario.id
    vista = vista if vista in google_drive.VISTAS else "mia"
    salida = google_drive.listar(usuario_id, vista, carpeta, q[:200], pagina)
    salida["ruta"] = google_drive.ruta(usuario_id, carpeta) if carpeta and not q.strip() and not pagina else None
    return salida


@router.get("/api/apps/drive/archivos/{archivo_id}")
@_manejar
def archivo(archivo_id: str, peticion: Request):
    return google_drive.datos(peticion.state.usuario.id, archivo_id)


def _privado(contenido: bytes, mime: str, extra: dict | None = None) -> Response:
    """Lo de la persona: sin cache compartida y sin que el navegador adivine el tipo."""
    return Response(contenido, media_type=mime, headers={
        "cache-control": "private, max-age=300", "x-content-type-options": "nosniff", **(extra or {})})


@router.get("/api/apps/drive/archivos/{archivo_id}/vista")
@_manejar
def vista(archivo_id: str, peticion: Request):
    contenido, mime, nombre = google_drive.vista_previa(peticion.state.usuario.id, archivo_id)
    if mime not in google_drive.VISTA_DIRECTA:   # nunca deberia pasar: solo imagen o PDF salen inline
        return JSONResponse(status_code=415, content={"error": "Sin vista previa."})
    if mime == "application/pdf" and not nombre.lower().endswith(".pdf"):
        nombre += ".pdf"
    return _privado(contenido, mime, {"content-disposition": f"inline; filename*=UTF-8''{quote(nombre)}"})


@router.get("/api/apps/drive/archivos/{archivo_id}/miniatura")
@_manejar
def miniatura(archivo_id: str, peticion: Request):
    contenido, mime = google_drive.miniatura(peticion.state.usuario.id, archivo_id)
    return _privado(contenido, mime)
