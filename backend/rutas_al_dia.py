"""Rutas de la pestaña «Al día» (/apps/al-dia): el resumen de hoy, los de antes, «Generar
ahora», los ajustes (horas, dias, que incluir, por donde llega) y el 👍/👎. Todo es de
quien pide (peticion.state.usuario): nadie ve ni cambia lo de otro."""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import al_dia, entrega, integraciones

WEB = Path(__file__).resolve().parent.parent / "web"

router = APIRouter()


def _error(status: int, mensaje: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": mensaje})


def _conectado(usuario_id: str) -> dict:
    from . import calendario, outlook

    gmail = integraciones.conexion(usuario_id) or {}
    return {
        "calendario": bool(calendario.conectados(usuario_id)),
        "google": gmail.get("estado") == "conectado",
        "correo": gmail.get("estado") == "conectado" or outlook.conectado(usuario_id),
        "whatsapp": bool(integraciones.instancia_evolution(usuario_id) or integraciones.cuenta_zernio(usuario_id)),
    }


def _numero(usuario_id: str) -> str | None:
    numero = entrega.numero_propio(usuario_id)
    return f"…{numero[-4:]}" if numero else None


@router.get("/apps/al-dia")
def pagina():
    return FileResponse(WEB / "apps-al-dia.html")


@router.get("/api/al-dia")
def ver(peticion: Request):
    usuario_id = peticion.state.usuario.id
    lista = al_dia.historial(usuario_id)
    return {"resumenes": lista, "ajustes": al_dia.ajustes(usuario_id), "canales": entrega.canales(usuario_id),
            "numero_whatsapp": _numero(usuario_id), "conectado": _conectado(usuario_id),
            "manuales_hoy": al_dia.manuales_de_hoy(usuario_id), "max_manuales": al_dia.MAX_MANUALES_DIA,
            "fuentes": [{"id": f, "nombre": al_dia.NOMBRE_FUENTE[f]} for f in al_dia.FUENTES]}


@router.post("/api/al-dia/generar")
def generar(peticion: Request):
    usuario = peticion.state.usuario
    if al_dia.manuales_de_hoy(usuario.id) >= al_dia.MAX_MANUALES_DIA:
        return _error(429, f"Ya generaste {al_dia.MAX_MANUALES_DIA} resumenes hoy. El proximo sale a su hora.")
    # Desde la pestaña no se avisa por el telefono ni WhatsApp: la persona ya lo esta mirando.
    resumen = al_dia.generar(usuario, origen="manual", avisar=False)
    if resumen is None:
        return _error(409, "Ya se esta armando uno, espera un momento.")
    return {"resumen": resumen}


class Ajustes(BaseModel):
    activo: bool | None = None
    horas: list[str] | None = None
    dias: list[int] | None = None
    zona: str | None = None
    incluir: dict[str, bool] | None = None
    canales: dict[str, bool] | None = None


@router.put("/api/al-dia/ajustes")
def guardar(datos: Ajustes, peticion: Request):
    usuario_id = peticion.state.usuario.id
    canales = datos.canales or {}
    if canales.get("whatsapp") and not entrega.numero_propio(usuario_id):
        return _error(400, "Para recibirlo por WhatsApp pon tu numero en Integraciones › Avisos.")
    try:
        ajustes = al_dia.guardar_ajustes(usuario_id, activo=datos.activo, horas=datos.horas, dias=datos.dias,
                                         zona=datos.zona, incluir=datos.incluir)
    except ValueError as error:
        return _error(400, str(error))
    if canales:
        entrega.guardar_canales(usuario_id, app=canales.get("app"), telefono=canales.get("telefono"),
                                whatsapp=canales.get("whatsapp"))
    return {"ajustes": ajustes, "canales": entrega.canales(usuario_id)}


class Voto(BaseModel):
    voto: int
    comentario: str = ""


@router.post("/api/al-dia/{id_resumen}/voto")
def votar(id_resumen: str, datos: Voto, peticion: Request):
    try:
        resumen = al_dia.votar(peticion.state.usuario.id, id_resumen, datos.voto, datos.comentario)
    except ValueError as error:
        return _error(400, str(error))
    if resumen is None:
        return _error(404, "No existe ese resumen.")
    return {"resumen": resumen}


@router.post("/api/al-dia/{id_resumen}/visto")
def visto(id_resumen: str, peticion: Request):
    """Abrir el resumen en la pestaña lo quita de la campanita y del telefono."""
    usuario_id = peticion.state.usuario.id
    resumen = al_dia.obtener(usuario_id, id_resumen)
    if resumen is None:
        return _error(404, "No existe ese resumen.")
    if resumen.get("entrega_id"):
        entrega.marcar_visto(usuario_id, resumen["entrega_id"])
    return {"ok": True}


@router.post("/api/al-dia/probar")
def probar(peticion: Request):
    """Una entrega de prueba por los canales elegidos (sin modelo, sin costo)."""
    from datetime import datetime, timezone

    usuario_id = peticion.state.usuario.id
    ref = "prueba-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    id_entrega = entrega.entregar(usuario_id, "al_dia_prueba", "Prueba de Al día",
                                  "Así te va a llegar tu resumen de cada día.", ref=ref)
    return {"ok": bool(id_entrega), "canales": entrega.canales(usuario_id)}
