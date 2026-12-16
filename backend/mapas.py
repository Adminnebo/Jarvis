"""Donde queda un lugar y cuanto se tarda en llegar (recordatorios con lugar).

Un proveedor chico con dos funciones: `geocodificar(texto)` y `trayecto(origen, destino, modo)`.

- **google** (si hay JARVIS_MAPS_KEY): Geocoding API para la direccion y Routes API
  (computeRoutes, con trafico) para el tiempo. Es el unico con trafico documentado en
  Republica Dominicana. Cada llamada se anota en consumo a precio de lista (sin restar la
  capa gratis de Google), asi el margen se cobra siempre: «cualquier gasto se registra».
- **estimado** (sin clave, el de siempre): no busca direcciones en internet; solo entiende
  los lugares guardados (casa, oficina...) y coordenadas o enlaces de Google Maps. El tiempo
  es la distancia en linea recta x 1.6 a 22 km/h mas 8 minutos (calles de Santo Domingo con
  tapon): conservador a proposito, mejor salir antes que tarde.

Se elige con JARVIS_MAPAS_PROVEEDOR (google | estimado); vacio = google si hay clave.
La clave nunca se imprime ni se guarda en la base.

Terminos de Google: las coordenadas se pueden guardar hasta 30 dias (por eso el cache de
geocodigos vence a los 30 dias) y los tiempos no: el del trayecto vive solo en memoria y
unos minutos.
"""

import math
import os
import re
import threading
import time
from dataclasses import dataclass

import httpx

from . import consumo

MODELO_GEOCODIFICAR = "google-geocoding"
MODELO_RUTA = "google-routes-pro"
MODOS = ("carro", "moto", "caminando")
_MODO_GOOGLE = {"carro": "DRIVE", "moto": "TWO_WHEELER", "caminando": "WALK"}

# El estimado sin clave. Factor de calles sobre la linea recta, velocidad media puerta a
# puerta y un fijo por salir, parquear y caminar.
FACTOR_CALLES = 1.6
VELOCIDAD_KMH = {"carro": 22.0, "moto": 28.0, "caminando": 4.5}
FIJO_MIN = {"carro": 8, "moto": 5, "caminando": 0}

CACHE_TRAYECTO_S = 10 * 60


class ErrorMapas(Exception):
    """Algo que se le puede decir a la persona tal cual."""


@dataclass
class Punto:
    lat: float
    lon: float
    nombre: str = ""


@dataclass
class Trayecto:
    minutos: int
    metros: int | None
    fuente: str          # 'google' | 'estimado'
    con_trafico: bool = False


# --------------------------------------------------------------------------
# Coordenadas escritas a mano o en un enlace
# --------------------------------------------------------------------------

_PAR = r"(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)"


def coordenadas_en(texto: str) -> Punto | None:
    """'18.47, -69.93', un enlace de Google Maps con @lat,lon o ?q=lat,lon -> Punto."""
    texto = (texto or "").strip()
    if not texto:
        return None
    for patron in (r"@" + _PAR, r"[?&](?:q|query|ll|destination)=" + _PAR.replace(r"\s*,\s*", r"(?:,|%2C)"),
                   r"^" + _PAR + r"$", r"\b" + _PAR + r"\b"):
        m = re.search(patron, texto)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                return Punto(lat, lon)
    return None


def distancia_m(a: Punto, b: Punto) -> float:
    """Linea recta (haversine), en metros."""
    r = 6371000.0
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def estimar(origen: Punto, destino: Punto, modo: str = "carro") -> Trayecto:
    modo = modo if modo in MODOS else "carro"
    metros = distancia_m(origen, destino) * FACTOR_CALLES
    minutos = metros / 1000 / VELOCIDAD_KMH[modo] * 60 + FIJO_MIN[modo]
    return Trayecto(max(1, math.ceil(minutos)), int(metros), "estimado")


# --------------------------------------------------------------------------
# Proveedores
# --------------------------------------------------------------------------

def _clave() -> str:
    return os.getenv("JARVIS_MAPS_KEY", "").strip()


def proveedor() -> str:
    elegido = os.getenv("JARVIS_MAPAS_PROVEEDOR", "").strip().lower()
    if elegido == "estimado":
        return "estimado"
    if elegido in ("", "google") and _clave():
        return "google"
    return "estimado"


def describir() -> dict:
    """Para la pantalla de ajustes: con que se calcula (sin la clave, claro)."""
    p = proveedor()
    return {"proveedor": p, "busca_direcciones": p == "google", "con_trafico": p == "google"}


def _http() -> httpx.Client:
    return httpx.Client(timeout=15)


def _anotar(modelo: str, usuario, dispositivo: str) -> None:
    consumo.registrar_unidades("mapas", modelo, 1, usuario=usuario, dispositivo=dispositivo)


