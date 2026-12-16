"""Actualizaciones de la app del reloj sin un APK nuevo del telefono (2026-12-16).

Jarvis publica la ultima version de la app del reloj: el mismo APK que va dentro del APK
del telefono (movil/android/app/src/main/assets/reloj/jarvis-reloj.apk, que la imagen
Docker ya trae). Su version se lee del propio APK (el AndroidManifest compilado), asi que
publicar una version nueva = un PR que reemplaza ese archivo; el versionCode del telefono
no se toca. Las notas («que trae») van al lado en jarvis-reloj.json, y solo se usan si su
versionCode es el del APK (para no anunciar notas viejas).

- GET /api/reloj/version y GET /api/reloj/apk (rutas_reloj.py), con sesion o con el token
  del reloj.
- Cada reloj (v2.3+) manda su version en las cabeceras X-Jarvis-Reloj-Version(-Nombre); el
  middleware la anota en dispositivos (reportar).
- Si un reloj tiene una version menor que la publicada (o no dice cual: los de antes de la
  2.3), a su dueno le llega UNA entrega por version (campanita + telefono): al reportar y al
  arrancar Jarvis (avisar_a_todos), que es cuando se publica una version nueva.
"""

import hashlib
import json
import os
import struct
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import basedatos

RAIZ = Path(__file__).resolve().parent.parent
APK_POR_DEFECTO = RAIZ / "movil" / "android" / "app" / "src" / "main" / "assets" / "reloj" / "jarvis-reloj.apk"
PAQUETE = "ai.nebo.jarvisreloj"
TIPO_ENTREGA = "reloj_actualizacion"
ENLACE = "/#integraciones"

_candado = threading.Lock()
_cache: dict = {}


def ruta_apk() -> Path:
    return Path(os.getenv("JARVIS_RELOJ_APK") or APK_POR_DEFECTO)


# --------------------------------------------------------------------------
# Leer la version del APK (AndroidManifest.xml compilado, formato AXML)
# --------------------------------------------------------------------------

_TIPO_STRING_POOL = 0x0001
_TIPO_XML = 0x0003
_TIPO_MAPA_RECURSOS = 0x0180
_TIPO_INICIO_ELEMENTO = 0x0102
_UTF8 = 0x100
_ID_VERSION_CODE = 0x0101021B
_ID_VERSION_NAME = 0x0101021C
_DATO_STRING = 0x03


def _cadenas(datos: bytes, inicio: int) -> list[str]:
    """El string pool de un AXML."""
    _, cabecera, _ = struct.unpack_from("<HHI", datos, inicio)
    cuantas, _, banderas, desde_cadenas, _ = struct.unpack_from("<IIIII", datos, inicio + 8)
    utf8 = bool(banderas & _UTF8)
    offsets = struct.unpack_from(f"<{cuantas}I", datos, inicio + cabecera)
    base = inicio + desde_cadenas
    salida = []
    for off in offsets:
        p = base + off
        if utf8:
            # largo en caracteres y luego en bytes, cada uno de 1 o 2 bytes
            p += 2 if datos[p] & 0x80 else 1
            largo = datos[p]
            if largo & 0x80:
                largo = ((largo & 0x7F) << 8) | datos[p + 1]
                p += 2
            else:
                p += 1
            salida.append(datos[p:p + largo].decode("utf-8", "replace"))
        else:
            largo = struct.unpack_from("<H", datos, p)[0]
            p += 2
            if largo & 0x8000:
                largo = ((largo & 0x7FFF) << 16) | struct.unpack_from("<H", datos, p)[0]
                p += 2
            salida.append(datos[p:p + largo * 2].decode("utf-16-le", "replace"))
    return salida


