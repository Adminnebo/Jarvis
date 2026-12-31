"""Aislamiento de las pruebas.

Cada prueba corre contra una carpeta de datos vacia y sin ninguna variable
JARVIS_ heredada de la maquina. Sin esto, la contrasena real del desarrollador
se colaria en las pruebas de acceso y los resultados cambiarian segun quien las
corra.
"""

import os

import pytest


@pytest.fixture(autouse=True)
def entorno_limpio(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    # Los avisos contados por Jarvis los prenden sus pruebas (test_avisos_ayuda): asi las demas no llaman al modelo
    # que los escribe y prueban de paso lo que ve quien aun no los tiene.
    monkeypatch.setenv("JARVIS_AVISOS_AYUDA_USUARIOS", "nadie")
    for nombre in list(os.environ):
        # JARVIS_CREDITOS sobre todo: con la configuracion real a mano, una
        # prueba podria descontar saldo de verdad en agentia.
        if nombre.startswith(("JARVIS_PASSWORD", "JARVIS_MARGEN", "JARVIS_ORGANIZACION",
                              "JARVIS_CREDITOS", "JARVIS_SOPORTE", "JARVIS_RELOJ",
                              "JARVIS_LENTES", "JARVIS_COSTOS", "JARVIS_PANELES",
                              "JARVIS_REACTIVACION", "JARVIS_VAPID", "JARVIS_TICKETS",
                              "JARVIS_MOVIL", "JARVIS_COTIZ_JH", "JARVIS_PIPELINE",
                              "JARVIS_ENVIO", "JARVIS_POWERBI")):
            monkeypatch.delenv(nombre, raising=False)
    for nombre in ("JARVIS_CLAVE_SECRETA", "JARVIS_USUARIO", "JARVIS_SUPERADMINS", "JARVIS_CLAVES_PROPIAS"):
        monkeypatch.delenv(nombre, raising=False)
    # Lo que claves_propias.py guarda en memoria (ultimo acceso, intentos, directorio).
    from backend import claves_propias
    claves_propias.olvidar_cache()
    claves_propias.limpiar_intentos()
    claves_propias.olvidar_sincronizacion()
    # Los contadores de correos sin leer guardados unos segundos (correos_sin_leer.py).
    from backend import correos_sin_leer
    correos_sin_leer._contadores.clear()
    return tmp_path
