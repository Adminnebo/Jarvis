"""Comprueba las apps ya compiladas: que cada APK sea la de su asistente y no lleve nada de otra.

    python3 movil/comprobar_apps.py <carpeta con jarvis.apk, odim.apk…>

Mira el paquete, el nombre, la version (la misma en todas), la direccion que abre, los permisos y la
app del reloj de las que no llevan lentes ni reloj, y busca dentro de cada APK la direccion, el
paquete y el esquema de las demas. Sale con error si algo no cuadra. Pide aapt2 (ANDROID_HOME).
"""

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from publicar_apk import ASISTENTES, aapt2, leer_apk

DE_LENTES = ("BLUETOOTH", "BLUETOOTH_CONNECT", "CAMERA", "FOREGROUND_SERVICE_CONNECTED_DEVICE")


def revisar(a: dict, apk: Path) -> list[str]:
    fallos = []
    datos = leer_apk(apk)
    ficha = subprocess.run([aapt2(), "dump", "badging", str(apk)], check=True, capture_output=True, text=True).stdout
    manifiesto = subprocess.run([aapt2(), "dump", "xmltree", str(apk), "--file", "AndroidManifest.xml"],
                                check=True, capture_output=True, text=True).stdout
    nombre = re.search(r"^application-label:'([^']*)'", ficha, re.M)
    with zipfile.ZipFile(apk) as z:
        config = json.loads(z.read("assets/capacitor.config.json"))
        nombres = z.namelist()
        todo = {n: z.read(n) for n in nombres}

    if datos["package"] != a["paquete"]:
        fallos.append(f"paquete {datos['package']}")
    if not nombre or nombre[1] != a["nombre"]:
        fallos.append(f"nombre {nombre and nombre[1]}")
    if (config.get("server") or {}).get("url") != a["url"] or config.get("appId") != a["paquete"]:
        fallos.append(f"configuracion {config}")
    if f'"{a["esquema"]}"' not in manifiesto or f'"{a["paquete"]}.fileprovider"' not in manifiesto:
        fallos.append("falta su esquema o su proveedor de archivos")
    if not a["lentes"]:
        fallos += [f"permiso de lentes {p}" for p in DE_LENTES if f"'android.permission.{p}'" in ficha]
        if ".lentes." in manifiesto:
            fallos.append("un servicio de los lentes")
    if any(n.startswith("assets/reloj/") for n in nombres) != a["reloj"]:
        fallos.append("la app del reloj sobra o falta")
    for otro in ASISTENTES:
        if otro["id"] == a["id"]:
            continue
        # El paquete del codigo (com.neboai.jarvis) es el mismo en todas: se mira solo la direccion y el esquema.
        for ajeno in (otro["url"].split("://")[1], otro["esquema"]):
            # Los textos de los binarios van en UTF-8 (dex, assets) o en UTF-16 (manifiesto).
            donde = [n for n, d in todo.items() if ajeno.encode() in d or ajeno.encode("utf-16-le") in d]
            if donde:
                fallos.append(f"lleva «{ajeno}» de {otro['nombre']} en {donde[:3]}")
    print(f"{apk.name}: {datos['package']} v{datos['versionName']} ({datos['versionCode']}), «{nombre and nombre[1]}», "
          f"{(config.get('server') or {}).get('url')}, {apk.stat().st_size / 1e6:.1f} MB → "
          f"{'bien' if not fallos else '; '.join(fallos)}")
    return fallos + ([] if datos["versionCode"] else ["sin version"])


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    carpeta = Path(sys.argv[1])
    mal = sum(len(revisar(a, carpeta / f"{a['id']}.apk")) for a in ASISTENTES)
    versiones = {leer_apk(carpeta / f"{a['id']}.apk")["versionCode"] for a in ASISTENTES}
    if len(versiones) != 1:
        sys.exit(f"Las apps no tienen la misma versión: {versiones}")
    if mal:
        sys.exit(1)


if __name__ == "__main__":
    main()
