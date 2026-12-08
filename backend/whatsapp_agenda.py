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

Encima de la agenda van los nombres puestos a mano en la app (renombrar): ganan siempre,
no se tocan al sincronizar ni al borrar la agenda y sirven tambien sin el APK. Solo con
nombres a mano (sin agenda) no se marca a nadie con «~».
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


class Nombres(dict):
    """{numero (o jid): nombre}: la agenda con los nombres puestos a mano encima.

    de_telefono: si hay agenda del telefono (solo entonces se marca «~» a los demas).
    a_mano: las claves que vienen de renombrar.
    """
    de_telefono = False
    a_mano: frozenset = frozenset()


def nombres(usuario_id: str) -> Nombres:
    """La agenda de la persona con sus nombres a mano encima (vacio si no hay ninguno)."""
    with basedatos.conexion() as con:
        resultado = Nombres((f["numero"], f["nombre"]) for f in con.execute(
            "SELECT numero, nombre FROM whatsapp_agenda WHERE usuario_id = ?", (usuario_id,)))
        manuales = {f["clave"]: f["nombre"] for f in con.execute(
            "SELECT clave, nombre FROM whatsapp_renombres WHERE usuario_id = ?", (usuario_id,))}
    resultado.de_telefono = bool(resultado)
    resultado.update(manuales)
    resultado.a_mano = frozenset(manuales)
    return resultado


def clave_de(jid: str, telefono: str = "") -> str:
    """El numero si se sabe; si no, el jid (chats @lid sin numero)."""
    numero = normalizar(telefono)
    if str(jid).endswith("@lid") and numero == re.sub(r"\D", "", str(jid).split("@")[0]):
        numero = ""          # el id de un @lid no es un telefono
    if not numero and str(jid).endswith("@s.whatsapp.net"):
        numero = normalizar(str(jid).split("@")[0])
    return numero or str(jid or "").strip()


def renombrar(usuario_id: str, clave: str, nombre: str) -> str:
    """Pone (o, con el nombre vacio, quita) el nombre a mano. Devuelve el que quedo."""
    nombre = re.sub(r"\s+", " ", str(nombre or "")).strip()[:80]
    with basedatos.conexion() as con:
        if nombre:
            con.execute("INSERT INTO whatsapp_renombres (usuario_id, clave, nombre, actualizado) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(usuario_id, clave) DO UPDATE SET nombre = excluded.nombre, "
                        "actualizado = excluded.actualizado", (usuario_id, clave, nombre, time.time()))
        else:
            con.execute("DELETE FROM whatsapp_renombres WHERE usuario_id = ? AND clave = ?", (usuario_id, clave))
    return nombre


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
    de_telefono = getattr(agenda, "de_telefono", True)
    a_mano = getattr(agenda, "a_mano", frozenset())
    for chat in chats:
        clave = next((c for c in (chat.get("telefono"), chat.get("id")) if c and c in agenda), None)
        if clave:
            if not chat.get("agenda"):
                chat["nombre_whatsapp"] = chat.get("nombre_whatsapp") or chat.get("nombre")
            chat["nombre"], chat["agenda"], chat["propio"] = agenda[clave], True, False
            chat["a_mano"] = clave in a_mano
        elif de_telefono and chat.get("nombre") and not chat.get("agenda"):
            chat["propio"] = True
    return chats
