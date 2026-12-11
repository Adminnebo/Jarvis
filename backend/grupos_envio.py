"""Grupos guardados para mandar el master plan de la presentacion (Plan 2027 de JH) de una vez.

Un grupo es un nombre y sus destinos (correos y, si algun dia hace falta, WhatsApp). Vive en la
tabla grupos_envio de jarvis.db y se edita desde la pantalla de envio de «Impacto en la meta»
(/api/presentacion/grupos): son datos de negocio, no van en el codigo. Los comparte todo el que
presenta desde el panel de JH: Lucas y Ed ven y editan los mismos.

«Equipo de JH» llega sembrado por basedatos (_SIEMBRAS) la primera vez que se abre la base:
despues se edita en pantalla como cualquier otro, y si alguien lo borra no vuelve.

Por voz, enviar_master_plan_a_grupo manda sin preparar ni confirmar, pero no de una: Jarvis dice
a quien va y la pagina cuenta 10 segundos con Cancelar (envio_plan). El nombre del grupo se
reconoce suelto («al equipo», «a la gente de JH», «el equipo jota hache») y, con `nombrados`, se
comprueba contra lo que la persona dijo de verdad.
"""

import json
import re
import time
import unicodedata
import uuid

from . import basedatos

MAX_GRUPOS = 20
MAX_NOMBRE = 60

# Palabras que no distinguen un grupo de otro: «al equipo de JH» y «a la gente de JH» son el mismo.
VACIAS = {"a", "al", "el", "la", "los", "las", "de", "del", "da", "para", "por", "con", "y", "e", "mi", "mis",
          "nuestro", "nuestra", "nuestros", "todo", "toda", "todos", "todas", "ese", "esa", "este", "esta"}
GENERICAS = {"equipo", "equipos", "gente", "grupo", "grupos", "lista", "personas", "team", "muchachos", "chicos"}


class GrupoInvalido(ValueError):
    """Datos que no sirven (400)."""


# --------------------------------------------------------------------------
# Guardar y leer
# --------------------------------------------------------------------------

def _de_fila(fila) -> dict:
    correos = json.loads(fila["correos"] or "[]")
    whatsapp = json.loads(fila["whatsapp"] or "[]")
    return {"id": fila["id"], "nombre": fila["nombre"], "correos": correos, "whatsapp": whatsapp,
            "actualizado": fila["actualizado"]}


def listar() -> list[dict]:
    with basedatos.conexion() as con:
        filas = con.execute("SELECT * FROM grupos_envio ORDER BY creado, nombre").fetchall()
    return [_de_fila(f) for f in filas]


def uno(grupo_id: str) -> dict | None:
    with basedatos.conexion() as con:
        fila = con.execute("SELECT * FROM grupos_envio WHERE id = ?", (str(grupo_id or ""),)).fetchone()
    return _de_fila(fila) if fila else None


def _nombre(valor) -> str:
    nombre = " ".join(str(valor or "").split())[:MAX_NOMBRE].strip()
    if not nombre:
        raise GrupoInvalido("Ponle un nombre al grupo.")
    return nombre


def _destinos(datos: dict) -> tuple[list[str], list[str]]:
    from . import envio_plan

    correos, numeros = datos.get("correos") or [], datos.get("whatsapp") or []
    if not isinstance(correos, list) or not isinstance(numeros, list):
        raise GrupoInvalido("«correos» y «whatsapp» tienen que ser listas.")
    limpios, jids = [], []
    try:
        for c in correos:
            if str(c or "").strip():
                correo = envio_plan.correo_valido(c).lower()
                if correo not in limpios:
                    limpios.append(correo)
        for n in numeros:
            if str(n or "").strip():
                jid = envio_plan.jid_de(n)
                if jid not in jids:
                    jids.append(jid)
    except envio_plan.EnvioInvalido as error:
        raise GrupoInvalido(str(error)) from error
    if len(limpios) + len(jids) > envio_plan.MAX_DESTINOS:
        raise GrupoInvalido(f"Un grupo lleva como mucho {envio_plan.MAX_DESTINOS} destinos "
                            "(es lo que sale en un envio).")
    return limpios, jids