def leer_manifiesto(datos: bytes) -> dict:
    """{package, versionCode, versionName} del <manifest> de un AndroidManifest.xml compilado."""
    tipo, cabecera, _ = struct.unpack_from("<HHI", datos, 0)
    if tipo != _TIPO_XML:
        raise ValueError("No es un AndroidManifest compilado.")
    cadenas: list[str] = []
    mapa: tuple = ()
    p = cabecera
    while p + 8 <= len(datos):
        tipo, cabecera, tamano = struct.unpack_from("<HHI", datos, p)
        if tamano < 8:
            break
        if tipo == _TIPO_STRING_POOL:
            cadenas = _cadenas(datos, p)
        elif tipo == _TIPO_MAPA_RECURSOS:
            mapa = struct.unpack_from(f"<{(tamano - cabecera) // 4}I", datos, p + cabecera)
        elif tipo == _TIPO_INICIO_ELEMENTO:
            _, nombre, inicio_attr, tamano_attr, cuantos = struct.unpack_from("<IIHHH", datos, p + cabecera)
            if cadenas[nombre] != "manifest":
                p += tamano
                continue
            salida: dict = {}
            a = p + cabecera + inicio_attr
            for i in range(cuantos):
                _, n, crudo, _, _, tipo_dato, dato = struct.unpack_from("<IIIHBBI", datos, a + i * tamano_attr)
                clave = cadenas[n] if n < len(cadenas) else ""
                recurso = mapa[n] if n < len(mapa) else 0
                if clave == "versionCode" or recurso == _ID_VERSION_CODE:
                    salida["versionCode"] = dato
                elif clave == "versionName" or recurso == _ID_VERSION_NAME:
                    indice = crudo if crudo != 0xFFFFFFFF else (dato if tipo_dato == _DATO_STRING else None)
                    salida["versionName"] = cadenas[indice] if indice is not None else str(dato)
                elif clave == "package":
                    salida["package"] = cadenas[crudo] if crudo != 0xFFFFFFFF else ""
            return salida
        p += tamano
    raise ValueError("El AndroidManifest no tiene <manifest>.")


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for pedazo in iter(lambda: f.read(1 << 20), b""):
            h.update(pedazo)
    return h.hexdigest()


