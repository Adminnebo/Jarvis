"""Jarvis y el ERP de Nebo (la pestana «ERP» del portal de JH).

El ERP ya publica para agentes externos las mismas herramientas que usa su copiloto
(`/api/agentes/v1/herramientas`), con un token por empresa que fija el rol y queda en
la auditoria del ERP. Aqui no se copia ninguna regla del ERP: Jarvis pide el catalogo,
se lo pasa al modelo y le manda cada llamada tal cual. Si el ERP agrega una herramienta,
Jarvis la ve sola.

Lo unico que Jarvis decide por su cuenta (Ed, 2026-12-21):
- Consultar y armar BORRADORES de cotizacion, libre.
- Emitir una cotizacion siempre pasa por la confirmacion de la persona
  (`preparar_emision` -> `confirmar_emision`): nunca va directo.
- Lo que solo sirve dentro de la pantalla del ERP (`navegar_a`) no se ofrece.
- Solo para las personas de JARVIS_ERP_USUARIOS (Lucas, Jorge y Ed): a los demas ni se les
  ofrecen las herramientas ni se les explica el ERP, y si igual las llaman, no pasa nada.
"""

import json
import os
import threading
import time
from dataclasses import dataclass

import httpx

from . import confirmacion

URL_POR_DEFECTO = "https://erp.neboaiconsulting.com"
RUTA_API = "/api/agentes/v1"
VIGENCIA_CATALOGO = 600        # segundos: el catalogo casi no cambia
VIGENCIA_PENDIENTE = 600       # lo preparado para emitir vale 10 minutos
MAX_RESULTADO = 12000          # caracteres que vuelven al modelo

# Las que Jarvis no deja usar directo, con lo que debe hacer en su lugar.
CON_CONFIRMACION = {"emitir_cotizacion": "preparar_emision_erp"}
NO_SE_OFRECEN = {"navegar_a"}


def _env(nombre: str, por_defecto: str = "") -> str:
    return os.getenv(nombre, "").strip() or por_defecto


def url_base() -> str:
    return _env("JARVIS_ERP_URL", URL_POR_DEFECTO).rstrip("/")


def configurado() -> bool:
    return bool(_env("JARVIS_ERP_TOKEN"))


def usuarios() -> set[str]:
    """Los ids de Jarvis que pueden pedirle cosas del ERP (JARVIS_ERP_USUARIOS, separados por coma).

    Ed, 2026-12-21: solo Lucas, Jorge y Ed. Sin lista no entra nadie: el ERP tiene datos
    de la empresa y crea documentos, asi que por defecto queda cerrado.
    """
    return {u.strip().lower() for u in _env("JARVIS_ERP_USUARIOS").split(",") if u.strip()}


def permitido(usuario_id: str) -> bool:
    return configurado() and (usuario_id or "").strip().lower() in usuarios()


SIN_ACCESO = ("No tienes acceso al ERP desde Jarvis. Si lo necesitas, pideselo a Nebo. "
              "No lo intentes por otro camino.")
HERRAMIENTAS = ("consultar_erp", "preparar_emision_erp", "confirmar_emision_erp")


def _http() -> httpx.Client:
    return httpx.Client(base_url=url_base() + RUTA_API, timeout=30,
                        headers={"Authorization": f"Bearer {_env('JARVIS_ERP_TOKEN')}"})


class ErrorErp(Exception):
    """Un error que se le puede explicar al modelo tal cual."""


def _pedir(metodo: str, ruta: str, cuerpo: dict | None = None):
    try:
        with _http() as cliente:
            r = cliente.request(metodo, ruta, json=cuerpo)
    except httpx.HTTPError as error:
        raise ErrorErp(f"No pude hablar con el ERP ({type(error).__name__}). Dilo y prueba otra vez en un rato.")
    if r.status_code == 401:
        raise ErrorErp("El ERP no acepto la clave de Jarvis (token vencido o revocado). Avisale a Nebo.")
    try:
        datos = r.json()
    except ValueError:
        datos = {}
    if r.status_code >= 400:
        error = (datos or {}).get("error") or {}
        mensaje = error.get("mensaje") or error.get("message") or f"error {r.status_code}"
        raise ErrorErp(f"El ERP respondio: {mensaje}" + (f" ({error['codigo']})" if error.get("codigo") else ""))
    return datos


# --------------------------------------------------------------------------
# Catalogo
# --------------------------------------------------------------------------

_catalogo: dict = {"cuando": 0.0, "lista": []}
_candado = threading.Lock()


def catalogo(ahora: float | None = None) -> list[dict]:
    """Las herramientas que el token de Jarvis puede usar, sin las que no se ofrecen."""
    ahora = time.time() if ahora is None else ahora
    with _candado:
        if _catalogo["lista"] and ahora - _catalogo["cuando"] < VIGENCIA_CATALOGO:
            return _catalogo["lista"]
    try:
        lista = [h for h in _pedir("GET", "/herramientas") if h.get("nombre") not in NO_SE_OFRECEN]
    except ErrorErp:
        return _catalogo["lista"]          # el ultimo bueno, o vacio
    with _candado:
        _catalogo.update(cuando=ahora, lista=lista)
    return lista


def olvidar_catalogo() -> None:
    with _candado:
        _catalogo.update(cuando=0.0, lista=[])


