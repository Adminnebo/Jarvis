"""Actualizar la app de Android (el APK del telefono) desde la propia app (2026-12-16).

Antes cada version nueva era un archivo APK que habia que mandarle a cada persona. Ahora:

1. Al unir a main un cambio de movil/ con el versionCode mas alto, el flujo «APK Android»
   (.github/workflows/apk.yml) compila, comprueba la firma fija y publica un Release de
   GitHub `movil-v<versionCode>` con `jarvis.apk` y `jarvis-movil.json` (version, sha256,
   tamano, notas, url). El repo es publico: no hace falta ningun token para leerlo.
2. Este Jarvis mira cada pocos minutos `<JARVIS_MOVIL_PUBLICADO>/jarvis-movil.json` (por
   defecto el ultimo Release del repo). Si hay una version mas alta que la que tiene, baja el
   APK, comprueba sha256, tamano, paquete y versionCode (del AndroidManifest compilado), y lo
   guarda en <datos>/movil/. Solo entonces la anuncia. Nunca baja de version.
3. GET /api/movil/version y /api/movil/apk (rutas_movil.py), con la sesion de la persona.
4. La app dice su version en la cabecera X-Jarvis-Movil-Version (la pagina al abrir, y el
   servicio de notificaciones del APK v14+); 0 = un APK de antes de la v14, que no la sabe
   decir (la pagina lo nota porque falta el plugin «Actualizacion»). El middleware la anota
   (anotar) y, si es vieja, a esa persona le llega UNA entrega por version: «Hay una version
   nueva de Jarvis» (campanita + telefono). Al ponerse al dia se marcan vistas.
"""

import hashlib
import json
import os
import re
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import basedatos, rutas

PAQUETE = "com.neboai.jarvis"
TIPO_ENTREGA = "movil_actualizacion"
ENLACE = "/#integraciones"
CABECERA = "x-jarvis-movil-version"
BASE_POR_DEFECTO = "https://github.com/Adminnebo/Jarvis/releases/latest/download"
INDICE = "jarvis-movil.json"
MAX_TAMANO = 250 * 1024 * 1024   # el APK pesa ~75 MB (trae la app del reloj dentro)
CADA_MIN_POR_DEFECTO = 10

_candado = threading.Lock()          # una sola descarga a la vez
_candado_cache = threading.Lock()
_cache: dict = {}
_vistas: dict[str, int] = {}         # usuario_id -> ultima version anotada (no escribir en cada pedido)
_avisada: dict = {"codigo": None}    # la ultima version por la que ya se aviso a todos


# --------------------------------------------------------------------------
# De donde sale la version publicada
# --------------------------------------------------------------------------

def base() -> str | None:
    """Donde esta jarvis-movil.json. JARVIS_MOVIL_PUBLICADO=0 lo apaga."""
    valor = (os.getenv("JARVIS_MOVIL_PUBLICADO") or "").strip()
    if valor.lower() in ("0", "no", "off", "false"):
        return None
    valor = valor or BASE_POR_DEFECTO
    return valor.rstrip("/") if valor.startswith("https://") else None


def carpeta() -> Path:
    c = rutas.datos() / "movil"
    c.mkdir(parents=True, exist_ok=True)
    return c


