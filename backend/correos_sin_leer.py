"""Lo que habla con Gmail y Outlook para el leido/no leido de Jarvis (correos_leidos.py):
cuantos hay sin leer en Recibidos, la lista «No leidos», marcar hilos por su id y
«Marcar todo como leido».

Aqui se lee del proveedor; lo que se escribe en Gmail/Outlook (solo con el permiso de
ordenar) pasa por correos_proveedor.py: «Marcar todo» lo usa en lote.

Los ids de hilo son los de la pestaña Correo: el threadId de Gmail, el id corto de
Outlook (integraciones.corto_de_hilo) o el de Zernio.
"""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from . import apps_correo, apps_correo_outlook, correos_leidos, correos_proveedor, gmail, integraciones, microsoft, outlook

POR_PAGINA = 50
TOPE = 500           # correos sin leer que se miran por pedido (solo ids, es barato)
TOPE_OUTLOOK = 300   # en Outlook se traen con sus datos para la lista
MAX_EXTRAS = 20      # hilos dejados sin leer en Jarvis que se revisan uno por uno
EN_PARALELO = 8
VIDA_CONTADOR = 30

# Las pestañas de Recibidos en Gmail, tal cual las pide la pantalla (correo.js, consulta()).
PRINCIPAL = "-category:promotions -category:social"
CATEGORIAS = {"category:promotions": "CATEGORY_PROMOTIONS", "category:social": "CATEGORY_SOCIAL"}

_contadores: dict[tuple[str, str], tuple[float, str, int]] = {}
VIDA_DESHACER = 900   # «Deshacer» de Marcar todo: 15 minutos
_deshacer: dict[str, dict] = {}
_candado_deshacer = threading.Lock()


def _leido(marca: tuple[bool, int] | None) -> bool:
    return marca is not None and marca[0]


def _zernio(usuario_id: str, buzon: str) -> bool:
    return buzon == "outlook" and outlook.via(usuario_id) == "zernio"


def _gmail(usuario_id: str, token: str | None) -> tuple[str, str]:
    """(token, cuenta) del Gmail de la persona. Sin Gmail: LookupError."""
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        raise LookupError("No tienes Gmail conectado.")
    return token or gmail.token_de_acceso(conexion["token"]), conexion.get("cuenta") or ""


def _desplazamiento(pagina: str) -> int:
    if (pagina or "").startswith("n:") and pagina[2:].isdigit():
        return int(pagina[2:])
    return 0


def _paginar(resumenes: list[dict], inicio: int) -> tuple[list[dict], str | None]:
    resumenes.sort(key=lambda r: r.get("fecha") or 0, reverse=True)
    siguiente = f"n:{inicio + POR_PAGINA}" if len(resumenes) > inicio + POR_PAGINA else None
    return resumenes[inicio:inicio + POR_PAGINA], siguiente


# --------------------------------------------------------------------------
# Los correos de un hilo (para marcarlo)
# --------------------------------------------------------------------------

def _mensajes_gmail(token: str, hilo: str) -> list[dict]:
    try:
        datos = gmail.hilo_completo(token, hilo, solo_cabeceras=True)
    except gmail.ErrorGmail as error:
        if error.revocado:
            raise
        return []   # ya no existe
    return apps_correo.mensajes_para_leidos(datos.get("messages") or [])


def _mensajes_graph(usuario_id: str, token: str, hilo: str) -> list[dict]:
    try:
        crudos = apps_correo_outlook._mensajes_de(usuario_id, token, hilo, campos="id,isRead,isDraft,receivedDateTime")
    except LookupError:
        return []
    except microsoft.ErrorMicrosoft as error:
        if error.revocado:
            raise
        return []
    return apps_correo_outlook.mensajes_para_leidos(crudos)


def marcar_hilos(usuario_id: str, buzon: str, hilos: list[str], leido: bool, token: str | None = None) -> int:
    """Marca hilos enteros en Jarvis (todos sus correos, como Gmail al marcar un hilo).
    Devuelve cuantos hilos."""
    hilos = list(dict.fromkeys(str(h) for h in hilos if h))[:200]
    if not hilos:
        return 0
    if _zernio(usuario_id, buzon):
        correos_leidos.marcar_pares(usuario_id, buzon, [(h, h) for h in hilos], leido)
        return len(hilos)
    pares = [(hilo, m["id"]) for hilo, mensajes in _mensajes_de_hilos(usuario_id, buzon, hilos, token)
             for m in mensajes]
    correos_leidos.marcar_pares(usuario_id, buzon, pares, leido)
    return len({h for h, _ in pares})


