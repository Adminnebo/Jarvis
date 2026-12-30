"""Lo que la vista de calendario calcula en el navegador (web/apps/feriados.js), con node.
Sin node se salta, igual que test_orden_vivo.py."""

import subprocess

import pytest
from test_orden_vivo import RAIZ, _node


@pytest.mark.skipif(not _node(), reason="sin node para correr las pruebas de JS")
def test_feriados_repetidos():
    salida = subprocess.run([_node(), "--test", str(RAIZ / "tests/js/feriados.test.mjs")], cwd=RAIZ,
                            capture_output=True, text=True, timeout=60)
    assert salida.returncode == 0, salida.stdout + salida.stderr
