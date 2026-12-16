"""La ultima version de la app de Android, para que se actualice desde la propia app
(movil_version.py). Las dos rutas piden la sesion de la persona (la cookie del WebView);
los aparatos vinculados (reloj, lentes) no las abren."""

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from . import movil_version

router = APIRouter()

# El enlace fijo para bajar la app con Chrome (instalarla de cero o pasar de un APK de antes
# de la v14). Libre, sin sesion (acceso.LIBRES): la app sola no abre nada sin cuenta y clave.
DESCARGA_PUBLICA = "/descargar/jarvis.apk"


def _sin_version() -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "Todavía no hay una versión de la app publicada."})


@router.get("/api/movil/version")
def version_de_la_app(peticion: Request):
    """{versionCode, versionName, sha256, tamano, notas, descarga}; si la app dijo su version
    (X-Jarvis-Movil-Version), tambien `actualizar`. `descarga` es el enlace publico de Jarvis,
    para los APK de antes de la v14 (se baja con Chrome, sin sesion)."""
    nueva = movil_version.publicada()
    if not nueva:
        return _sin_version()
    nueva.pop("url", None)   # el Release de GitHub es solo de donde este servidor la copia
    nueva["descarga"] = DESCARGA_PUBLICA
    dicha = movil_version.leer_cabecera(peticion.headers)
    if dicha is not None:
        nueva["actualizar"] = dicha < nueva["versionCode"]
    return nueva


@router.get("/api/movil/apk")
@router.get(DESCARGA_PUBLICA)
def apk_de_la_app():
    nueva = movil_version.publicada()
    if not nueva:
        return _sin_version()
    return FileResponse(
        movil_version.ruta_apk(nueva),
        media_type="application/vnd.android.package-archive",
        filename=f"jarvis-{nueva['versionName']}.apk",
        headers={
            "X-Jarvis-Sha256": nueva["sha256"],
            "X-Jarvis-Version-Code": str(nueva["versionCode"]),
            "Cache-Control": "no-store",
        },
    )