def _mensajes_de_hilos(usuario_id: str, buzon: str, hilos: list[str], token: str | None = None) -> list[tuple[str, list[dict]]]:
    """(hilo, sus correos [{"id", "no_leido" segun el proveedor, "fecha"}]) de los que existen."""
    if buzon == "gmail":
        token, _ = _gmail(usuario_id, token)
        buscar = lambda h: _mensajes_gmail(token, h)  # noqa: E731
    else:
        token_ol = outlook.token(usuario_id)
        buscar = lambda h: _mensajes_graph(usuario_id, token_ol, h)  # noqa: E731
    with ThreadPoolExecutor(max_workers=EN_PARALELO) as grupo:
        listas = list(grupo.map(buscar, hilos))
    return [(h, mensajes) for h, mensajes in zip(hilos, listas) if mensajes]


# --------------------------------------------------------------------------
# Lo que la persona dejo sin leer en Jarvis aunque el proveedor diga leido
# --------------------------------------------------------------------------

def _en_carpeta_gmail(resumen: dict, carpeta: str, consulta: str) -> bool:
    etiquetas = set(resumen.get("etiquetas") or [])
    if carpeta and carpeta not in etiquetas:
        return False
    if not carpeta and etiquetas & {"TRASH", "SPAM"}:
        return False
    if consulta == PRINCIPAL:
        return not etiquetas & {"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL"}
    if consulta in CATEGORIAS:
        return CATEGORIAS[consulta] in etiquetas
    return True


def _extras_gmail(usuario_id: str, token: str, carpeta: str, consulta: str, ya: set[str], propio: str) -> list[dict]:
    if consulta and consulta != PRINCIPAL and consulta not in CATEGORIAS:
        return []   # una busqueda libre no se puede revisar aqui: queda lo que diga Gmail
    hilos = [h for h in correos_leidos.hilos_sin_leer(usuario_id, "gmail", MAX_EXTRAS) if h not in ya]
    if not hilos:
        return []
    resumenes = correos_leidos.aplicar(usuario_id, "gmail", apps_correo.hilos_para_lista(token, hilos, propio))
    return [r for r in resumenes if r.get("no_leido") and _en_carpeta_gmail(r, carpeta, consulta)]


def _ruta_y_filtro(carpeta: str) -> tuple[str, str]:
    if carpeta == "STARRED":
        return "/me/messages", "flag/flagStatus eq 'flagged' and isRead eq false"
    if not carpeta:
        return "/me/messages", "isRead eq false"
    destino = quote(apps_correo_outlook._carpeta_valida(carpeta), safe="")
    return f"/me/mailFolders/{destino}/messages", "isRead eq false"


def _extras_graph(usuario_id: str, token: str, carpeta: str, ya: set[str], propio: str) -> list[dict]:
    hilos = [h for h in correos_leidos.hilos_sin_leer(usuario_id, "outlook", MAX_EXTRAS) if h not in ya]
    if not hilos:
        return []
    carpeta_id = None
    if carpeta and carpeta != "STARRED":
        nombre = quote(apps_correo_outlook._carpeta_valida(carpeta), safe="")
        carpeta_id = microsoft._api("GET", f"/me/mailFolders/{nombre}", token, params={"$select": "id"}).get("id")
    salida = []
    for hilo in hilos:
        try:
            mensajes = apps_correo_outlook._mensajes_de(usuario_id, token, hilo, campos=apps_correo_outlook.CAMPOS_LISTA)
        except LookupError:
            continue
        mensajes = [m for m in mensajes if not m.get("isDraft")
                    and (not carpeta_id or m.get("parentFolderId") == carpeta_id)]
        if carpeta == "STARRED" and not any((m.get("flag") or {}).get("flagStatus") == "flagged" for m in mensajes):
            continue
        if mensajes:
            mensajes.sort(key=lambda m: m.get("receivedDateTime") or "", reverse=True)
            salida += apps_correo_outlook._resumenes(usuario_id, mensajes, propio)
    return [r for r in correos_leidos.aplicar(usuario_id, "outlook", salida) if r.get("no_leido")]


