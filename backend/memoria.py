"""Memoria persistente de Jarvis.

Dos cosas viven aqui:
  - hechos: cosas que Jarvis debe recordar para siempre (guardadas en JSON)
  - conversacion: el historial de mensajes de la sesion actual

Se guarda en archivos planos a proposito: es facil de inspeccionar, de
respaldar y de editar a mano cuando Jarvis recuerde algo mal.
"""

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path

from . import rutas

def ARCHIVO_HECHOS(id_usuario: str) -> Path:
    return rutas.archivo(f"hechos-{id_usuario}.json")


def ARCHIVO_CONVERSACION(id_usuario: str) -> Path:
    return rutas.archivo(f"conversacion-{id_usuario}.json")


def _leer(archivo: Path, por_defecto):
    if not archivo.exists():
        return por_defecto
    try:
        return json.loads(archivo.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return por_defecto


def _escribir(archivo: Path, datos):
    archivo.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# --------------------------------------------------------------------------
# Hechos
# --------------------------------------------------------------------------

def todos_los_hechos(id_usuario: str) -> list[dict]:
    return _leer(ARCHIVO_HECHOS(id_usuario), [])


def recordar(id_usuario: str, contenido: str, categoria: str = "general") -> dict:
    """Guarda un hecho nuevo. Si ya existe uno casi identico, no lo duplica."""
    hechos = todos_los_hechos(id_usuario)

    normalizado = contenido.strip().lower()
    for hecho in hechos:
        if hecho["contenido"].strip().lower() == normalizado:
            return hecho

    hecho = {
        "id": uuid.uuid4().hex[:8],
        "contenido": contenido.strip(),
        "categoria": categoria,
        "creado": datetime.now().isoformat(timespec="seconds"),
    }
    hechos.append(hecho)
    _escribir(ARCHIVO_HECHOS(id_usuario), hechos)
    return hecho


def olvidar(id_usuario: str, id_hecho: str) -> bool:
    hechos = todos_los_hechos(id_usuario)
    quedan = [h for h in hechos if h["id"] != id_hecho]
    if len(quedan) == len(hechos):
        return False
    _escribir(ARCHIVO_HECHOS(id_usuario), quedan)
    return True


def buscar(id_usuario: str, consulta: str, limite: int = 10) -> list[dict]:
    """Busqueda por palabras. Suficiente para cientos de hechos.

    Si algun dia esto crece a miles, aqui es donde entra un embedding.
    """
    palabras = [p for p in consulta.lower().split() if len(p) > 2]
    if not palabras:
        return todos_los_hechos(id_usuario)[:limite]

    puntuados = []
    for hecho in todos_los_hechos(id_usuario):
        texto = f"{hecho['contenido']} {hecho['categoria']}".lower()
        puntos = sum(1 for p in palabras if p in texto)
        if puntos:
            puntuados.append((puntos, hecho))

    puntuados.sort(key=lambda par: par[0], reverse=True)
    return [hecho for _, hecho in puntuados[:limite]]


def resumen_para_prompt(id_usuario: str, maximo: int = 60) -> str:
    """Los hechos formateados para inyectarlos en el system prompt."""
    hechos = todos_los_hechos(id_usuario)[-maximo:]
    if not hechos:
        return "(Todavia no recuerdas nada sobre el usuario.)"

    por_categoria: dict[str, list[str]] = {}
    for hecho in hechos:
        por_categoria.setdefault(hecho["categoria"], []).append(hecho["contenido"])

    lineas = []
    for categoria, contenidos in por_categoria.items():
        lineas.append(f"[{categoria}]")
        lineas.extend(f"  - {c}" for c in contenidos)
    return "\n".join(lineas)


# --------------------------------------------------------------------------
# Conversacion
# --------------------------------------------------------------------------

def cargar_conversacion(id_usuario: str) -> list[dict]:
    return _leer(ARCHIVO_CONVERSACION(id_usuario), [])


_guardando = threading.RLock()
MAX_AVISOS = 8   # avisos que quedan en la conversacion: los ultimos


def ultimos(mensajes: list[dict], cuantos: int, avisos: int) -> list[dict]:
    """Los ultimos `cuantos` mensajes y, entre ellos, hasta `avisos` avisos (agregar_aviso). Se cuentan
    aparte: un dia con muchos avisos no puede sacar de la conversacion lo que se venia hablando."""
    salida = []
    for m in reversed(mensajes):
        if m.get("aviso"):
            if avisos <= 0:
                continue
            avisos -= 1
        elif cuantos <= 0:
            break
        else:
            cuantos -= 1
        salida.append(m)
    return salida[::-1]


def guardar_conversacion(id_usuario: str, mensajes: list[dict], maximo: int = 40) -> None:
    """Guarda solo los ultimos mensajes para que el archivo no crezca sin fin."""
    with _guardando:
        # Un aviso que llego mientras Jarvis contestaba no esta en `mensajes`: que no se pierda.
        ya = {m["aviso"]["id"] for m in mensajes if m.get("aviso")}
        llegaron = [m for m in cargar_conversacion(id_usuario) if m.get("aviso") and m["aviso"]["id"] not in ya]
        _escribir(ARCHIVO_CONVERSACION(id_usuario), ultimos(mensajes + llegaron, maximo, MAX_AVISOS))


def agregar_aviso(id_usuario: str, texto: str, aviso: dict) -> None:
    """Un aviso importante queda en la conversacion, como algo que Jarvis conto: se puede seguir hablando de el.
    aviso: {id, sobre}, con `sobre` para que el modelo sepa de que correo o chat es (chat_archivos)."""
    with _guardando:
        guardar_conversacion(id_usuario, [*cargar_conversacion(id_usuario),
                                          {"role": "assistant", "content": texto, "aviso": aviso}])


def borrar_conversacion(id_usuario: str) -> None:
    _escribir(ARCHIVO_CONVERSACION(id_usuario), [])


# --------------------------------------------------------------------------
# Migracion
# --------------------------------------------------------------------------

def migrar_archivos_sueltos(id_admin: str) -> None:
    """Adjudica al admin la memoria de cuando habia un solo usuario.

    Se ejecuta al arrancar. Es idempotente: si el admin ya tiene su archivo,
    no toca nada, porque lo suyo es mas nuevo que lo que hubiera suelto.

    Los archivos viejos no se borran: quedan como respaldo frio por si algo
    salio mal.
    """
    for viejo, nuevo in (
        (rutas.archivo("hechos.json"), ARCHIVO_HECHOS(id_admin)),
        (rutas.archivo("conversacion.json"), ARCHIVO_CONVERSACION(id_admin)),
    ):
        if not viejo.exists() or nuevo.exists():
            continue
        nuevo.write_text(viejo.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"  Memoria migrada: {viejo.name} -> {nuevo.name}")