def validar(datos) -> dict:
    """El jarvis-movil.json que publica el flujo, limpio. ValueError si no sirve."""
    if not isinstance(datos, dict):
        raise ValueError("no es un objeto")
    if datos.get("package") != PAQUETE:
        raise ValueError(f"es de otro paquete: {datos.get('package')!r}")
    codigo = datos.get("versionCode")
    if not isinstance(codigo, int) or isinstance(codigo, bool) or not 0 < codigo < 10**9:
        raise ValueError("versionCode invalido")
    sha = str(datos.get("sha256") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("sha256 invalido")
    tamano = datos.get("tamano")
    if not isinstance(tamano, int) or isinstance(tamano, bool) or not 0 < tamano <= MAX_TAMANO:
        raise ValueError("tamano invalido")
    url = str(datos.get("url") or "")
    if not url.startswith("https://"):
        raise ValueError("url invalida")
    nombre = re.sub(r"[^0-9A-Za-z._-]", "", str(datos.get("versionName") or ""))[:20] or str(codigo)
    return {
        "versionCode": codigo,
        "versionName": nombre,
        "sha256": sha,
        "tamano": tamano,
        "notas": str(datos.get("notas") or "").strip()[:500],
        "url": url,
    }


def _leer_indice(url: str) -> dict:
    import httpx

    r = httpx.get(url, follow_redirects=True, timeout=20)
    r.raise_for_status()
    return r.json()


def _bajar(url: str, destino: Path, maximo: int) -> None:
    import httpx

    bajado = 0
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as r:
        r.raise_for_status()
        with destino.open("wb") as f:
            for pedazo in r.iter_bytes(1 << 20):
                bajado += len(pedazo)
                if bajado > maximo:
                    raise ValueError("el APK es mas grande de lo anunciado")
                f.write(pedazo)


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for pedazo in iter(lambda: f.read(1 << 20), b""):
            h.update(pedazo)
    return h.hexdigest()


def manifiesto_de(ruta: Path) -> dict:
    """{package, versionCode, versionName} del APK (el mismo lector que el del reloj)."""
    from .reloj_version import leer_manifiesto

    with zipfile.ZipFile(ruta) as apk:
        return leer_manifiesto(apk.read("AndroidManifest.xml"))


# --------------------------------------------------------------------------
# La version lista en este servidor
# --------------------------------------------------------------------------

def publicada() -> dict | None:
    """La version mas nueva ya bajada y comprobada, o None.

    {versionCode, versionName, sha256, tamano, notas, url}. Lee <datos>/movil/ (unos pocos
    archivos); se recalcula solo si la carpeta cambio."""
    c = carpeta()
    try:
        clave = (str(c), c.stat().st_mtime_ns)
    except OSError:
        return None
    with _candado_cache:
        if _cache.get("clave") == clave:
            return dict(_cache["valor"]) if _cache["valor"] else None
        mejor = None
        for indice in c.glob("jarvis-*.json"):
            try:
                info = validar(json.loads(indice.read_text(encoding="utf-8")))
                apk = indice.with_suffix(".apk")
                if apk.stat().st_size != info["tamano"]:
                    continue
            except (OSError, ValueError):
                continue
            if mejor is None or info["versionCode"] > mejor["versionCode"]:
                mejor = info
        _cache.update(clave=clave, valor=mejor)
        return dict(mejor) if mejor else None


def ruta_apk(info: dict) -> Path:
    return carpeta() / f"jarvis-{info['versionCode']}.apk"


def preparar(info: dict) -> bool:
    """Baja y comprueba el APK de `info` (ya validado). True si quedo listo."""
    c = carpeta()
    destino = c / f"jarvis-{info['versionCode']}.apk"
    parcial = c / "bajando.apk.parcial"
    try:
        _bajar(info["url"], parcial, info["tamano"])
        if parcial.stat().st_size != info["tamano"]:
            raise ValueError("el tamano no cuadra")
        if _sha256(parcial) != info["sha256"]:
            raise ValueError("el sha256 no cuadra")
        m = manifiesto_de(parcial)
        if m.get("package") != PAQUETE or m.get("versionCode") != info["versionCode"]:
            raise ValueError(f"el APK no es el anunciado: {m}")
        info = {**info, "versionName": str(m.get("versionName") or info["versionName"])[:20]}
        os.replace(parcial, destino)
        indice = c / f"jarvis-{info['versionCode']}.json"
        indice.write_text(json.dumps({**info, "package": PAQUETE}, ensure_ascii=False), encoding="utf-8")
    except Exception as error:  # noqa: BLE001 - lo bajado no sirve: se borra y se reintenta luego
        print(f"  AVISO: no pude preparar la app de Android v{info.get('versionCode')}: {error}")
        parcial.unlink(missing_ok=True)
        return False
    # Solo se guarda la ultima (el disco del servidor es chico).
    for viejo in c.glob("jarvis-*"):
        if viejo.name not in (destino.name, indice.name):
            viejo.unlink(missing_ok=True)
    return True


def refrescar() -> dict | None:
    """Mira lo publicado y, si es mas nuevo que lo que hay, lo baja. Devuelve lo que queda listo."""
    b = base()
    if not b:
        return publicada()
    with _candado:
        actual = publicada()
        try:
            info = validar(_leer_indice(f"{b}/{INDICE}"))
        except Exception as error:  # noqa: BLE001 - sin red o sin Release: sigue lo que habia
            print(f"  AVISO: no pude leer la version publicada de la app de Android: {error}")
            return actual
        if actual and info["versionCode"] <= actual["versionCode"]:
            return actual
        preparar(info)
        return publicada()


# --------------------------------------------------------------------------
# Que version tiene cada persona, y avisar
# --------------------------------------------------------------------------

def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def leer_cabecera(cabeceras) -> int | None:
    """La version que dice la app (0 = un APK de antes de la v14), o None si no viene."""
    crudo = (cabeceras.get(CABECERA) or "").strip()
    if not crudo.isdigit() or len(crudo) > 9:
        return None
    return int(crudo)


def version_de(usuario_id: str) -> int | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT version_code FROM movil_versiones WHERE usuario_id = ?",
                           (usuario_id,)).fetchone()
    return fila["version_code"] if fila else None


