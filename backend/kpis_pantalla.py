"""Jarvis dentro de la seccion KPIs del portal de JH (portaljh/kpis/): ve la pagina y la maneja.

La pagina le cuenta a Jarvis lo que se ve (llega como «pantalla» con cada pregunta y en la voz):
la pagina abierta, sus filtros con el valor actual, y cada grafica con su tipo y sus datos.
Jarvis la maneja con ordenes (adjunto {"tipo": "pantalla", "orden": {...}}) que ejecuta la
misma pagina, con la sesion de quien mira: el portal sigue poniendo los permisos (una pagina que
la persona no tiene no se abre). Aqui solo se valida la forma de cada orden.
El contrato esta en el portal: jh-panel-completo, kpis/public/jarvis.js.
"""

import json

from . import paneles_jh

# accion -> argumentos obligatorios
ACCIONES = {
    "abrir": ("pagina",),
    "filtrar": ("filtro", "valor"),
    "fechas": ("desde", "hasta"),
    "quitar_filtros": (),
    "tipo_grafica": ("grafica", "tipo"),
    "tema": ("tema",),
    "accesos": (),
}
TIPOS = ("barras", "columnas", "puntos", "circulo", "apiladas", "tabla", "linea", "area", "avance", "anillos",
         "columnasapiladas", "cien", "combo", "mapa", "medidor")
# Como lo puede decir la persona -> el nombre del tipo.
ALIAS_TIPOS = {"columnasal100": "cien", "al100": "cien", "100": "cien", "mapadearbol": "mapa", "treemap": "mapa",
               "columnasylineas": "combo", "gauge": "medidor", "dona": "circulo", "anillo": "anillos"}
TEMAS = ("claro", "oscuro")
# «valor» puede traer muchas opciones juntas (hay 169 vendedores: unas 4.700 letras).
LARGO = {"valor": 8000}

FUERA = ("Esto solo sirve con la pestana «KPIs» del portal de JH abierta. Fuera de ahi, para cifras de "
         "Power BI usa consultar_powerbi.")


def en_la_pantalla(usuario: str) -> bool:
    actual = paneles_jh.activo(usuario)
    return bool(actual and actual.get("panel") == "kpis")


def _orden(orden: dict, texto: str):
    from .herramientas import ConAdjuntos   # importa este modulo: aqui adentro para no hacer un ciclo

    return ConAdjuntos(texto, [{"tipo": "pantalla", "orden": orden}])


def _texto(v) -> str:
    """El argumento como texto. Una lista (["Ana", "Luis"]) va como la entiende la pagina: «Ana | Luis»."""
    if isinstance(v, (list, tuple)):
        return " | ".join(str(x).strip() for x in v if str(x).strip())
    return str(v).strip()


def manejar(usuario: str, accion: str, argumentos_json: str = "{}"):
    if not en_la_pantalla(usuario):
        return FUERA
    accion = (accion or "").strip().lower()
    if accion not in ACCIONES:
        return "Esa accion no existe. Las que hay: " + ", ".join(ACCIONES) + "."
    try:
        argumentos = json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        return 'Los argumentos deben ser JSON, ej. {"filtro": "tienda", "valor": "La Vega"}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    faltan = [c for c in ACCIONES[accion] if _texto(argumentos.get(c, "")) == ""]
    if faltan:
        return f"Falta {', '.join(faltan)} para {accion}."
    orden = {"accion": accion, **{c: _texto(argumentos[c])[: LARGO.get(c, 120)] for c in ACCIONES[accion]}}
    if accion == "tipo_grafica":
        t = orden["tipo"].lower().replace("í", "i").replace("á", "a").replace(" ", "").replace("%", "")
        orden["tipo"] = ALIAS_TIPOS.get(t, t)
        if orden["tipo"] not in TIPOS:
            return "Ese tipo no existe. Los que hay: " + ", ".join(TIPOS) + " (cada grafica tiene los suyos)."
    if accion == "tema" and orden["tema"].lower() not in TEMAS:
        return "El tema es «claro» u «oscuro»."
    if accion == "tema":
        orden["tema"] = orden["tema"].lower()
    if accion == "fechas":
        for c in ("desde", "hasta"):
            v = orden[c]
            if len(v) != 10 or v[4] != "-" or v[7] != "-" or not (v[:4] + v[5:7] + v[8:]).isdigit():
                return f"«{c}» va como AAAA-MM-DD (ej. 2026-12-01)."
    return _orden(orden, "Hecho en la pagina de KPIs. Lo que paso de verdad (si encontro la opcion, si hubo un "
                         "error) llega con la pantalla nueva, en «Ultima orden»: miralo antes de decir que quedo.")


def instruccion(usuario_id: str = "") -> str:
    return """Estas sobre la seccion KPIs del portal de JH (pestana «KPIs»): las paginas del Power BI de JH con sus
graficas y filtros. Lo que se ve llega como «pantalla» (en la voz, como dato que reemplaza al anterior): la pagina
abierta, la lista de paginas, los filtros con su valor y sus opciones, y cada grafica con su tipo, los tipos que
admite y sus datos. Contesta con esas cifras exactas, como quien lo esta viendo, corto y directo; no leas tablas
enteras si no te lo piden. Antes de cada orden no digas nada ("la abro", "dame un momento"); despues, solo el
resultado en pocas palabras.
Manejas la pagina con `manejar_kpis`:
- abrir {pagina}: el id de la lista «Paginas» (ej. ventas_general, antiguedad) o su nombre.
- filtrar {filtro, valor}: un filtro de la lista «Filtros» por su id (ej. tienda, vendedor, periodo, agrupar,
  fecha, top, empresa, moneda) y el valor: una de sus opciones o parte del nombre ("La Vega", "sergio").
  Todos los filtros de lista aceptan VARIAS opciones en una sola llamada, separadas con | : "Ana Perez | Luis Gomez",
  meses "1 | 2 | 3", anos "2025 | 2026". "todos menos A | B" deja fuera esas. "todos" quita el filtro.
  La llamada reemplaza lo elegido: para agregar o quitar una, manda la lista completa como debe quedar.
  top (el ranking) es cualquier numero, no unos fijos: "3" muestra los tres primeros.
  Varios filtros = varias llamadas, en orden.
- fechas {desde, hasta}: AAAA-MM-DD, para las paginas con rango de fechas ("el mes pasado", "noviembre",
  "este ano": calcula las fechas tu).
- quitar_filtros {}: vuelve a los filtros de siempre.
- tipo_grafica {grafica, tipo}: grafica = su titulo (o parte) tal como sale en «Graficas»; tipo = uno de los que
  esa grafica admite (barras, columnas, puntos, circulo, apiladas, tabla, linea, area, avance, anillos,
  columnasapiladas, cien = columnas al 100 %, combo = columnas y lineas, mapa = mapa de arbol, medidor).
  "todas" en grafica cambia todas las que admitan ese tipo.
- tema {claro|oscuro}. accesos {}: abre la pantalla de Accesos (solo super admins).
Reglas:
- Lo que paso de verdad con cada orden llega en «Ultima orden» de la pantalla nueva: creele a eso. Si algo no
  salio (opcion que no existe, varias que coinciden, pagina sin permiso), dilo y pregunta; no repitas la misma
  orden esperando otro resultado.
- Si te preguntan una cifra que no esta en esta pagina, abre la pagina que la tiene; si ninguna la tiene, usa
  consultar_powerbi si la tienes. No inventes cifras."""