# --------------------------------------------------------------------------
# La lista «No leidos»
# --------------------------------------------------------------------------

def lista(usuario_id: str, buzon: str, carpeta: str, consulta: str, pagina: str,
          token: str | None = None) -> tuple[list[dict], str | None]:
    """Los hilos sin leer para la persona (con lo de Jarvis), de a POR_PAGINA."""
    inicio = _desplazamiento(pagina)
    if buzon == "gmail":
        token, propio = _gmail(usuario_id, token)
        pares = gmail.mensajes_ids(token, [carpeta, "UNREAD"] if carpeta else ["UNREAD"], consulta, TOPE)
        guardadas = correos_leidos.marcas(usuario_id, "gmail", [m for m, _ in pares])
        orden = list(dict.fromkeys(h for m, h in pares if not _leido(guardadas.get(m))))
        pedazo = orden[inicio:inicio + POR_PAGINA]
        resumenes = correos_leidos.aplicar(usuario_id, "gmail", apps_correo.hilos_para_lista(token, pedazo, propio))
        resumenes = [r for r in resumenes if r.get("no_leido")]
        if not inicio:
            resumenes += _extras_gmail(usuario_id, token, carpeta, consulta, set(orden), propio)
        resumenes.sort(key=lambda r: r.get("fecha") or 0, reverse=True)
        return resumenes, (f"n:{inicio + POR_PAGINA}" if len(orden) > inicio + POR_PAGINA else None)
    if _zernio(usuario_id, buzon):
        todos = correos_leidos.aplicar(usuario_id, buzon, apps_correo_outlook._z_hilos(usuario_id, consulta))
        return [r for r in todos if r.get("no_leido")], None
    if consulta:   # Graph no junta $search con $filter: se filtra la pagina de la busqueda
        todos, siguiente = apps_correo_outlook.hilos(usuario_id, carpeta, consulta, pagina)
        return [r for r in correos_leidos.aplicar(usuario_id, buzon, todos) if r.get("no_leido")], siguiente
    token_ol, propio = outlook.token(usuario_id), outlook.direccion(usuario_id)
    ruta, filtro = _ruta_y_filtro(carpeta)
    # Graph no deja ordenar por un campo que no esta en el filtro: se ordena aqui.
    crudos = microsoft._api("GET", ruta, token_ol, params={
        "$filter": filtro, "$select": apps_correo_outlook.CAMPOS_LISTA, "$top": TOPE_OUTLOOK}).get("value") or []
    crudos = [m for m in crudos if not m.get("isDraft")]
    guardadas = correos_leidos.marcas(usuario_id, buzon, [m["id"] for m in crudos])
    crudos = [m for m in crudos if not _leido(guardadas.get(m["id"]))]
    crudos.sort(key=lambda m: m.get("receivedDateTime") or "", reverse=True)
    resumenes = correos_leidos.aplicar(usuario_id, buzon, apps_correo_outlook._resumenes(usuario_id, crudos, propio))
    resumenes = [r for r in resumenes if r.get("no_leido")]
    resumenes += _extras_graph(usuario_id, token_ol, carpeta, {r["id"] for r in resumenes}, propio)
    return _paginar(resumenes, inicio)


# --------------------------------------------------------------------------
# Cuantos sin leer en Recibidos
# --------------------------------------------------------------------------

def _contar_gmail(usuario_id: str, token: str | None) -> int:
    token, _ = _gmail(usuario_id, token)
    pares = gmail.mensajes_ids(token, ["INBOX", "UNREAD"], "", TOPE)
    guardadas = correos_leidos.marcas(usuario_id, "gmail", [m for m, _ in pares])
    hilos = {h for m, h in pares if not _leido(guardadas.get(m))}
    return len(hilos) + len(_extras_gmail(usuario_id, token, "INBOX", "", hilos, ""))