def anotar(usuario_id: str, version_code: int) -> None:
    """La app de esta persona dijo su version. Se guarda si cambio; entonces se mira si avisar."""
    if not usuario_id or _vistas.get(usuario_id) == version_code:
        return
    _vistas[usuario_id] = version_code
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO movil_versiones (usuario_id, version_code, visto) VALUES (?, ?, ?) "
            "ON CONFLICT (usuario_id) DO UPDATE SET version_code = excluded.version_code, visto = excluded.visto",
            (usuario_id, version_code, _ahora()))
    nueva = publicada()
    if not nueva:
        return
    if version_code < nueva["versionCode"]:
        avisar_si_hace_falta(usuario_id, version_code, nueva)
    else:
        _marcar_vistos(usuario_id)


def _marcar_vistos(usuario_id: str) -> None:
    """Ya se actualizo: el aviso deja de estar pendiente (y se quita del telefono)."""
    from . import entrega

    for e in entrega.listar(usuario_id, tipo=TIPO_ENTREGA):
        if not e.get("visto"):
            entrega.marcar_visto(usuario_id, e["id"])


def avisar_si_hace_falta(usuario_id: str, version_code: int, nueva: dict | None = None) -> str | None:
    """UNA entrega por version publicada y persona, si su app es mas vieja."""
    nueva = nueva or publicada()
    if not nueva or version_code >= nueva["versionCode"]:
        return None
    from . import entrega

    if version_code >= 14:
        texto = (f"Ya está la versión {nueva['versionName']} de la app de Jarvis (tienes la {version_code}). "
                 "Para actualizar: Integraciones › App de Jarvis › «Actualizar la app».")
    else:
        texto = (f"Ya está la versión {nueva['versionName']} de la app de Jarvis. Esta vez hay que bajarla una "
                 "sola vez: Integraciones › App de Jarvis › «Bajar la app nueva». Desde esa, se actualiza sola "
                 "desde la app.")
    if nueva["notas"]:
        texto += f" Novedades: {nueva['notas']}"
    return entrega.entregar(usuario_id, TIPO_ENTREGA, "Hay una versión nueva de Jarvis", texto,
                            ref=f"movil-{nueva['versionCode']}", enlace=ENLACE)


def avisar_a_todos() -> int:
    """Al tener lista una version nueva: avisar a quien tenga una mas vieja. Idempotente."""
    nueva = publicada()
    if not nueva:
        return 0
    with basedatos.conexion() as con:
        filas = con.execute("SELECT usuario_id, version_code FROM movil_versiones WHERE version_code < ?",
                            (nueva["versionCode"],)).fetchall()
    enviadas = 0
    for f in filas:
        try:
            if avisar_si_hace_falta(f["usuario_id"], f["version_code"], nueva):
                enviadas += 1
        except Exception as error:  # noqa: BLE001 - un aviso fallido no frena a los demas
            print(f"  AVISO: no pude avisar la app nueva a {f['usuario_id']}: {error}")
    return enviadas


def una_vuelta() -> None:
    nueva = refrescar()
    if nueva and _avisada["codigo"] != nueva["versionCode"]:
        n = avisar_a_todos()
        _avisada["codigo"] = nueva["versionCode"]
        if n:
            print(f"  App de Android: {n} aviso(s) de la versión {nueva['versionName']}.")


def arrancar() -> None:
    """Hilo de fondo. Solo en el servidor (o con JARVIS_MOVIL_PUBLICADO puesto a mano), para
    no bajar 75 MB en cada maquina de desarrollo."""
    if not base() or not (rutas.hospedado() or os.getenv("JARVIS_MOVIL_PUBLICADO")):
        return
    try:
        cada = max(2, int(os.getenv("JARVIS_MOVIL_CADA_MIN") or CADA_MIN_POR_DEFECTO)) * 60
    except ValueError:
        cada = CADA_MIN_POR_DEFECTO * 60

    def vigilar() -> None:
        time.sleep(30)   # que el arranque termine primero
        while True:
            try:
                una_vuelta()
            except Exception as error:  # noqa: BLE001
                print(f"  AVISO: fallo la vuelta de la app de Android: {error}")
            time.sleep(cada)

    threading.Thread(target=vigilar, name="movil-version", daemon=True).start()


def borrar_todo() -> None:
    """Solo para pruebas: olvidar lo anotado en memoria."""
    _vistas.clear()
    _cache.clear()
    _avisada["codigo"] = None
    shutil.rmtree(rutas.datos() / "movil", ignore_errors=True)
