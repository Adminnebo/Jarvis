"""Nombres dichos en voz alta: como suenan en español."""

import pytest

from backend import parecidos


@pytest.mark.parametrize("buscado, nombre", [
    ("Yeferson", "Jefferson"), ("Yonas", "Jonás"), ("Jeferson", "Jefferson"), ("Jeffersn", "Jefferson"),
    ("Gerson", "Jerson"), ("Bictor", "Víctor"), ("Kelvin", "Kelvyn"), ("Yeni", "Jenny"),
    ("tulio nunes", "Jh Tulio Cénen Nuñez"), ("Sanches", "Sánchez Ferreira"), ("Raquel", "Rakel"),
])
def test_suenan_igual(buscado, nombre):
    assert parecidos.parecido(buscado, nombre)


@pytest.mark.parametrize("buscado, nombre", [
    ("Tulio", "Julio"), ("Maria", "Mario"), ("Pedro", "Jefferson"), ("Ana Perez", "Ana Gómez"), ("", "Ana")])
def test_no_se_confunden(buscado, nombre):
    assert not parecidos.parecido(buscado, nombre)