def guardar(datos, usuario_id: str = "") -> dict:
    """Crea (sin id) o reemplaza (con id) un grupo. Lanza GrupoInvalido."""
    if not isinstance(datos, dict):
        raise GrupoInvalido("Los datos tienen que ser un objeto.")
    nombre = _nombre(datos.get("nombre"))
    correos, jids = _destinos(datos)
    grupo_id = str(datos.get("id") or "").strip()
    ahora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with basedatos.conexion() as con:
        filas = con.execute("SELECT id, nombre FROM grupos_envio").fetchall()
        if grupo_id and not any(f["id"] == grupo_id for f in filas):
            raise GrupoInvalido("Ese grupo ya no existe (alguien lo borro). Recarga la lista.")
        if any(f["id"] != grupo_id and normal(f["nombre"]) == normal(nombre) for f in filas):
            raise GrupoInvalido(f"Ya hay un grupo «{nombre}».")
        if not grupo_id:
            if len(filas) >= MAX_GRUPOS:
                raise GrupoInvalido(f"Como mucho {MAX_GRUPOS} grupos.")
            grupo_id = uuid.uuid4().hex[:12]
            con.execute("INSERT INTO grupos_envio (id, nombre, correos, whatsapp, creado, actualizado, actualizado_por) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (grupo_id, nombre, json.dumps(correos), json.dumps(jids), ahora, ahora, usuario_id or None))
        else:
            con.execute("UPDATE grupos_envio SET nombre = ?, correos = ?, whatsapp = ?, actualizado = ?, "
                        "actualizado_por = ? WHERE id = ?",
                        (nombre, json.dumps(correos), json.dumps(jids), ahora, usuario_id or None, grupo_id))
    print(f"[presentacion] grupo de envio «{nombre}» guardado por {usuario_id or '?'}: "
          f"{len(correos)} correos, {len(jids)} WhatsApp")
    return uno(grupo_id)


def borrar(grupo_id: str, usuario_id: str = "") -> bool:
    with basedatos.conexion() as con:
        borrados = con.execute("DELETE FROM grupos_envio WHERE id = ?", (str(grupo_id or ""),)).rowcount
    if borrados:
        print(f"[presentacion] grupo de envio {grupo_id} borrado por {usuario_id or '?'}")
    return bool(borrados)


# --------------------------------------------------------------------------
# Reconocer el grupo dicho en voz alta
# --------------------------------------------------------------------------

def normal(texto) -> str:
    """Sin tildes, mayusculas ni signos; «jota hache», «J H» y «jotache» quedan como «jh»."""
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())
    t = re.sub(r"\bjota\s*h?ache\b|\bjotache\b", "jh", t)
    t = re.sub(r"\bj\s+h\b", "jh", t)
    return t


def _palabras(texto) -> list[str]:
    return [p for p in normal(texto).split() if p not in VACIAS]


def _propias(palabras: list[str]) -> set[str]:
    return {p for p in palabras if p not in GENERICAS}


def _igual(a: str, b: str) -> bool:
    return a == b or a.rstrip("s") == b.rstrip("s") or (min(len(a), len(b)) >= 5 and (a.startswith(b) or b.startswith(a)))


def buscar(texto: str, grupos: list[dict] | None = None) -> tuple[dict | None, list[dict]]:
    """(el grupo, []) si se reconoce; (None, los que empatan) si hay duda; (None, []) si no hay ninguno.

    «al equipo» sin mas, con un solo grupo guardado, es ese; con varios, el que lleve esa palabra
    en el nombre si es uno solo."""
    grupos = listar() if grupos is None else grupos
    if not grupos:
        return None, []
    pedido = normal(texto)
    exactos = [g for g in grupos if normal(g["nombre"]) == pedido]
    if len(exactos) == 1:
        return exactos[0], []
    palabras = _palabras(texto)
    propias = _propias(palabras)
    if not propias:
        # Solo dijeron «al equipo», «a la gente», «al grupo».
        if len(grupos) == 1:
            return grupos[0], []
        dichas = set(palabras)
        con_esa = [g for g in grupos if dichas & set(_palabras(g["nombre"]))] if dichas else []
        if len(con_esa) == 1:
            return con_esa[0], []
        return None, con_esa or grupos
    puntos = []
    for g in grupos:
        del_grupo = _propias(_palabras(g["nombre"])) or set(_palabras(g["nombre"]))
        n = sum(1 for p in propias if any(_igual(p, q) for q in del_grupo))
        puntos.append((n, g))
    mejor = max(n for n, _ in puntos)
    if not mejor:
        return None, []
    empatados = [g for n, g in puntos if n == mejor]
    if len(empatados) == 1:
        return empatados[0], []
    return None, empatados


def _suena_igual(a: str, b: str) -> bool:
    """Como _igual, y para palabras de 4 letras o mas, como suenan («Nevo» es «Nebo»)."""
    from . import parecidos

    return _igual(a, b) or (min(len(a), len(b)) >= 4 and parecidos.fonetico(a) == parecidos.fonetico(b))


def nombrados(texto: str, grupos: list[dict] | None = None) -> list[dict]:
    """Los grupos que nombra una frase entera («manda el master plan al equipo de Nebo» -> Equipo de Nebo):
    los que tienen todas sus palabras propias en ella. Un grupo sin palabras propias («Equipo») cuenta
    con su nombre entero. Sirve para comprobar que el grupo que eligio Jarvis es el que se dijo."""
    grupos = listar() if grupos is None else grupos
    dichas = set(_palabras(texto))
    salida = []
    for g in grupos:
        suyas = _propias(_palabras(g["nombre"])) or set(_palabras(g["nombre"]))
        if suyas and all(any(_suena_igual(p, d) for d in dichas) for p in suyas):
            salida.append(g)
    return salida


def en_texto(grupos: list[dict]) -> str:
    """«Equipo de JH (6 correos), Gerencia (2 correos y 1 WhatsApp)» para las instrucciones de Jarvis."""
    return ", ".join(f"{g['nombre']} ({cuantos(g)})" for g in grupos)


def cuantos(g: dict) -> str:
    partes = []
    if g["correos"]:
        partes.append(f"{len(g['correos'])} correo{'s' if len(g['correos']) != 1 else ''}")
    if g["whatsapp"]:
        partes.append(f"{len(g['whatsapp'])} WhatsApp")
    return " y ".join(partes) or "vacio"
