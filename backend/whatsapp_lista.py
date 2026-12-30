"""La lista de chats de la vista de WhatsApp: una fila por persona y sus marcas al dia.

Dos cosas que Evolution deja a medias:

- Desde que WhatsApp usa ids @lid, una misma persona puede tener dos chats: el de su numero
  (<numero>@s.whatsapp.net, con lo viejo) y el @lid (con lo nuevo). Las confirmaciones llegan
  solo al @lid. `juntar` deja una fila por persona y dice cuales son sus otros chats («otros»),
  para que la vista lea los dos juntos.
- findChats no dice si el ultimo mensaje se entrego o se leyo. Eso llega por el webhook
  (messages.update): `anotar` lo guarda unos dias y `con_marcas` lo pone en la lista.
"""

import time

from . import basedatos, whatsapp_agenda

DIAS = 30
_ORDEN = {"pendiente": 0, "enviado": 1, "entregado": 2, "leido": 3}
_ultima_poda = 0.0


def mayor(a: str | None, b: str | None) -> str | None:
    """La marca mas avanzada de las dos: un leido no vuelve a enviado."""
    return max((a, b), key=lambda e: _ORDEN.get(e or "", -1))


def anotar(usuario_id: str, mensaje_id: str, estado: str) -> None:
    global _ultima_poda
    if not mensaje_id or estado not in _ORDEN:
        return
    ahora = time.time()
    with basedatos.conexion() as con:
        fila = con.execute("SELECT estado FROM whatsapp_marcas WHERE usuario_id = ? AND mensaje_id = ?",
                           (usuario_id, mensaje_id)).fetchone()
        if fila and _ORDEN.get(fila["estado"], -1) >= _ORDEN[estado]:
            return
        con.execute("INSERT INTO whatsapp_marcas (usuario_id, mensaje_id, estado, cuando) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(usuario_id, mensaje_id) DO UPDATE SET estado = excluded.estado, "
                    "cuando = excluded.cuando", (usuario_id, mensaje_id, estado, ahora))
        if ahora - _ultima_poda > 86400:
            _ultima_poda = ahora
            con.execute("DELETE FROM whatsapp_marcas WHERE cuando < ?", (ahora - DIAS * 86400,))


def con_marcas(usuario_id: str, chats: list[dict]) -> list[dict]:
    mios = {c["ultimo_id"]: c for c in chats if c.get("ultimo_mio") and c.get("ultimo_id")}
    if mios:
        with basedatos.conexion() as con:
            filas = con.execute(
                f"SELECT mensaje_id, estado FROM whatsapp_marcas WHERE usuario_id = ? "
                f"AND mensaje_id IN ({','.join('?' * len(mios))})", (usuario_id, *mios)).fetchall()
        for f in filas:
            chat = mios[f["mensaje_id"]]
            chat["ultimo_estado"] = mayor(chat.get("ultimo_estado"), f["estado"])
    return chats


def juntar(chats: list[dict]) -> list[dict]:
    """Una fila por persona, en el orden en que venian. Manda el chat @lid (ahi llega lo nuevo);
    el ultimo mensaje, la hora y los no leidos son los del chat que se movio mas tarde."""
    grupos: dict[str, list[dict]] = {}
    for chat in chats:
        clave = whatsapp_agenda.clave_de(chat["id"], chat.get("telefono") or "")
        grupos.setdefault(clave, []).append(chat)
    salida = []
    for grupo in grupos.values():
        if len(grupo) == 1:
            salida.append(grupo[0])
            continue
        reciente = max(grupo, key=lambda c: c.get("actualizado") or 0)
        principal = next((c for c in grupo if str(c["id"]).endswith("@lid")), reciente)
        con_nombre = next((c for c in (principal, *grupo) if c.get("nombre")), principal)
        salida.append({**con_nombre, **{k: v for k, v in reciente.items()
                                        if k.startswith("ultimo") or k in ("actualizado", "no_leidos")},
                       "id": principal["id"], "otros": [c["id"] for c in grupo if c is not principal]})
    return salida
