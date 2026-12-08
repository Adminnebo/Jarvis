"""Encontrar a una persona por un nombre dicho en voz alta.

Con voz el nombre llega como lo entendio el reconocimiento: «Yeferson» por Jefferson,
«Yonas» por Jonás, «Jeferson» con una f. Primero se busca tal cual (sin tildes ni
mayusculas); solo si eso no encuentra nada se prueba «parecido»: como suena en español
(y/ll/j/g, b/v, s/z/c, la h muda, letras dobles) y, para palabras largas, con una o dos
letras de diferencia.
"""

import re
import unicodedata
from difflib import SequenceMatcher

PARECIDO_MINIMO = 0.85      # SequenceMatcher entre dos palabras ya pasadas por fonetico()
LARGO_MINIMO = 5            # las palabras mas cortas solo cuentan si suenan igual


def plano(texto) -> str:
    """Sin tildes ni mayusculas: "Nuñez" y "nunez" son lo mismo."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(texto or ""))
                   if not unicodedata.combining(c)).casefold()


def fonetico(palabra: str) -> str:
    """Como suena en español, para comparar: Jefferson, Yeferson y Geferson dan lo mismo."""
    p = re.sub(r"[^a-z]", "", plano(palabra))
    p = p.replace("ph", "f").replace("sh", "ch").replace("ch", "\x01").replace("h", "").replace("\x01", "ch")
    p = re.sub(r"qu(?=[ei])", "k", p)
    p = re.sub(r"gu(?=[ei])", "g", p)
    p = re.sub(r"g(?=[ei])", "y", p)
    p = re.sub(r"c(?=[ei])", "s", p)
    p = p.replace("ll", "y").replace("j", "y").replace("c", "k").replace("q", "k")
    p = p.replace("z", "s").replace("x", "s").replace("v", "b").replace("w", "u")
    p = re.sub(r"y(?![aeiou])", "i", p)          # Kelvyn, Rey: la y sin vocal detras suena i
    return re.sub(r"(.)\1+", r"\1", p)


def _palabras(texto) -> list[str]:
    return [p for p in re.split(r"[^a-z0-9]+", plano(texto)) if p]


def tiene_letras(texto) -> bool:
    return bool(re.search(r"[a-z]", plano(texto)))


def coincide(buscado, nombre) -> bool:
    """Todas las palabras buscadas estan en el nombre ("tulio nunez" -> "Jh Tulio Cénen Nuñez")."""
    palabras = plano(buscado).split()
    return bool(palabras) and all(p in plano(nombre) for p in palabras)


def parecido(buscado, nombre) -> bool:
    """Cada palabra buscada suena como (o casi como) alguna del nombre."""
    buscadas = [fonetico(p) for p in _palabras(buscado) if tiene_letras(p)]
    del_nombre = [fonetico(p) for p in _palabras(nombre) if tiene_letras(p)]
    if not buscadas or not del_nombre:
        return False

    def una(b: str) -> bool:
        return any(b == n or (len(b) >= 3 and n.startswith(b))
                   or (len(b) >= LARGO_MINIMO and SequenceMatcher(None, b, n).ratio() >= PARECIDO_MINIMO)
                   for n in del_nombre)

    return all(una(b) for b in buscadas if b)
