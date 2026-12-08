"""La agenda del telefono de la persona: los nombres con que ELLA guardo a cada uno.

WhatsApp (Evolution) solo trae el nombre que cada contacto se puso en su propio WhatsApp
(medido el 2026-12-08: en todos los chats con los dos, el de la lista de contactos y el
de los mensajes eran el mismo). La agenda la manda la app de Android (movil/,
AgendaPlugin) con permiso de la persona: solo nombre y numero.

Con agenda (decision de Ed, 2026-12-08):
- el nombre de la agenda va por encima de todo;
- a quien no esta en la agenda se le muestra el nombre que se puso, con «~» delante,
  como hace WhatsApp («propio» en el chat);
- sin agenda todo queda como antes (no se sabe quien esta guardado).

Se reemplaza entera en cada sincronizacion y se puede borrar (DELETE /api/apps/whatsapp/agenda).
"""

import re
import time

from . import basedatos

MAX_CONTACTOS = 10_000
PREFIJOS_RD = ("809", "829", "849")


def normalizar(numero) -> str:
    """Digitos con codigo de pais, o '' si no se puede saber (un numero local sin codigo)."""
    digitos = re.sub(r"\D", "", str(numero or ""))
    if digitos.startswith("00"):
        digitos = digitos[2:]
    if len(digitos) == 10 and digitos.startswith(PREFIJOS_RD):
        digitos = "1" + digitos
    return digitos if 11 <= len(digitos) <= 15 else ""


def guardar(usuario_id: str, contactos: list[dict]) -> int:
    """Reemplaza la agenda de la persona. Devuelve cuantos numeros quedaron."""
    filas: dict[str, str] = {}
    for contacto in contactos[:MAX_CONTACTOS]:
        nombre = str(contacto.get("nombre") or "").strip()[:80]
        if not nombre or re.fullmatch(r"[\d\s+()-]+", nombre):
            continue
        # El normalizado lo da Android con el codigo de pais del telefono (E.164).
        for crudo in (contacto.get("normalizado"), contacto.get("numero")):
            numero = normalizar(crudo)
            if numero:
                filas.setdefault(numero, nombre)
                break
    ahora = time.time()
    with basedatos.conexion() as con:
        con.execute("DELETE FROM whatsapp_agenda WHERE usuario_id = ?", (usuario_id,))
        con.executemany(
            "INSERT INTO whatsapp_agenda (usuario_id, numero, nombre, actualizado) VALUES (?, ?, ?, ?)",
            [(usuario_id, numero, nombre, ahora) for numero, nombre in filas.items()])
    return len(filas)


def borrar(usuario_id: str) -> None:
    with basedatos.conexion() as con:
        con.execute("DELETE FROM whatsapp_agenda WHERE usuario_id = ?", (usuario_id,))


def nombres(usuario_id: str) -> dict[str, str]:
    """{numero: nombre} de su agenda ({} si no la sincronizo)."""
    with basedatos.conexion() as con:
        return {f["numero"]: f["nombre"] for f in con.execute(
            "SELECT numero, nombre FROM whatsapp_agenda WHERE usuario_id = ?", (usuario_id,))}


def resumen(usuario_id: str) -> dict:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT COUNT(*) AS n, MAX(actualizado) AS cuando FROM whatsapp_agenda "
                           "WHERE usuario_id = ?", (usuario_id,)).fetchone()
    return {"contactos": int(fila["n"] or 0), "actualizado": fila["cuando"]}


def de_instancia(instancia: str) -> dict[str, str]:
    """La agenda del dueño de una instancia de Evolution."""
    with basedatos.conexion() as con:
        fila = con.execute("SELECT usuario_id FROM evolution_instancias WHERE instancia = ?",
                           (instancia,)).fetchone()
    return nombres(fila["usuario_id"]) if fila else {}


def aplicar(chats: list[dict], agenda: dict[str, str]) -> list[dict]:
    """Pone el nombre de la agenda y marca «propio» a los que no estan en ella.

    El nombre que la persona se puso queda en «nombre_whatsapp», para buscar tambien por el.
    """
    if not agenda:
        return chats
    for chat in chats:
        guardado = agenda.get(chat.get("telefono") or "")
        if guardado:
            if not chat.get("agenda"):
                chat["nombre_whatsapp"] = chat.get("nombre_whatsapp") or chat.get("nombre")
            chat["nombre"], chat["agenda"], chat["propio"] = guardado, True, False
        elif chat.get("nombre") and not chat.get("agenda"):
            chat["propio"] = True
    return chats
