"""La ultima version de la app del reloj, para actualizarlo sin un APK nuevo del telefono
(reloj_version.py). Las dos rutas abren con la sesion de la persona (la app del telefono
baja el APK para instalarlo por ADB) o con el token del reloj (el reloj se actualiza solo):
estan en acceso.RUTAS_DE_APARATOS."""

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from . import reloj_version

router = APIRouter()


def _sin_version() -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "Este Jarvis no publica la app del reloj."})


@router.get("/api/reloj/version")
def version_del_reloj(peticion: Request):
    """{versionCode, versionName, sha256, tamano, notas}; a un reloj, ademas si le toca actualizar."""
    nueva = reloj_version.publicada()
    if not nueva:
        return _sin_version()
    aparato = getattr(peticion.state, "aparato", None)
    if aparato and aparato.get("tipo") == "reloj":
        # El middleware ya anoto la version de las cabeceras; la de la base puede ser la de antes.
        dicha = reloj_version.leer_cabeceras(peticion.headers)
        actual = dicha[0] if dicha else aparato.get("version_code")
        nueva["actualizar"] = actual is None or actual < nueva["versionCode"]
    return nueva


@router.get("/api/reloj/apk")
def apk_del_reloj():
    nueva = reloj_version.publicada()
    if not nueva:
        return _sin_version()
    return FileResponse(
        reloj_version.ruta_apk(),
        media_type="application/vnd.android.package-archive",
        filename=f"jarvis-reloj-{nueva['versionName']}.apk",
        headers={
            "X-Jarvis-Sha256": nueva["sha256"],
            "X-Jarvis-Version-Code": str(nueva["versionCode"]),
            "Cache-Control": "no-store",
        },
    )
