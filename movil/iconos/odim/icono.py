"""Los iconos de Odim, por codigo: una «O» abierta con la esfera del asistente dentro, como un ojo.

    python3 movil/iconos/odim/icono.py [carpeta web/ de Odim]   # necesita rsvg-convert

Deja el icono de la app en movil/android/app/src/odim/res y, si se da la carpeta, los de «Agregar a
inicio» en su iconos/.
"""
import subprocess
import sys
from pathlib import Path

RES = Path(__file__).resolve().parents[2] / "android/app/src/odim/res"
DEF = """<defs>
<radialGradient id="f" cx=".5" cy=".42" r=".75"><stop offset="0" stop-color="#13294a"/><stop offset="1" stop-color="#070b13"/></radialGradient>
<linearGradient id="a" x1=".1" y1="0" x2=".9" y2="1"><stop offset="0" stop-color="#d6eaff"/><stop offset=".45" stop-color="#4da3ff"/><stop offset="1" stop-color="#1b5fae"/></linearGradient>
<radialGradient id="e" cx=".36" cy=".32" r=".8"><stop offset="0" stop-color="#ffffff"/><stop offset=".5" stop-color="#9fd0ff"/><stop offset="1" stop-color="#3b8de6"/></radialGradient>
<radialGradient id="h"><stop offset="0" stop-color="#4da3ff" stop-opacity=".55"/><stop offset="1" stop-color="#4da3ff" stop-opacity="0"/></radialGradient></defs>"""
# El aro (radio 150) va de -21 a 291 grados: se abre arriba a la derecha.
ARO = "M396.0 202.2 A150 150 0 1 1 309.8 116.0"


def marca(escala=1.0):
    return (f'<g transform="translate(256 256) scale({escala}) translate(-256 -256)">'
            '<circle cx="256" cy="256" r="118" fill="url(#h)"/>'
            f'<path d="{ARO}" fill="none" stroke="url(#a)" stroke-width="44" stroke-linecap="round"/>'
            '<circle cx="256" cy="256" r="56" fill="url(#e)"/></g>')


def svg(dentro):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">{DEF}{dentro}</svg>'


FONDO = '<rect width="512" height="512" fill="url(#f)"/>'
CUADRO = '<rect x="21" y="21" width="470" height="470" rx="104" fill="url(#f)"/>'
REDONDO = '<circle cx="256" cy="256" r="235" fill="url(#f)"/>'


def png(dentro, lado, destino):
    destino.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["rsvg-convert", "-w", str(lado), "-h", str(lado), "-o", str(destino)],
                   input=svg(dentro).encode(), check=True)


for nombre, k in {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}.items():
    d = RES / f"mipmap-{nombre}"
    png(CUADRO + marca(.86), int(48 * k), d / "ic_launcher.png")
    png(REDONDO + marca(.86), int(48 * k), d / "ic_launcher_round.png")
    # Icono adaptable: 108dp, y Android recorta fuera de los 72 del centro.
    png(marca(.74), int(108 * k), d / "ic_launcher_foreground.png")
    png(FONDO, int(108 * k), d / "ic_launcher_fondo.png")

if len(sys.argv) > 1:
    web = Path(sys.argv[1]) / "iconos"
    png(FONDO + marca(1.0), 512, web / "odim-512.png")
    png(FONDO + marca(1.0), 192, web / "odim-192.png")
    png(FONDO + marca(1.0), 180, web / "odim-180.png")
    png(FONDO + marca(.82), 512, web / "odim-512-maskable.png")