def _contar_graph(usuario_id: str) -> int:
    token = outlook.token(usuario_id)
    crudos = microsoft._api("GET", "/me/mailFolders/inbox/messages", token, params={
        "$filter": "isRead eq false", "$select": "id,conversationId,isDraft", "$top": TOPE}).get("value") or []
    crudos = [m for m in crudos if not m.get("isDraft")]
    guardadas = correos_leidos.marcas(usuario_id, "outlook", [m["id"] for m in crudos])
    hilos = {integraciones.corto_de_hilo(usuario_id, m.get("conversationId") or m["id"])
             for m in crudos if not _leido(guardadas.get(m["id"]))}
    return len(hilos) + len(_extras_graph(usuario_id, token, "INBOX", hilos, ""))


def contar(usuario_id: str, buzon: str, token: str | None = None) -> int:
    """Hilos sin leer en Recibidos para la persona (con lo de Jarvis). Guardado unos
    segundos; cualquier marca nueva lo vuelve a contar."""
    version = correos_leidos.version(usuario_id)
    guardado = _contadores.get((usuario_id, buzon))
    if guardado and guardado[1] == version and time.time() - guardado[0] < VIDA_CONTADOR:
        return guardado[2]
    if buzon == "gmail":
        n = _contar_gmail(usuario_id, token)
    elif _zernio(usuario_id, buzon):
        todos = correos_leidos.aplicar(usuario_id, buzon, apps_correo_outlook._z_hilos(usuario_id, ""))
        n = sum(1 for r in todos if r.get("no_leido"))
    else:
        n = _contar_graph(usuario_id)
    _contadores[(usuario_id, buzon)] = (time.time(), version, n)
    return n


def buzones(usuario_id: str) -> list[str]:
    salida = []
    conexion = integraciones.conexion(usuario_id)
    if conexion and conexion["estado"] == "conectado" and conexion["token"]:
        salida.append("gmail")
    if outlook.via(usuario_id):
        salida.append("outlook")
    return salida


def contar_todos(usuario_id: str) -> dict[str, int | None]:
    """{buzon: sin leer en Recibidos} de los que tiene conectados; None si ese fallo."""
    salida: dict[str, int | None] = {}
    for buzon in buzones(usuario_id):
        try:
            salida[buzon] = contar(usuario_id, buzon)
        except Exception as error:  # noqa: BLE001 - un buzon caido no tumba el otro
            print(f"  correos_sin_leer: no se pudo contar {buzon} ({type(error).__name__}).")
            salida[buzon] = None
    return salida


# --------------------------------------------------------------------------
# Marcar todo como leido
# --------------------------------------------------------------------------