def _google_geocodificar(texto: str, cerca: Punto | None, usuario, dispositivo: str) -> Punto | None:
    params = {"address": texto, "region": "do", "language": "es", "key": _clave()}
    if cerca is not None:
        # Sesgo suave hacia donde esta la persona (~40 km), sin excluir el resto.
        d = 0.35
        params["bounds"] = f"{cerca.lat - d},{cerca.lon - d}|{cerca.lat + d},{cerca.lon + d}"
    try:
        with _http() as http:
            r = http.get("https://maps.googleapis.com/maps/api/geocode/json", params=params)
    except httpx.HTTPError:
        # Sin el error de httpx: lleva la URL, y en la URL va la clave.
        raise ErrorMapas("El buscador de direcciones no respondio (sin conexion).") from None
    _anotar(MODELO_GEOCODIFICAR, usuario, dispositivo)
    datos = r.json() if r.status_code == 200 else {}
    estado = datos.get("status")
    if estado == "ZERO_RESULTS":
        return None
    if estado != "OK":
        # Sin el texto del error de Google: puede repetir partes de la peticion.
        raise ErrorMapas(f"El buscador de direcciones no respondio ({estado or r.status_code}).")
    primero = datos["results"][0]
    lugar = primero["geometry"]["location"]
    return Punto(float(lugar["lat"]), float(lugar["lng"]), primero.get("formatted_address") or texto)


def _segundos(texto: str) -> int:
    m = re.match(r"^(\d+(?:\.\d+)?)s$", str(texto or ""))
    return int(float(m.group(1))) if m else 0


def _google_trayecto(origen: Punto, destino: Punto, modo: str, usuario, dispositivo: str) -> Trayecto:
    modo_g = _MODO_GOOGLE.get(modo, "DRIVE")
    cuerpo = {
        "origin": {"location": {"latLng": {"latitude": origen.lat, "longitude": origen.lon}}},
        "destination": {"location": {"latLng": {"latitude": destino.lat, "longitude": destino.lon}}},
        "travelMode": modo_g,
        "languageCode": "es",
    }
    con_trafico = modo_g in ("DRIVE", "TWO_WHEELER")
    if con_trafico:
        cuerpo["routingPreference"] = "TRAFFIC_AWARE"
    try:
        with _http() as http:
            r = http.post("https://routes.googleapis.com/directions/v2:computeRoutes", json=cuerpo, headers={
                "X-Goog-Api-Key": _clave(), "X-Goog-FieldMask": "routes.duration,routes.distanceMeters"})
    except httpx.HTTPError:
        raise ErrorMapas("El calculo de la ruta no respondio (sin conexion).") from None
    # Con trafico es el SKU Pro; sin trafico seria Essentials, pero se anota al precio mayor.
    _anotar(MODELO_RUTA, usuario, dispositivo)
    if r.status_code != 200:
        raise ErrorMapas(f"El calculo de la ruta no respondio ({r.status_code}).")
    rutas = (r.json() or {}).get("routes") or []
    if not rutas:
        raise ErrorMapas("No hay ruta entre esos dos puntos.")
    segundos = _segundos(rutas[0].get("duration"))
    return Trayecto(max(1, math.ceil(segundos / 60)), rutas[0].get("distanceMeters"), "google", con_trafico)


# --------------------------------------------------------------------------
# Lo que usan los recordatorios
# --------------------------------------------------------------------------

_cache: dict[tuple, tuple[float, Trayecto]] = {}
_candado = threading.Lock()


def geocodificar(texto: str, cerca: Punto | None = None, usuario=None,
                 dispositivo: str = "recordatorios") -> Punto | None:
    """El lugar escrito -> Punto, o None si no se sabe donde queda (sin proveedor o sin
    resultados). Las coordenadas o un enlace de Maps se entienden sin proveedor y gratis."""
    directo = coordenadas_en(texto)
    if directo is not None:
        directo.nombre = texto.strip()[:120]
        return directo
    if proveedor() == "google" and (texto or "").strip():
        return _google_geocodificar(texto.strip()[:200], cerca, usuario, dispositivo)
    return None


def _clave_cache(origen: Punto, destino: Punto, modo: str) -> tuple:
    # ~110 m de rejilla: moverse una cuadra no vuelve a pagar la ruta.
    return (round(origen.lat, 3), round(origen.lon, 3), round(destino.lat, 4), round(destino.lon, 4), modo)


def trayecto(origen: Punto, destino: Punto, modo: str = "carro", usuario=None,
             dispositivo: str = "recordatorios", pagar: bool = True) -> Trayecto:
    """Cuanto se tarda. Con pagar=False (o sin proveedor) es el estimado gratis.
    Si el proveedor falla, tambien el estimado: un recordatorio no se pierde por la red."""
    modo = modo if modo in MODOS else "carro"
    if not pagar or proveedor() != "google":
        return estimar(origen, destino, modo)
    clave = _clave_cache(origen, destino, modo)
    with _candado:
        guardado = _cache.get(clave)
        if guardado and time.time() - guardado[0] < CACHE_TRAYECTO_S:
            return guardado[1]
    try:
        resultado = _google_trayecto(origen, destino, modo, usuario, dispositivo)
    except (ErrorMapas, httpx.HTTPError, ValueError, KeyError):
        return estimar(origen, destino, modo)
    with _candado:
        _cache[clave] = (time.time(), resultado)
        if len(_cache) > 500:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:250]:
                _cache.pop(k, None)
    return resultado


def olvidar_cache() -> None:
    with _candado:
        _cache.clear()
