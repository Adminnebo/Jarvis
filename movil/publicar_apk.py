"""Publica las apps de Android en un Release de GitHub para que los telefonos se actualicen solos.

Lo corre el flujo «APK Android» (.github/workflows/apk.yml) despues de compilar en main y de
comprobar la firma fija. Hay una app por asistente (movil/asistentes.json), todas con la misma
version, y van juntas en el Release `movil-v<versionCode>`. De cada una:

  - <id>.apk         el APK (el enlace .../releases/latest/download/jarvis.apk sirve para
                     mandarle la app a alguien nuevo)
  - <id>-movil.json  {package, versionCode, versionName, sha256, tamano, notas, url, commit}

y lo marca como el ultimo. El servidor de cada asistente (backend/movil_version.py) lee el json
de la suya, baja el APK, lo comprueba y avisa a quien tenga una version mas vieja.

De cada app solo publica si el versionCode es MAS ALTO que el ya publicado de ESA app: un cambio de
movil/ sin subir el versionCode no reemplaza la version que ya tienen los telefonos. Un asistente
nuevo, que no tiene nada publicado, se agrega al Release de la version actual sin tocar a los demas.

Con "publicar": false en asistentes.json la app se compila y se comprueba, pero no se publica.

Las notas salen de movil/novedades.json, solo si su versionCode es el de este APK: "notas" para
todas, o "notas_de": {"<id>": "..."} para una en particular.

    python3 movil/publicar_apk.py <carpeta con jarvis.apk, odim.apk…> [--seco]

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

AQUI = Path(__file__).resolve().parent
ASISTENTES = json.loads((AQUI / "asistentes.json").read_text(encoding="utf-8"))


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


def notas(codigo: int, quien: str) -> str:
    try:
        datos = json.loads((AQUI / "novedades.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(datos, dict) or datos.get("versionCode") != codigo:
        return ""
    return str((datos.get("notas_de") or {}).get(quien) or datos.get("notas") or "").strip()[:500]


def publicada(repo: str, quien: str) -> int:
    """El versionCode de la app de ese asistente en el ultimo Release (0 si todavia no hay)."""
    url = f"https://github.com/{repo}/releases/latest/download/{quien}-movil.json"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return int(json.load(r).get("versionCode") or 0)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return 0
        raise


def revisar(carpeta: Path, repo: str, commit: str) -> tuple[int, list[dict]]:
    """(versionCode, lo que toca publicar). Todas las apps tienen que estar y con la misma version."""
    codigo, pendientes = 0, []
    for a in ASISTENTES:
        apk = carpeta / f"{a['id']}.apk"
        if not apk.is_file():
            sys.exit(f"Falta {apk.name}: se publican todas las apps o ninguna.")
        info = leer_apk(apk)
        if info["package"] != a["paquete"] or info["versionCode"] <= 0:
            sys.exit(f"{apk.name} no es la app de {a['nombre']}: {info}")
        if codigo and info["versionCode"] != codigo:
            sys.exit(f"{apk.name} tiene la versión {info['versionCode']} y las demás la {codigo}.")
        codigo = info["versionCode"]
        if not a.get("publicar", True):
            print(f"{a['nombre']}: se compila y se comprueba, pero no se publica (asistentes.json).")
            continue
        ya = publicada(repo, a["id"])
        if codigo <= ya:
            print(f"{a['nombre']}: la versión {codigo} no es más nueva que la publicada ({ya}), no se toca. "
                  "Para que los teléfonos la reciban, sube el versionCode en movil/android/app/build.gradle.")
            continue
        indice = {
            "package": a["paquete"],
            "versionCode": codigo,
            "versionName": info["versionName"] or str(codigo),
            "sha256": sha256(apk),
            "tamano": apk.stat().st_size,
            "notas": notas(codigo, a["id"]),
            "url": f"https://github.com/{repo}/releases/download/movil-v{codigo}/{apk.name}",
            "commit": commit,
        }
        print(json.dumps(indice, ensure_ascii=False, indent=2))
        pendientes.append({"quien": a, "apk": apk, "indice": indice})
    return codigo, pendientes


def main() -> None:
    argumentos = [a for a in sys.argv[1:] if not a.startswith("--")]
    seco = "--seco" in sys.argv
    if len(argumentos) != 1:
        sys.exit(__doc__)
    repo = os.environ.get("GITHUB_REPOSITORY") or "Adminnebo/Jarvis"
    commit = os.environ.get("GITHUB_SHA") or ""

    codigo, pendientes = revisar(Path(argumentos[0]), repo, commit)
    if not pendientes:
        return
    tag = f"movil-v{codigo}"
    nombres = " y ".join(p["quien"]["nombre"] for p in pendientes)
    if seco:
        print(f"(seco) Publicaría {nombres} en {tag} de {repo}.")
        return

    with tempfile.TemporaryDirectory() as tmp:
        # El APK primero y el json (lo que leen los servidores) al final.
        archivos = [str(p["apk"]) for p in pendientes]
        for p in pendientes:
            json_ = Path(tmp) / f"{p['quien']['id']}-movil.json"
            json_.write_text(json.dumps(p["indice"], ensure_ascii=False, indent=2), encoding="utf-8")
            archivos.append(str(json_))
        existe = subprocess.run(["gh", "release", "view", tag, "--repo", repo], capture_output=True).returncode == 0
        if existe:
            # Una corrida anterior lo creo a medias, o es un asistente nuevo en la version de siempre.
            for archivo in archivos:
                subprocess.run(["gh", "release", "upload", tag, archivo, "--clobber", "--repo", repo], check=True)
            subprocess.run(["gh", "release", "edit", tag, "--latest", "--repo", repo], check=True)
        else:
            version = pendientes[0]["indice"]["versionName"]
            texto = (f"{nombres} para Android, versión {version}. {notas(codigo, pendientes[0]['quien']['id'])}\n\n"
                     "Los teléfonos con la app instalada se actualizan desde ella (Integraciones). Para "
                     "instalarla por primera vez: " + ", ".join(p["apk"].name for p in pendientes) + ".")
            subprocess.run(["gh", "release", "create", tag, *archivos, "--repo", repo,
                            "--target", commit or "main", "--title", f"{nombres} para Android v{version}",
                            "--notes", texto, "--latest"], check=True)
    print(f"Publicado {nombres} en {tag}: los teléfonos lo verán en unos minutos.")


if __name__ == "__main__":
    main()