def leer_todo(usuario_id: str, buzon: str, carpeta: str, consulta: str, visibles: list[str],
              token: str | None = None) -> dict:
    """Todo lo sin leer de esa carpeta (y esa pestaña o busqueda) queda leido en Jarvis y,
    si la cuenta dio el permiso de ordenar, tambien en Gmail/Outlook (en lote).

    `visibles`: los hilos que la pantalla tiene sin leer (los que el proveedor no ve).
    Devuelve {"hilos": los que cambiaron, "clave": para Deshacer, "proveedor": lo que paso
    en Gmail/Outlook (correos_proveedor.mensajes), "quedan": si habia mas de los que se
    miran de una vez (TOPE)}."""
    visibles = [str(h) for h in visibles or [] if h][:200]
    marcar: list[tuple[str, str]] = []   # (hilo, correo) que quedan leidos en Jarvis
    en_proveedor: list[str] = []          # correos sin leer en Gmail/Outlook
    cambiados: set[str] = set(visibles)
    extras: list[str] = []
    lleno = False
    zernio_ = _zernio(usuario_id, buzon)
    if buzon == "gmail":
        token, propio = _gmail(usuario_id, token)
        pares = gmail.mensajes_ids(token, [carpeta, "UNREAD"] if carpeta else ["UNREAD"], consulta, TOPE)
        lleno = len(pares) >= TOPE
        guardadas = correos_leidos.marcas(usuario_id, "gmail", [m for m, _ in pares])
        marcar += [(h, m) for m, h in pares]
        en_proveedor += [m for m, _ in pares]
        cambiados |= {h for m, h in pares if not _leido(guardadas.get(m))}
        extras = [r["id"] for r in _extras_gmail(usuario_id, token, carpeta, consulta, {h for _, h in marcar}, propio)]
    elif zernio_:
        todos = correos_leidos.aplicar(usuario_id, buzon, apps_correo_outlook._z_hilos(usuario_id, consulta))
        sin_leer = list(dict.fromkeys([r["id"] for r in todos if r.get("no_leido")] + visibles))
        marcar += [(h, h) for h in sin_leer]   # Zernio: la marca es del hilo entero
        cambiados |= set(sin_leer)
    elif not consulta:
        token_ol = outlook.token(usuario_id)
        ruta, filtro = _ruta_y_filtro(carpeta)
        crudos = microsoft._api("GET", ruta, token_ol, params={
            "$filter": filtro, "$select": "id,conversationId,isDraft", "$top": TOPE}).get("value") or []
        lleno = len(crudos) >= TOPE
        pares = [(integraciones.corto_de_hilo(usuario_id, m.get("conversationId") or m["id"]), m["id"])
                 for m in crudos if not m.get("isDraft")]
        guardadas = correos_leidos.marcas(usuario_id, buzon, [m for _, m in pares])
        marcar += pares
        en_proveedor += [m for _, m in pares]
        cambiados |= {h for h, m in pares if not _leido(guardadas.get(m))}
        extras = [r["id"] for r in _extras_graph(usuario_id, token_ol, carpeta, {h for h, _ in pares}, "")]
    else:   # Outlook en una busqueda: lo que la pantalla tiene sin leer, con sus correos
        for hilo, mensajes in _mensajes_de_hilos(usuario_id, buzon, visibles):
            marcar += [(hilo, m["id"]) for m in mensajes]
            en_proveedor += [m["id"] for m in mensajes if m.get("no_leido")]
    if not zernio_:   # lo que la persona dejo sin leer en Jarvis (el proveedor ya lo tiene leido)
        marcar += correos_leidos.filas_sin_leer(usuario_id, buzon, [*extras, *visibles])
        cambiados |= set(extras)
    marcar = list(dict.fromkeys(marcar))
    previas = correos_leidos.marcas(usuario_id, buzon, [m for _, m in marcar])
    antes = [(h, m, previas[m][0] if m in previas else None) for h, m in marcar]
    correos_leidos.marcar_pares(usuario_id, buzon, marcar, True)
    proveedor = correos_proveedor.mensajes(usuario_id, buzon, en_proveedor, True)
    clave = _guardar_deshacer(usuario_id, buzon, antes, proveedor["ids"])
    proveedor.pop("ids", None)
    return {"hilos": sorted(cambiados), "clave": clave, "proveedor": proveedor, "quedan": lleno}


def _guardar_deshacer(usuario_id: str, buzon: str, antes: list, en_proveedor: list[str]) -> str:
    clave = uuid.uuid4().hex
    ahora = time.time()
    with _candado_deshacer:
        for vieja in [c for c, d in _deshacer.items() if ahora - d["cuando"] > VIDA_DESHACER]:
            del _deshacer[vieja]
        _deshacer[clave] = {"usuario": usuario_id, "buzon": buzon, "antes": antes,
                            "proveedor": list(en_proveedor), "cuando": ahora}
    return clave


def deshacer_leer_todo(usuario_id: str, clave: str) -> dict:
    """Deja todo como estaba antes de «Marcar todo como leido»: las marcas de Jarvis y, lo que
    se paso a Gmail/Outlook, otra vez sin leer alla. Solo quien lo hizo, y por 15 minutos."""
    with _candado_deshacer:
        datos = _deshacer.get(clave or "")
        if not datos or datos["usuario"] != usuario_id or time.time() - datos["cuando"] > VIDA_DESHACER:
            raise LookupError("Ya no se puede deshacer.")
        del _deshacer[clave]
    correos_leidos.restaurar(usuario_id, datos["buzon"], datos["antes"])
    proveedor = correos_proveedor.mensajes(usuario_id, datos["buzon"], datos["proveedor"], False)
    proveedor.pop("ids", None)
    return {"hilos": sorted({h for h, _, _ in datos["antes"]}), "proveedor": proveedor}
