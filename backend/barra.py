"""La barra de abajo del celular y el menu «Más» (web/estructura.js), de cada persona.

En el celular la barra es: Jarvis fijo a la izquierda, ESPACIOS lugares que elige la
persona y «Más» fijo a la derecha. Todo lo que no esta en la barra va como cuadrito en
el menu «Más», en el orden que la persona deje al arrastrarlos. Se guarda aqui (y no solo
en el telefono) para que la siga entre dispositivos y reinstalaciones; la pagina guarda
una copia local para pintar la barra al instante.

Lo guardado se limpia siempre al leer y al escribir: un id que ya no existe o que la
persona no puede ver se ignora, y su lugar en la barra se rellena con los de por defecto.
Un lugar vacio que la persona dejo a proposito (subio uno al menu) se respeta.
"""

import json
from datetime import datetime, timezone

from . import basedatos

# En un telefono de 360 px caben 5 botones comodos (Jarvis + 3 + Más): con 4 en el medio
# las pastillas quedan casi pegadas y «Recordatorios» se corta. Ver el PR del menu de cuadritos.
ESPACIOS = 3

# Lo que puede ir en la barra o en el menu, en el orden por defecto. Jarvis y «Más» son
# fijos y no estan aqui. Los ids de las vistas son los de VISTAS en web/estructura.js.
ELEMENTOS = (
    "whatsapp", "correo", "calendario", "reuniones", "aldia", "recordatorios",
    "tareas", "meet", "drive", "avisos", "ajustes",
)

# Los que solo ve un admin (rol "admin"). Hoy ninguno de la barra: lo de administracion
# vive dentro de «Ajustes», que la pagina filtra igual que antes. Queda el lugar por si
# algun dia una vista es solo de admin.
SOLO_ADMIN: frozenset[str] = frozenset()

POR_DEFECTO_BARRA = ("whatsapp", "correo", "calendario")


class ErrorBarra(ValueError):
    pass


def permitidos(rol: str) -> list[str]:
    return [e for e in ELEMENTOS if rol == "admin" or e not in SOLO_ADMIN]


def normalizar(barra, orden, rol: str) -> dict:
    """La barra (ESPACIOS lugares, None = vacio) y el orden del menu, limpios.

    - En la barra: lo desconocido, lo que no le toca y lo repetido se cae; cada uno que se
      cae deja su lugar a uno de los de por defecto (que no este ya en la barra). Si no
      queda ninguno por defecto libre, el lugar queda vacio.
    - En el menu: todo lo permitido que no esta en la barra, una vez, en el orden guardado;
      lo que falte (algo nuevo) va al final en el orden por defecto.
    """
    validos = permitidos(rol)
    barra = list(barra or [])[:ESPACIOS]
    barra += [None] * (ESPACIOS - len(barra))
    limpia: list[str | None] = []
    caidos: list[int] = []
    for i, e in enumerate(barra):
        if e is None or e == "":
            limpia.append(None)
        elif isinstance(e, str) and e in validos and e not in limpia:
            limpia.append(e)
        else:
            limpia.append(None)
            caidos.append(i)
    for i in caidos:
        libre = next((d for d in POR_DEFECTO_BARRA + tuple(validos) if d in validos and d not in limpia), None)
        limpia[i] = libre

    en_barra = {e for e in limpia if e}
    menu: list[str] = []
    for e in orden or []:
        if isinstance(e, str) and e in validos and e not in en_barra and e not in menu:
            menu.append(e)
    menu += [e for e in validos if e not in en_barra and e not in menu]
    return {"barra": limpia, "orden": menu}


def por_defecto(rol: str) -> dict:
    return normalizar(list(POR_DEFECTO_BARRA), [], rol)


def leer(usuario_id: str, rol: str) -> dict:
    with basedatos.conexion() as con:
        f = con.execute("SELECT barra, orden FROM estructura_barra WHERE usuario_id = ?", (usuario_id,)).fetchone()
    if not f:
        return {**por_defecto(rol), "guardada": False}
    try:
        barra, orden = json.loads(f["barra"]), json.loads(f["orden"])
    except ValueError:
        return {**por_defecto(rol), "guardada": False}
    if not isinstance(barra, list) or not isinstance(orden, list):
        return {**por_defecto(rol), "guardada": False}
    return {**normalizar(barra, orden, rol), "guardada": True}


def guardar(usuario_id: str, rol: str, barra: list, orden: list) -> dict:
    if len(barra) > ESPACIOS:
        raise ErrorBarra(f"La barra tiene {ESPACIOS} lugares.")
    if len(orden) > 4 * len(ELEMENTOS):
        raise ErrorBarra("Demasiados elementos.")
    limpio = normalizar(barra, orden, rol)
    with basedatos.conexion() as con:
        con.execute(
            "INSERT INTO estructura_barra (usuario_id, barra, orden, actualizado) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (usuario_id) DO UPDATE SET barra = excluded.barra, orden = excluded.orden, "
            "actualizado = excluded.actualizado",
            (usuario_id, json.dumps(limpio["barra"]), json.dumps(limpio["orden"]),
             datetime.now(timezone.utc).isoformat(timespec="seconds")))
    return {**limpio, "guardada": True}


def restablecer(usuario_id: str, rol: str) -> dict:
    with basedatos.conexion() as con:
        con.execute("DELETE FROM estructura_barra WHERE usuario_id = ?", (usuario_id,))
    return {**por_defecto(rol), "guardada": False}
