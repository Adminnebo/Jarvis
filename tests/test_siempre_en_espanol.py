"""En los Jarvis flotantes las reglas del panel van primero y la del idioma quedaba muy abajo: hablaba en ingles."""

import pytest

from backend import acceso, cerebro, erp, paneles_jh

ED = acceso.Usuario("sb-ed", "Ed", "admin")


@pytest.mark.parametrize("panel", ["", "erp", "kpis", "sitio", "sitio_jh", "conversaciones"])
def test_el_idioma_va_antes_que_las_reglas_del_panel(panel, monkeypatch):
    monkeypatch.setattr(erp, "en_la_lista", lambda usuario: True)
    paneles_jh._activos.clear()
    if panel:
        paneles_jh.activar(ED.id, panel, "t")
    try:
        texto = cerebro.instrucciones(ED)
        assert texto.index("SIEMPRE en español") < 200
        assert texto.count(cerebro.SIEMPRE_EN_ESPANOL) == 1
        voz = cerebro.configuracion_de_sesion(ED)["instructions"]
        assert voz.endswith("todo lo que digas va en español.")
    finally:
        paneles_jh._activos.clear()