def _notas(ruta: Path, version_code: int) -> str:
    try:
        datos = json.loads(ruta.with_name("jarvis-reloj.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(datos, dict) or datos.get("versionCode") != version_code:
        return ""
    return str(datos.get("notas") or "").strip()[:500]


def publicada() -> dict | None:
    """La version del reloj que publica este Jarvis, o None si no hay APK (o no se lee).

    {versionCode, versionName, sha256, tamano, notas}. Se lee una vez por archivo (mtime y
    tamano): el sha256 de ~30 MB no se recalcula en cada pedido."""
    ruta = ruta_apk()
    try:
        estado = ruta.stat()
    except OSError:
        return None
    try:
        notas_mtime = ruta.with_name("jarvis-reloj.json").stat().st_mtime_ns
    except OSError:
        notas_mtime = 0
    clave = (str(ruta), estado.st_mtime_ns, estado.st_size, notas_mtime)
    with _candado:
        if _cache.get("clave") == clave:
            return dict(_cache["valor"]) if _cache["valor"] else None
        try:
            with zipfile.ZipFile(ruta) as apk:
                manifiesto = leer_manifiesto(apk.read("AndroidManifest.xml"))
            if manifiesto.get("package") != PAQUETE or not manifiesto.get("versionCode"):
                raise ValueError(f"no es la app del reloj: {manifiesto}")
            codigo = int(manifiesto["versionCode"])
            valor = {
                "versionCode": codigo,
                "versionName": manifiesto.get("versionName") or str(codigo),
                "sha256": _sha256(ruta),
                "tamano": estado.st_size,
                "notas": _notas(ruta, codigo),
            }
        except (OSError, ValueError, KeyError, IndexError, struct.error, zipfile.BadZipFile) as error:
            print(f"  AVISO: no pude leer la version del APK del reloj ({ruta}): {error}")
            valor = None
        _cache.update(clave=clave, valor=valor)
        return dict(valor) if valor else None


# --------------------------------------------------------------------------
# Que version tiene cada reloj, y avisar
# --------------------------------------------------------------------------

def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def leer_cabeceras(cabeceras) -> tuple[int, str] | None:
    """(versionCode, versionName) de X-Jarvis-Reloj-Version(-Nombre), o None si no vienen o no valen."""
    crudo = (cabeceras.get("x-jarvis-reloj-version") or "").strip()
    if not crudo.isdigit() or not 0 < int(crudo) < 10**9:
        return None
    nombre = (cabeceras.get("x-jarvis-reloj-version-nombre") or "").strip()[:20]
    nombre = "".join(c for c in nombre if c.isalnum() or c in ".-_") or crudo
    return int(crudo), nombre


def reportar(usuario_id: str, aparato: dict, version_code: int, version_nombre: str) -> None:
    """Un reloj dijo que version tiene. Se guarda solo si cambio; entonces se mira si avisar."""
    if aparato.get("tipo") != "reloj":
        return
    if aparato.get("version_code") == version_code and aparato.get("version_nombre") == version_nombre:
        return
    with basedatos.conexion() as con:
        con.execute(
            "UPDATE dispositivos SET version_code = ?, version_nombre = ?, version_visto = ? "
            "WHERE id = ? AND usuario_id = ?",
            (version_code, version_nombre, _ahora(), aparato["id"], usuario_id))
    avisar_si_hace_falta(usuario_id, aparato.get("nombre") or "Reloj", version_code, version_nombre)


def avisar_si_hace_falta(usuario_id: str, nombre_reloj: str, version_code: int | None,
                         version_nombre: str | None) -> str | None:
    """Si ese reloj tiene una version menor que la publicada, UNA entrega por version y persona.

    version_code None = un reloj de antes de la 2.3, que no dice su version: tambien es viejo."""
    nueva = publicada()
    if not nueva or (version_code is not None and version_code >= nueva["versionCode"]):
        return None
    from . import entrega

    tiene = f"tiene la {version_nombre}" if version_code is not None and version_nombre else "tiene una versión anterior"
    texto = (f"Tu reloj «{nombre_reloj}» {tiene} de Jarvis; ya está la {nueva['versionName']}. "
             "Para actualizar: abre Jarvis en el reloj y toca «Actualizar», o en la app del teléfono "
             "ve a Integraciones › Reloj y lentes › Actualizar reloj.")
    if nueva["notas"]:
        texto += f" Novedades: {nueva['notas']}"
    return entrega.entregar(usuario_id, TIPO_ENTREGA, "Hay una actualización para tu reloj", texto,
                            ref=f"reloj-{nueva['versionCode']}", enlace=ENLACE)


def avisar_a_todos() -> int:
    """Al arrancar (= cuando se despliega una version nueva): avisar a quien tenga un reloj viejo.

    Devuelve cuantas entregas nuevas salieron. Idempotente: entrega.entregar no repite la ref."""
    nueva = publicada()
    if not nueva:
        return 0
    with basedatos.conexion() as con:
        filas = con.execute(
            "SELECT usuario_id, nombre, version_code, version_nombre FROM dispositivos "
            "WHERE COALESCE(tipo, 'reloj') = 'reloj' AND (version_code IS NULL OR version_code < ?) "
            "ORDER BY creado", (nueva["versionCode"],)).fetchall()
    enviadas = 0
    for f in filas:
        try:
            if avisar_si_hace_falta(f["usuario_id"], f["nombre"], f["version_code"], f["version_nombre"]):
                enviadas += 1
        except Exception as error:  # noqa: BLE001 - un aviso fallido no frena a los demas
            print(f"  AVISO: no pude avisar la actualizacion del reloj a {f['usuario_id']}: {error}")
    return enviadas


def avisar_a_todos_en_segundo_plano() -> None:
    def correr():
        try:
            n = avisar_a_todos()
            if n:
                print(f"  Reloj: {n} aviso(s) de actualizacion a la {(publicada() or {}).get('versionName')}.")
        except Exception as error:  # noqa: BLE001 - arrancar Jarvis no depende de esto
            print(f"  AVISO: fallo el aviso de actualizaciones del reloj: {error}")

    threading.Thread(target=correr, name="reloj-actualizacion", daemon=True).start()
