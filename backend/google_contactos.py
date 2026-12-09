"""Contactos de Google de cada persona (People API), con el token de su conexion de Google.

Solo lectura: sus contactos (gmail.CONTACTOS) y, si dio el permiso, los "otros contactos"
que Google guarda solo con la gente a la que le escribio (gmail.OTROS_CONTACTOS). Sirven
para que Jarvis encuentre el telefono o el correo de alguien por su nombre y para
autocompletar el "Para" del correo.

No se guardan en la base: se piden a Google y quedan en memoria VIGENCIA segundos.
Ver gmail.PARTES para lo que se muestra en Integraciones.
"""

import re
import threading
import time

import httpx

from . import gmail, integraciones, parecidos

URL = "https://people.googleapis.com/v1"
CAMPOS = "names,emailAddresses,phoneNumbers"
VIGENCIA = 15 * 60
MAX_PAGINAS = 10          # de 1000: hasta 10.000 contactos y otros 10.000 "otros"
_cliente = httpx.Client(timeout=30)
_candado = threading.Lock()
_cache: dict[str, tuple[float, list[dict]]] = {}   # usuario_id -> (caduca, contactos)


class ErrorContactos(Exception):
    """Algo que se le puede decir a la persona tal cual."""

    def __init__(self, mensaje: str, sin_permiso: bool = False, apagado: bool = False):
        super().__init__(mensaje)
        self.sin_permiso = sin_permiso
        self.apagado = apagado


SIN_GOOGLE = "No tienes Google conectado: conectalo en Integraciones para usar tus contactos."
SIN_PERMISO = ("Jarvis todavia no puede ver tus contactos de Google: en Integraciones, tarjeta "
               "Google, toca Agregar permisos y marca la casilla de los contactos.")
APAGADO = ("Los contactos de Google todavia no estan activados en Jarvis (falta encender la "
           "People API en Google Cloud). Avisale a Nebo.")


def _http() -> httpx.Client:
    return _cliente   # las pruebas lo reemplazan por uno con MockTransport


def _api(ruta: str, token: str, params: dict) -> dict:
    try:
        r = _http().get(URL + ruta, headers={"authorization": f"Bearer {token}"}, params=params)
    except httpx.HTTPError as error:
        raise ErrorContactos(f"No se pudo hablar con Google Contactos: {error}") from error
    if r.status_code < 400:
        return r.json() if r.content else {}
    try:
        error = r.json().get("error") or {}
    except ValueError:
        error = {}
    razones = {d.get("reason") for d in error.get("details") or [] if isinstance(d, dict)}
    razones |= {e.get("reason") for e in error.get("errors") or [] if isinstance(e, dict)}
    if r.status_code == 403 and ("SERVICE_DISABLED" in razones or "accessNotConfigured" in razones):
        raise ErrorContactos(APAGADO, apagado=True)
    if r.status_code == 403:
        raise ErrorContactos(SIN_PERMISO, sin_permiso=True)
    if r.status_code == 401:
        raise ErrorContactos("Google retiro el acceso: vuelve a conectar Google en Integraciones.")
    raise ErrorContactos(f"Google Contactos respondio {r.status_code}.")


def _contacto(p: dict, otro: bool) -> dict | None:
    nombre = next((n.get("displayName") for n in p.get("names") or [] if n.get("displayName")), "")
    correos = [c["value"].strip() for c in p.get("emailAddresses") or [] if c.get("value")]
    telefonos = [(t.get("canonicalForm") or t.get("value") or "").strip() for t in p.get("phoneNumbers") or []]
    telefonos = [t for t in telefonos if t]
    if not (nombre or correos or telefonos):
        return None
    return {"nombre": nombre, "correos": correos, "telefonos": telefonos, "otro": otro}


def _todas(ruta: str, token: str, params: dict, clave: str, otro: bool) -> list[dict]:
    salida, pagina = [], None
    for _ in range(MAX_PAGINAS):
        datos = _api(ruta, token, {**params, **({"pageToken": pagina} if pagina else {})})
        salida.extend(c for c in (_contacto(p, otro) for p in datos.get(clave) or []) if c)
        pagina = datos.get("nextPageToken")
        if not pagina:
            break
    return salida


def descargar(token: str, con_otros: bool) -> list[dict]:
    """Sus contactos y, si con_otros, los "otros contactos" (sin repetir correos)."""
    propios = _todas("/people/me/connections", token,
                     {"personFields": CAMPOS, "pageSize": 1000, "sortOrder": "FIRST_NAME_ASCENDING"},
                     "connections", otro=False)
    if not con_otros:
        return propios
    vistos = {c.lower() for p in propios for c in p["correos"]}
    otros = []
    for o in _todas("/otherContacts", token, {"readMask": CAMPOS, "pageSize": 1000}, "otherContacts", otro=True):
        o["correos"] = [c for c in o["correos"] if c.lower() not in vistos]
        if o["correos"] or o["telefonos"]:
            vistos.update(c.lower() for c in o["correos"])
            otros.append(o)
    return propios + otros


def de(usuario_id: str) -> list[dict]:
    """Los contactos de Google de la persona (de la memoria si son recientes)."""
    ahora = time.time()
    with _candado:
        guardado = _cache.get(usuario_id)
    if guardado and guardado[0] > ahora:
        return guardado[1]
    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        raise ErrorContactos(SIN_GOOGLE)
    try:
        token = gmail.token_de_acceso(conexion["token"])
        dados = gmail.permisos(conexion["token"])
    except gmail.ErrorGmail as error:
        raise ErrorContactos(str(error)) from error
    if gmail.CONTACTOS not in dados:
        raise ErrorContactos(SIN_PERMISO, sin_permiso=True)
    contactos = descargar(token, con_otros=gmail.OTROS_CONTACTOS in dados)
    with _candado:
        _cache[usuario_id] = (ahora + VIGENCIA, contactos)
    return contactos


def olvidar(usuario_id: str) -> None:
    with _candado:
        _cache.pop(usuario_id, None)


def _digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto or "")


def coinciden(contactos: list[dict], texto: str, limite: int = 8) -> list[dict]:
    """Por nombre (tal cual y, si no hay nada, como suena), por correo o por numero.

    Primero los contactos propios, despues los "otros"."""
    texto = (texto or "").strip()
    if not texto:
        return []
    digitos = _digitos(texto)
    plano = parecidos.plano(texto)

    def directo(c: dict) -> bool:
        if c["nombre"] and parecidos.coincide(texto, c["nombre"]):
            return True
        if any(plano in parecidos.plano(correo) for correo in c["correos"]):
            return True
        return len(digitos) >= 4 and any(digitos in _digitos(t) for t in c["telefonos"])

    hallados = [c for c in contactos if directo(c)]
    if not hallados and parecidos.tiene_letras(texto):
        hallados = [c for c in contactos if c["nombre"] and parecidos.parecido(texto, c["nombre"])]
    hallados.sort(key=lambda c: c["otro"])
    return hallados[:limite]


def buscar(usuario_id: str, texto: str, limite: int = 8) -> list[dict]:
    return coinciden(de(usuario_id), texto, limite)


def para_el_correo(usuario_id: str, texto: str, limite: int = 8) -> list[dict]:
    """[{nombre, correo}] para autocompletar el Para: los que tienen correo y coinciden."""
    salida = []
    for c in coinciden([c for c in de(usuario_id) if c["correos"]], texto, limite * 2):
        for correo in c["correos"]:
            salida.append({"nombre": c["nombre"], "correo": correo})
    return salida[:limite]
