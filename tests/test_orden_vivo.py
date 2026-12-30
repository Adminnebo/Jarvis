"""El orden de la voz en vivo (web/orden-vivo.js): tu frase arriba de la respuesta aunque su
transcripcion llegue tarde, y el historial en el mismo orden. Las pruebas son de JS
(tests/js/orden_vivo.test.mjs) y se corren con node; sin node se saltan."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
PRUEBAS = [str(RAIZ / "tests" / "js" / f"{n}.test.mjs") for n in ("orden_vivo", "voz_apagar", "visor_ordenes")]


def _node():
    for candidato in (os.environ.get("NODE"), shutil.which("node"),
                      str(Path.home() / ".cache/n8n-prueba-local/node/bin/node")):
        if candidato and Path(candidato).is_file():
            return candidato
    return None


@pytest.mark.skipif(not _node(), reason="sin node para correr las pruebas de JS")
def test_orden_de_la_voz_en_vivo():
    salida = subprocess.run([_node(), "--test", *PRUEBAS], cwd=RAIZ,
                            capture_output=True, text=True, timeout=60)
    assert salida.returncode == 0, salida.stdout + salida.stderr
