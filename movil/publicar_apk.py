"""Publica el APK de Jarvis en un Release de GitHub para que los telefonos se actualicen solos.

Lo corre el flujo «APK Android» (.github/workflows/apk.yml) despues de compilar en main y de
comprobar la firma fija. Crea el Release `movil-v<versionCode>` con:

  - jarvis.apk         el APK (el enlace .../releases/latest/download/jarvis.apk sirve para
                       mandarle la app a alguien nuevo)
  - jarvis-movil.json  {package, versionCode, versionName, sha256, tamano, notas, url, commit}

y lo marca como el ultimo. Jarvis (backend/movil_version.py) lee ese json, baja el APK, lo
comprueba y avisa a quien tenga una version mas vieja.

Solo publica si el versionCode es MAS ALTO que el ya publicado: un cambio de movil/ sin subir
el versionCode no reemplaza la version que ya tienen los telefonos.

Las notas salen de movil/novedades.json, solo si su versionCode es el de este APK.

    python3 movil/publicar_apk.py <app-debug.apk> [--seco]

Variables: GITHUB_REPOSITORY (Adminnebo/Jarvis), GITHUB_SHA, GH_TOKEN (para `gh`), ANDROID_HOME.
--seco: no publica nada, solo dice lo que haria.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

PAQUETE = "com.neboai.jarvis"
AQUI = Path(__file__).resolve().parent


def aapt2() -> str:
    hallado = shutil.which("aapt2")
    if hallado:
        return hallado
    herramientas = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or "") / "build-tools"
    versiones = sorted(herramientas.glob("*/aapt2"),
                       key=lambda p: [int(x) if x.isdigit() else 0 for x in re.split(r"[.-]", p.parent.name)])
    if not versiones:
        sys.exit("No encuentro aapt2 (ANDROID_HOME/build-tools).")
    return str(versiones[-1])


def leer_apk(apk: Path) -> dict:
    salida = subprocess.run([aapt2(), "dump", "badging", str(apk)], check=True, capture_output=True, text=True).stdout
    linea = next((l for l in salida.splitlines() if l.startswith("package:")), "")
    datos = dict(re.findall(r"(\w+)='([^']*)'", linea))
    return {"package": datos.get("name"), "versionCode": int(datos.get("versionCode") or 0),
            "versionName": datos.get("versionName") or ""}


def sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with ruta.open("rb") as f:
        for pedazo in iter(lambda: f.read(1 << 20), b""):
            h.update(pedazo)
    return h.hexdigest()


def notas(codigo: int) -> str:
    try:
        datos = json.loads((AQUI / "novedades.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(datos, dict) or datos.get("versionCode") != codigo:
        return ""
    return str(datos.get("notas") or "").strip()[:500]


def publicada(repo: str) -> int:
    """El versionCode del ultimo Release publicado (0 si todavia no hay)."""
    url = f"https://github.com/{repo}/releases/latest/download/jarvis-movil.json"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return int(json.load(r).get("versionCode") or 0)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return 0
        raise


def main() -> None:
    argumentos = [a for a in sys.argv[1:] if not a.startswith("--")]
    seco = "--seco" in sys.argv
    if len(argumentos) != 1:
        sys.exit(__doc__)
    apk = Path(argumentos[0])
    repo = os.environ.get("GITHUB_REPOSITORY") or "Adminnebo/Jarvis"
    commit = os.environ.get("GITHUB_SHA") or ""

    info = leer_apk(apk)
    if info["package"] != PAQUETE or info["versionCode"] <= 0:
        sys.exit(f"Este APK no es la app de Jarvis: {info}")
    codigo = info["versionCode"]
    ya = publicada(repo)
    if codigo <= ya:
        print(f"La versión {codigo} no es más nueva que la publicada ({ya}): no se publica. "
              "Para que los teléfonos la reciban, sube el versionCode en movil/android/app/build.gradle.")
        return

    tag = f"movil-v{codigo}"
    indice = {
        "package": PAQUETE,
        "versionCode": codigo,
        "versionName": info["versionName"] or str(codigo),
        "sha256": sha256(apk),
        "tamano": apk.stat().st_size,
        "notas": notas(codigo),
        "url": f"https://github.com/{repo}/releases/download/{tag}/jarvis.apk",
        "commit": commit,
    }
    print(json.dumps(indice, ensure_ascii=False, indent=2))
    if seco:
        print(f"(seco) Publicaría {tag} en {repo} (la publicada es la {ya}).")
        return

    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "jarvis.apk"
        shutil.copyfile(apk, copia)
        archivo_indice = Path(tmp) / "jarvis-movil.json"
        archivo_indice.write_text(json.dumps(indice, ensure_ascii=False, indent=2), encoding="utf-8")
        texto = (f"Jarvis para Android, versión {indice['versionName']}. "
                 f"{indice['notas']}\n\nLos teléfonos con la v14 o más nueva se actualizan desde la app "
                 "(Integraciones › App de Jarvis). Para instalarla por primera vez: jarvis.apk.").strip()
        existe = subprocess.run(["gh", "release", "view", tag, "--repo", repo], capture_output=True).returncode == 0
        if existe:
            # Una corrida anterior lo creo a medias: el APK primero, el json (lo que lee Jarvis) al final.
            subprocess.run(["gh", "release", "upload", tag, str(copia), "--clobber", "--repo", repo], check=True)
            subprocess.run(["gh", "release", "upload", tag, str(archivo_indice), "--clobber", "--repo", repo], check=True)
            subprocess.run(["gh", "release", "edit", tag, "--latest", "--repo", repo], check=True)
        else:
            subprocess.run(["gh", "release", "create", tag, str(copia), str(archivo_indice), "--repo", repo,
                            "--target", commit or "main", "--title", f"Jarvis para Android v{indice['versionName']}",
                            "--notes", texto, "--latest"], check=True)
    print(f"Publicado {tag}: los teléfonos con la v14+ lo verán en unos minutos.")


if __name__ == "__main__":
    main()