def _argumentos(parametros: dict) -> str:
    propiedades = (parametros or {}).get("properties") or {}
    requeridos = set((parametros or {}).get("required") or [])
    partes = []
    for nombre, p in propiedades.items():
        tipo = p.get("type", "")
        if tipo == "array":
            sub = ((p.get("items") or {}).get("properties") or {})
            tipo = "lista de {" + ", ".join(sub) + "}"
        elif p.get("enum"):
            tipo = "|".join(p["enum"])
        desc = p.get("description", "")
        partes.append(f"{nombre}{'*' if nombre in requeridos else ''} ({tipo}{': ' + desc if desc else ''})")
    return "; ".join(partes) or "ninguno"


def catalogo_para_prompt() -> str:
    lineas = []
    for h in catalogo():
        nombre = h["nombre"]
        if nombre in CON_CONFIRMACION:
            lineas.append(f"- {nombre}: NO la llames con consultar_erp; usa `{CON_CONFIRMACION[nombre]}`.")
            continue
        lineas.append(f"- {nombre}: {h.get('descripcion', '')} Argumentos: {_argumentos(h.get('parametros'))}")
    return "\n".join(lineas) or "- (el ERP no respondio: di que por ahora no puedes consultarlo)"


# --------------------------------------------------------------------------
# Llamadas
# --------------------------------------------------------------------------

def _llamar(nombre: str, argumentos: dict):
    return (_pedir("POST", f"/herramientas/{nombre}", argumentos) or {}).get("resultado")


def _texto(resultado) -> str:
    texto = json.dumps(resultado, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(texto) > MAX_RESULTADO:
        texto = texto[:MAX_RESULTADO] + "… (recortado: pide menos o filtra mas)"
    return texto


def enlace_pantalla(ruta: str) -> str:
    """La direccion para abrir algo en el ERP (p. ej. /ventas/<id>)."""
    return url_base() + ruta if ruta else ""


def consultar(accion: str, argumentos_json: str = "{}", usuario: str = "") -> str:
    if not permitido(usuario):
        return SIN_ACCESO
    accion = (accion or "").strip()
    if accion in CON_CONFIRMACION:
        return f"Eso no va por consultar_erp: usa {CON_CONFIRMACION[accion]} (la persona confirma antes)."
    nombres = [h["nombre"] for h in catalogo()]
    if accion not in nombres:
        return ("No existe esa accion en el ERP para Jarvis. Las que hay: " + ", ".join(nombres)
                if nombres else "No pude leer el catalogo del ERP. Dilo y prueba otra vez en un rato.")
    try:
        argumentos = json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        return 'Los argumentos deben ser JSON, ej. {"texto": "cable 6"}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    try:
        resultado = _llamar(accion, argumentos)
    except ErrorErp as error:
        return str(error)
    texto = _texto(resultado)
    if isinstance(resultado, dict) and resultado.get("ruta"):
        texto += f"\nPara abrirlo en el ERP: {enlace_pantalla(resultado['ruta'])}"
    if accion in ("crear_cotizacion", "editar_borrador"):
        texto += ("\nQuedo en BORRADOR: no tiene numero ni se le puede mandar al cliente todavia. "
                  "Para emitirla usa preparar_emision_erp.")
    return texto


# --------------------------------------------------------------------------
# Emitir: siempre con el si de la persona
# --------------------------------------------------------------------------

@dataclass
class Pendiente:
    documento_id: str
    resumen: str
    creado: float


_pendientes: dict[str, Pendiente] = {}


def _resumen(d: dict) -> str:
    lineas = d.get("lineas") or []
    total = d.get("total")
    cliente = d.get("cliente") or "consumidor final"
    return f"la cotizacion para {cliente}, {len(lineas)} producto(s), total RD${total}"


def preparar_emision(usuario: str, documento: str) -> str:
    if not permitido(usuario):
        return SIN_ACCESO
    documento = (documento or "").strip()
    if not documento:
        return "Dime cual cotizacion (el documentoId del borrador)."
    try:
        d = _llamar("ver_documento", {"documentoId": documento}) or {}
    except ErrorErp as error:
        return str(error)
    if d.get("tipo") != "cotizacion":
        return "Ese documento no es una cotizacion: desde Jarvis solo se emiten cotizaciones."
    if d.get("estado") != "borrador":
        return f"Esa cotizacion ya esta emitida (numero {d.get('numero')}): no hace falta emitirla."
    _pendientes[usuario] = Pendiente(documento, _resumen(d), time.time())
    return (f"Lista para emitir {_resumen(d)}. Al emitirla recibe su numero y su vigencia y ya se le "
            "puede mandar al cliente." + confirmacion.al_preparar("confirmar_emision_erp"))


def pendiente_de(usuario: str, ahora: float | None = None) -> Pendiente | None:
    ahora = time.time() if ahora is None else ahora
    p = _pendientes.get(usuario)
    return p if p and ahora - p.creado <= VIGENCIA_PENDIENTE else None


def confirmar_emision(usuario: str) -> str:
    if not permitido(usuario):
        return SIN_ACCESO
    p = pendiente_de(usuario)
    _pendientes.pop(usuario, None)        # antes de emitir: un «si» repetido no emite dos veces
    if p is None:
        return "No hay ninguna cotizacion del ERP preparada para emitir (o ya pasaron 10 minutos). Preparala otra vez."
    try:
        d = _llamar("emitir_cotizacion", {"documentoId": p.documento_id}) or {}
    except ErrorErp as error:
        return str(error)
    texto = f"Emitida la cotizacion {d.get('numero')} para {d.get('cliente') or 'consumidor final'}, total RD${d.get('total')}."
    try:
        enlace = _llamar("enlace_documento", {"tipo": "documento", "id": p.documento_id}) or {}
        url = enlace.get("url") if isinstance(enlace, dict) else None
        if url:
            texto += f" Enlace para el cliente: {url}"
    except ErrorErp:
        pass
    return texto
