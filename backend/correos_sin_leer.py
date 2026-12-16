"""Lo que habla con Gmail y Outlook para el leido/no leido de Jarvis (correos_leidos.py):
cuantos hay sin leer en Recibidos, la lista «No leidos», marcar hilos por su id y
«Marcar todo como leido».

Aqui todo es de lectura en el proveedor: no se cambia nada en Gmail ni en Outlook. Lo
que la pestaña ya hacia con el permiso de ordenar (abrir o marcar un hilo cambia
tambien la marca en Gmail/Outlook) sigue en rutas_apps_correo.py, como antes.

Los ids de hilo son los de la pestaña Correo: el threadId de Gmail, el id corto de
Outlook (integraciones.corto_de_hilo) o el de Zernio.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from . import apps_correo, apps_correo_outlook, correos_leidos, gmail, integraciones, microsoft, outlook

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
    if buzon == "gmail":
        token, _ = _gmail(usuario_id, token)
        buscar = lambda h: _mensajes_gmail(token, h)  # noqa: E731
    else:
        token_ol = outlook.token(usuario_id)
        buscar = lambda h: _mensajes_graph(usuario_id, token_ol, h)  # noqa: E731
    with ThreadPoolExecutor(max_workers=EN_PARALELO) as grupo:
        listas = list(grupo.map(buscar, hilos))
    pares = []
    for hilo, mensajes in zip(hilos, listas):
        if not mensajes:
            continue
        pares += [(hilo, m["id"]) for m in mensajes]
    correos_leidos.marcar_pares(usuario_id, buzon, pares, leido)
    return len({h for h, _ in pares})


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
              token: str | None = None) -> list[str]:
    """Todo lo sin leer de esa carpeta (y esa pestaña o busqueda) queda leido en Jarvis.
    `visibles`: los hilos que la pantalla tiene sin leer (los que el proveedor no ve).
    Devuelve los hilos que cambiaron, para «Deshacer»."""
    visibles = [str(h) for h in visibles or [] if h][:200]
    hilos: set[str] = set()
    if buzon == "gmail":
        token, propio = _gmail(usuario_id, token)
        pares = gmail.mensajes_ids(token, [carpeta, "UNREAD"] if carpeta else ["UNREAD"], consulta, TOPE)
        guardadas = correos_leidos.marcas(usuario_id, "gmail", [m for m, _ in pares])
        nuevos = [(h, m) for m, h in pares if not _leido(guardadas.get(m))]
        correos_leidos.marcar_pares(usuario_id, "gmail", nuevos, True)
        hilos |= {h for h, _ in nuevos}
        extras = [r["id"] for r in _extras_gmail(usuario_id, token, carpeta, consulta, hilos, propio)]
    elif _zernio(usuario_id, buzon):
        todos = correos_leidos.aplicar(usuario_id, buzon, apps_correo_outlook._z_hilos(usuario_id, consulta))
        sin_leer = list(dict.fromkeys([r["id"] for r in todos if r.get("no_leido")] + visibles))
        correos_leidos.marcar_pares(usuario_id, buzon, [(h, h) for h in sin_leer], True)
        return sin_leer
    else:
        token_ol = outlook.token(usuario_id)
        extras = []
        if not consulta:
            ruta, filtro = _ruta_y_filtro(carpeta)
            crudos = microsoft._api("GET", ruta, token_ol, params={
                "$filter": filtro, "$select": "id,conversationId,isDraft", "$top": TOPE}).get("value") or []
            crudos = [m for m in crudos if not m.get("isDraft")]
            guardadas = correos_leidos.marcas(usuario_id, buzon, [m["id"] for m in crudos])
            nuevos = [(integraciones.corto_de_hilo(usuario_id, m.get("conversationId") or m["id"]), m["id"])
                      for m in crudos if not _leido(guardadas.get(m["id"]))]
            correos_leidos.marcar_pares(usuario_id, buzon, nuevos, True)
            hilos |= {h for h, _ in nuevos}
            extras = [r["id"] for r in _extras_graph(usuario_id, token_ol, carpeta, hilos, "")]
        else:   # en una busqueda: lo que la pantalla tiene sin leer
            marcar_hilos(usuario_id, buzon, visibles, True)
            hilos |= set(visibles)
    hilos |= set(extras)
    correos_leidos.leer_marcados(usuario_id, buzon, [*extras, *visibles])
    hilos |= {h for h in visibles}
    return sorted(hilos)
