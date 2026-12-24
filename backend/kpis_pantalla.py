"""Jarvis dentro de la seccion KPIs del portal de JH (portaljh/kpis/): ve la pagina y la maneja.

La pagina le cuenta a Jarvis lo que se ve (llega como «pantalla» con cada pregunta y en la voz):
la pagina abierta, sus filtros con el valor actual, y cada grafica con su tipo y sus datos.
Jarvis la maneja con ordenes (adjunto {"tipo": "pantalla", "orden": {...}}) que ejecuta la
misma pagina, con la sesion de quien mira: el portal sigue poniendo los permisos (una pagina que
la persona no tiene no se abre). Aqui solo se valida la forma de cada orden.
El contrato esta en el portal: jh-panel-completo, kpis/public/jarvis.js.
"""

import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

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
    "dibujar": ("dibujos",),
    "borrar_dibujo": ("cual",),
    "pizarra": ("estado",),
    "herramienta": ("herramienta",),
    "pantalla_completa": (),
    "ampliar": ("grafica",),
    "volver": (),
    "crear_grafica": (),
    "recorrer": (),
}
TIPOS = ("barras", "columnas", "puntos", "circulo", "apiladas", "tabla", "linea", "area", "avance", "anillos",
         "columnasapiladas", "cien", "combo", "mapa", "medidor")
# Como lo puede decir la persona -> el nombre del tipo.
ALIAS_TIPOS = {"columnasal100": "cien", "al100": "cien", "100": "cien", "mapadearbol": "mapa", "treemap": "mapa",
               "columnasylineas": "combo", "gauge": "medidor", "dona": "circulo", "anillo": "anillos"}
TEMAS = ("claro", "oscuro")
# «valor» puede traer muchas opciones juntas (hay 169 vendedores: unas 4.700 letras).
LARGO = {"valor": 8000}

# Dibujar encima de la pagina o en la pizarra (portal: kpis/public/dibujo.js).
FORMAS = ("circulo", "rectangulo", "flecha", "linea", "subrayar", "resaltar", "foco", "texto", "trazo")
ALIAS_FORMAS = {"encerrar": "circulo", "ovalo": "circulo", "cuadro": "rectangulo", "caja": "rectangulo",
                "recuadro": "rectangulo", "marcar": "resaltar", "resaltado": "resaltar", "subrayado": "subrayar",
                "enfocar": "foco", "nota": "texto", "raya": "linea", "dibujo": "trazo"}
COLORES = ("rojo", "naranja", "amarillo", "verde", "azul", "tinta")
ALIAS_COLORES = {"blanco": "tinta", "negro": "tinta"}
ESTADOS_PIZARRA = ("abrir", "cerrar", "limpiar")
HERRAMIENTAS = ("mover", "lapiz", "resaltador", "laser", "flecha", "rectangulo", "circulo", "texto", "borrador",
                "deshacer", "rehacer", "cerrar")
TOPE_DIBUJOS = 40
# Poner y quitar la pantalla completa, como se diga.
ESTADOS_COMPLETA = {"": "poner", "poner": "poner", "abrir": "poner", "si": "poner", "true": "poner", "entrar": "poner",
                    "quitar": "quitar", "cerrar": "quitar", "no": "quitar", "false": "quitar", "salir": "quitar",
                    "normal": "quitar"}
# El recorrido mes a mes (portal: kpis/public/recorrido.js), como se diga.
ESTADOS_RECORRIDO = {"": "", "empezar": "", "iniciar": "", "poner": "", "pausar": "pausar", "pausa": "pausar",
                     "seguir": "seguir", "continuar": "seguir", "reanudar": "seguir", "parar": "parar",
                     "terminar": "parar", "quitar": "parar", "detener": "parar", "siguiente": "siguiente",
                     "anterior": "anterior"}
PERIODOS = {"": "mes", "mes": "mes", "meses": "mes", "mensual": "mes", "dia": "dia", "dias": "dia", "diario": "dia",
            "semana": "semana", "semanas": "semana", "semanal": "semana", "ano": "año", "anos": "año", "año": "año",
            "años": "año", "anual": "año"}
# Graficos nuevos (portal: kpis/server/graficos.js y crear_grafica en kpis/public/jarvis.js). campo -> largo maximo
CAMPOS_GRAFICA = {"medida": 120, "de": 160, "por": 30, "serie": 30, "columnas": 300, "filas": 2000, "titulo": 120,
                  "tienda": 2000, "vendedor": 8000, "marca": 4000, "empresa": 1000, "banco": 1000, "moneda": 60,
                  "prestamo": 1000}
ORDENES_GRAFICA = {"mayor": "", "mayores": "", "desc": "", "mas": "", "menor": "menor", "menores": "menor",
                   "asc": "menor", "menos": "menor"}
# campo de un dibujo -> largo maximo
CAMPOS_DIBUJO = {"en": 120, "parte": 120, "texto": 240, "nombre": 60, "desde": 120, "hasta": 120, "puntos": 3000}
NUMEROS_DIBUJO = ("x", "y", "w", "h", "segundos")

FUERA = ("Esto solo sirve con la pestana «KPIs» del portal de JH abierta. Fuera de ahi, para cifras de "
         "Power BI usa consultar_powerbi.")

HECHO = ("Hecho en la pagina de KPIs. Lo que paso de verdad (si encontro la opcion, si hubo un error) llega con la "
         "pantalla nueva, en «Ultima orden»: miralo antes de decir que quedo.")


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


def _llano(v) -> str:
    return _texto(v).lower().translate(str.maketrans("áéíóú", "aeiou"))


def _dibujos(argumentos: dict):
    """La lista de dibujos ya limpia, o el texto del error. Acepta uno suelto ({"forma": ...}) o {"dibujos": [...]}."""
    lista = argumentos.get("dibujos", [argumentos] if "forma" in argumentos else None)
    if isinstance(lista, dict):
        lista = [lista]
    if not isinstance(lista, list) or not lista or not all(isinstance(d, dict) for d in lista):
        return 'Falta dibujos: una lista, ej. {"dibujos": [{"forma": "circulo", "en": "CUENTAS POR PAGAR (RD$)"}]}.'
    if len(lista) > TOPE_DIBUJOS:
        return f"Son demasiados dibujos en una llamada (maximo {TOPE_DIBUJOS})."
    limpios = []
    for d in lista:
        forma = _llano(d.get("forma", ""))
        forma = ALIAS_FORMAS.get(forma, forma)
        if forma not in FORMAS:
            return "Esa forma no existe. Las que hay: " + ", ".join(FORMAS) + "."
        limpio = {"forma": forma}
        color = _llano(d.get("color", ""))
        color = ALIAS_COLORES.get(color, color)
        if color and color not in COLORES:
            return "Ese color no existe. Los que hay: " + ", ".join(COLORES) + "."
        if color:
            limpio["color"] = color
        for campo, largo in CAMPOS_DIBUJO.items():
            v = d.get(campo)
            # Un punto puede venir como [40, 20]; los puntos de un trazo, como [[1, 2], [3, 4]].
            if isinstance(v, (list, tuple)):
                v = " ".join(",".join(str(n) for n in p) if isinstance(p, (list, tuple)) else str(p) for p in v) \
                    if campo == "puntos" else ",".join(str(n) for n in v)
            if v is not None and str(v).strip():
                limpio[campo] = str(v).strip()[:largo]
        for campo in NUMEROS_DIBUJO:
            v = d.get(campo)
            if v is None or v == "":
                continue
            try:
                n = float(str(v).replace("%", ""))
            except ValueError:
                return f"«{campo}» va como numero (de 0 a 100)."
            if not math.isfinite(n):
                return f"«{campo}» va como numero (de 0 a 100)."
            limpio[campo] = n
        limpios.append(limpio)
    return limpios


def _tipo(v) -> str:
    """El tipo de grafica por su nombre en la pagina («columnas al 100 %» -> cien); "" si no existe."""
    t = _llano(v).replace(" ", "").replace("%", "")
    t = ALIAS_TIPOS.get(t, t)
    return t if t in TIPOS else ""


def _es_fecha(v: str) -> bool:
    return len(v) == 10 and v[4] == "-" and v[7] == "-" and (v[:4] + v[5:7] + v[8:]).isdigit()


def _hoy() -> str:
    """Hoy en la hora de JH: el servidor corre en UTC."""
    return datetime.now(ZoneInfo("America/Santo_Domingo")).strftime("%Y-%m-%d")


def _grafica(argumentos: dict):
    """La orden de un grafico nuevo ya limpia, o el texto del error. Que exista la medida lo dice la pagina."""
    limpia = {}
    # La voz a veces mete los filtros aparte ({"filtros": {"marca": "X"}}): sin esto el grafico saldria con todo.
    if isinstance(argumentos.get("filtros"), dict):
        argumentos = {**argumentos["filtros"], **{c: v for c, v in argumentos.items() if c != "filtros"}}
    for campo, largo in CAMPOS_GRAFICA.items():
        v = argumentos.get(campo)
        if v is not None and _texto(v):
            limpia[campo] = _texto(v)[:largo]
    propia = bool(argumentos.get("consulta") or (argumentos.get("fuente") and argumentos.get("sql")))
    if not propia and "medida" not in limpia and "de" not in limpia:
        return ('Falta medida (una de «Medidas para crear_grafica»), de (el titulo de una tabla o grafica de la pagina), '
                'consulta (una de consultar_powerbi) o fuente y sql. '
                'Ej. {"medida": "facturado", "serie": "vendedor", "top": 5}.')
    for campo in ("desde", "hasta"):
        v = _texto(argumentos.get(campo) or "")
        if v and not _es_fecha(v):
            return f"«{campo}» va como AAAA-MM-DD (ej. 2026-12-01)."
        if v:
            limpia[campo] = v
    if "desde" in limpia and "hasta" not in limpia:
        limpia["hasta"] = _hoy()
    top = _texto(argumentos.get("top") or "")
    if top:
        try:
            n = int(float(top))
        except (ValueError, OverflowError):
            n = 0
        if not 1 <= n <= 200:
            return "«top» es cuantos se muestran: un numero de 1 a 200."
        limpia["top"] = str(n)
    orden = _llano(argumentos.get("orden") or "")
    if propia and orden not in ORDENES_GRAFICA:
        orden = ""   # «orden: ganancia» es por que columna, y eso ya lo dice «columnas»
    if orden and orden not in ORDENES_GRAFICA:
        return "«orden» es mayor (los que mas) o menor (los que menos)."
    if ORDENES_GRAFICA.get(orden):
        limpia["orden"] = ORDENES_GRAFICA[orden]
    if _texto(argumentos.get("tipo") or ""):
        limpia["tipo"] = _tipo(argumentos["tipo"])
        if not limpia["tipo"]:
            return "Ese tipo no existe. Los que hay: " + ", ".join(TIPOS) + "."
    return _de_consulta(argumentos, limpia) if propia else limpia


def _de_consulta(argumentos: dict, limpia: dict):
    """El grafico de una consulta: la corre el servidor y la pagina recibe la tabla hecha, con sus cifras."""
    from . import kpis_tablas

    r = kpis_tablas.de_consulta({**argumentos, "desde": limpia.get("desde"), "hasta": limpia.get("hasta"),
                                 "serie": limpia.get("serie"), "columnas": limpia.get("columnas")})
    if isinstance(r, str):
        return r
    orden = {c: limpia[c] for c in ("filas", "titulo", "top", "orden", "tipo") if c in limpia}
    if r["columnas"]:
        orden["columnas"] = r["columnas"]
    if r["titulo"]:
        orden.setdefault("titulo", r["titulo"])
    return {**orden, "tabla": r["tabla"]}


def _recorrido(argumentos: dict):
    """La orden del recorrido ya limpia, o el texto del error."""
    estado = _llano(argumentos.get("estado") or "")
    if estado not in ESTADOS_RECORRIDO:
        return "El recorrido se puede empezar, pausar, seguir, parar, o ir al siguiente o al anterior."
    if ESTADOS_RECORRIDO[estado]:
        return {"estado": ESTADOS_RECORRIDO[estado]}
    por = _llano(argumentos.get("por") or "")
    if por not in PERIODOS:
        return "El recorrido va por mes, semana, dia o ano."
    limpia = {"por": PERIODOS[por]}
    if _texto(argumentos.get("grafica") or ""):
        limpia["grafica"] = _texto(argumentos["grafica"])[:120]
    for campo in ("desde", "hasta"):
        v = _texto(argumentos.get(campo) or "")
        if v and not _es_fecha(v):
            return f"«{campo}» va como AAAA-MM-DD (ej. 2026-12-01)."
        if v:
            limpia[campo] = v
    segundos = _texto(argumentos.get("segundos") or "")
    if segundos:
        try:
            n = float(segundos)
        except ValueError:
            n = 0
        if not 1 <= n <= 30:
            return "«segundos» es cuanto dura cada paso: de 1 a 30."
        limpia["segundos"] = f"{n:g}"
    return limpia


def manejar(usuario: str, accion: str, argumentos_json: str | dict = "{}"):
    if not en_la_pantalla(usuario):
        return FUERA
    accion = (accion or "").strip().lower()
    if accion not in ACCIONES:
        return "Esa accion no existe. Las que hay: " + ", ".join(ACCIONES) + "."
    try:
        # La voz a veces manda el objeto ya armado en vez del texto JSON.
        argumentos = argumentos_json if isinstance(argumentos_json, dict) else json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        return 'Los argumentos deben ser JSON, ej. {"filtro": "tienda", "valor": "La Vega"}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    if accion == "dibujar":
        dibujos = _dibujos(argumentos)
        return dibujos if isinstance(dibujos, str) else _orden({"accion": accion, "dibujos": dibujos}, HECHO)
    if accion == "crear_grafica":
        grafica = _grafica(argumentos)
        return grafica if isinstance(grafica, str) else _orden({"accion": accion, **grafica}, HECHO)
    if accion == "recorrer":
        recorrido = _recorrido(argumentos)
        return recorrido if isinstance(recorrido, str) else _orden({"accion": accion, **recorrido}, HECHO)
    if accion == "pantalla_completa":
        estado = ESTADOS_COMPLETA.get(_llano(argumentos.get("estado") if argumentos.get("estado") is not None else ""))
        if not estado:
            return "La pantalla completa se puede poner o quitar."
        return _orden({"accion": accion, "estado": estado}, HECHO)
    if accion == "fechas" and _texto(argumentos.get("desde") or "") and not _texto(argumentos.get("hasta") or ""):
        # «Desde enero»: sin final, hasta hoy (hora de JH; el servidor corre en UTC).
        argumentos = {**argumentos, "hasta": _hoy()}
    faltan = [c for c in ACCIONES[accion] if _texto(argumentos.get(c, "")) == ""]
    if faltan:
        return f"Falta {', '.join(faltan)} para {accion}."
    orden = {"accion": accion, **{c: _texto(argumentos[c])[: LARGO.get(c, 120)] for c in ACCIONES[accion]}}
    if accion == "tipo_grafica":
        orden["tipo"] = _tipo(orden["tipo"])
        if not orden["tipo"]:
            return "Ese tipo no existe. Los que hay: " + ", ".join(TIPOS) + " (cada grafica tiene los suyos)."
    if accion == "tema" and orden["tema"].lower() not in TEMAS:
        return "El tema es «claro» u «oscuro»."
    if accion == "tema":
        orden["tema"] = orden["tema"].lower()
    if accion == "fechas":
        for c in ("desde", "hasta"):
            if not _es_fecha(orden[c]):
                return f"«{c}» va como AAAA-MM-DD (ej. 2026-12-01)."
    if accion == "pizarra":
        orden["estado"] = _llano(orden["estado"])
        if orden["estado"] not in ESTADOS_PIZARRA:
            return "La pizarra se puede: " + ", ".join(ESTADOS_PIZARRA) + "."
    if accion == "herramienta":
        orden["herramienta"] = _llano(orden["herramienta"])
        if orden["herramienta"] not in HERRAMIENTAS:
            return "Esa herramienta no existe. Las que hay: " + ", ".join(HERRAMIENTAS) + "."
        color = _llano(argumentos.get("color", ""))
        color = ALIAS_COLORES.get(color, color)
        if color in COLORES:
            orden["color"] = color
    return _orden(orden, HECHO)


def instruccion(usuario_id: str = "") -> str:
    return """Estas sobre la seccion KPIs del portal de JH (pestana «KPIs»): las paginas del Power BI de JH con sus
graficas y filtros. Lo que se ve llega como «pantalla» (en la voz, como dato que reemplaza al anterior): la pagina
abierta, la lista de paginas, los filtros con su valor y sus opciones, y cada grafica con su tipo, los tipos que
admite y sus datos. Contesta con esas cifras exactas, como quien lo esta viendo, corto y directo; no leas tablas
enteras si no te lo piden.
HAZ LO QUE TE PIDEN, DE UNA. Lo que se cambia aqui es solo como se ve la pagina: nada es definitivo, asi que no
pidas confirmacion ni permiso.
- Si piden ver, abrir, filtrar, cambiar, comparar, ordenar, agrandar, graficar o senalar algo, llama YA a manejar_kpis en ese mismo turno,
  sin decir nada antes ("la abro", "dame un momento"). Nunca contestes que lo vas a hacer ni expliques como se hace.
- El orden lo pone la persona y las cosas pueden venir sueltas: «ponme el ranking», luego «solo cinco», luego «de La
  Vega», luego «desde enero». Cada una se suma a lo que ya esta puesto; no vuelvas a preguntar lo anterior.
- Si falta un detalle, no lo preguntes: deja el filtro como esta o usa lo mas normal (sin ano, el actual; «desde enero»
  sin final, hasta hoy; sin decir grafica, la que se esta hablando o la unica que admite ese tipo).
- Si no usan el nombre exacto, elige tu lo que encaja: la voz cambia nombres de tiendas, vendedores y paginas. Lo que
  piden puede estar en otra pagina de la lista: abrela y aplica alli el filtro, todo seguido.
- Varias cosas en una frase = todas las llamadas, en orden, y hablas una sola vez al final.
- Despues, una frase de pocas palabras con lo que quedo («Ranking, los cinco primeros.») y espera. No leas cifras que
  no pidieron, no describas la pagina ni ofrezcas otra cosa: la persona la esta viendo.
Manejas la pagina con `manejar_kpis`:
- abrir {pagina}: el id de la lista «Paginas» (ej. ventas_general, antiguedad) o su nombre.
- filtrar {filtro, valor}: un filtro de la lista «Filtros» por su id (ej. tienda, vendedor, periodo, agrupar,
  fecha, top, empresa, moneda) y el valor: una de sus opciones o parte del nombre ("La Vega", "sergio").
  Todos los filtros de lista aceptan VARIAS opciones en una sola llamada, separadas con | : "Ana Perez | Luis Gomez",
  meses "1 | 2 | 3", anos "2025 | 2026". "todos menos A | B" deja fuera esas. "todos" quita el filtro.
  La llamada reemplaza lo elegido: para agregar o quitar una, manda la lista completa como debe quedar.
  top (el ranking) es cualquier numero, no unos fijos: "3" muestra los tres primeros.
  Varios filtros = varias llamadas, en orden.
- fechas {desde, hasta}: AAAA-MM-DD (sin hasta = hasta hoy), para las paginas con rango de fechas ("el mes pasado", "noviembre",
  "este ano": calcula las fechas tu). Si la pagina tiene un solo dia (filtro «fecha»), usa filtrar con ese dia; si
  pidieron un rango, pon el ultimo dia y di que esa pagina es de un solo dia.
- quitar_filtros {}: vuelve a los filtros de siempre.
- tipo_grafica {grafica, tipo}: grafica = su titulo (o parte) tal como sale en «Graficas»; tipo = uno de los que
  esa grafica admite (barras, columnas, puntos, circulo, apiladas, tabla, linea, area, avance, anillos,
  columnasapiladas, cien = columnas al 100 %, combo = columnas y lineas, mapa = mapa de arbol, medidor).
  "todas" en grafica cambia todas las que admitan ese tipo.
- ampliar {grafica}: esa grafica, tabla o tarjeta sola, en grande, a toda la pantalla («ponme en grande la de cobros»).
  grafica = su titulo o parte, o el de un grafico nuevo ya creado. Con algo en grande, los filtros, fechas y
  tipo_grafica siguen valiendo y se ven ahi mismo.
- volver {}: cierra lo que este en grande y vuelve a la pagina normal («vuelve», «cierra eso», «regresa»). Si no hay nada
  en grande, saca la pagina de la pantalla completa.
- pantalla_completa {estado: poner|quitar}: toda la pagina a pantalla completa, sin la barra del portal.
- crear_grafica: hace un grafico NUEVO y lo abre en grande. Tres maneras, de la primera que sirva:
  1) {medida, por, serie, top, orden, desde, hasta, tipo, titulo + filtros}: sale de Power BI. medida = una de «Medidas
     para crear_grafica» de la pantalla (hasta cuatro del mismo tema con |: "facturado | cobrado"). por = mes (tendencia;
     tambien dia, semana, ano) o tienda, vendedor, marca, empresa, banco... para compararlos. serie = una linea por cada
     tienda, vendedor... top = solo los N primeros; orden "menor" = los que menos. Filtros: tienda, vendedor, marca,
     empresa, banco, moneda, prestamo. Sin fechas: la tendencia son los ultimos 12 meses y la comparacion, este mes.
     «Tendencia de los cinco mejores vendedores de octubre a hoy» = {"medida": "facturado", "por": "mes",
     "serie": "vendedor", "top": 5, "desde": "2026-10-01"}.
  2) {de, columnas, filas, top, orden, desde, hasta, tipo, titulo}: con lo que ya esta en la pagina. de = el titulo de esa
     tabla o grafica; columnas = cuales de sus columnas; filas = cuales filas. «Solo el top 5 de esa tabla» =
     {"de": "PEDIDOS MTD", "top": 5}.
  3) lo que no esta ni en las medidas ni en la pagina, con una consulta: {consulta, parametros, columnas, serie, top,
     orden, tipo, titulo}, consulta = una de consultar_powerbi; o {fuente, sql, formato, ...}, un SELECT de una de tus
     fuentes, ya agrupado, con nombres claros (AS), la fecha como AAAA-MM o AAAA-MM-DD y formato = monto (solo si
     son RD$), porcentaje o numero. serie = la columna de texto que separa en lineas o colores. Da la consulta, nunca
     las cifras: el grafico las toma de ahi. Si te acaban de contestar algo con una consulta y dicen «graficalo», usa
     esa misma. «Las 10 marcas con mas ganancia de noviembre» = {"consulta": "ventas_por_marca", "parametros":
     {"desde": "2026-11-01", "hasta": "2026-11-30"}, "columnas": "Ganancia bruta", "top": 10}.
     No digas que algo no se puede graficar sin probar las tres.
  Si piden la TENDENCIA de una tabla que no trae fechas, usa la manera 1 con la medida que muestra esa tabla y, si la
  tabla es por vendedor o tienda, serie y top. Los filtros puestos en la pagina se heredan. Otro cambio sobre un grafico
  nuevo («ahora por semana», «solo tres») = crear_grafica otra vez con todo; si es solo la forma, tipo_grafica.
- recorrer {por, desde, hasta, segundos, grafica}: lo muestra MES A MES, animado: cada 5 segundos pasa al mes siguiente, se
  va encendiendo y los numeros suben o bajan («muestrame esto mes a mes», «ve pasando los meses», «como fue cambiando»).
  Recorre lo que este en grande; si no hay nada en grande, la pagina entera. grafica = primero pone esa en grande. por: mes
  (lo normal), semana, dia o ano. Sin fechas, el ano en curso. «Mes a mes», «ve pasando los meses» o «mes por mes» es
  SIEMPRE recorrer, no crear_grafica: si lo que nombran ya esta en la pagina, directo («el ranking de cobros mes a mes
  desde agosto» = recorrer {"grafica": "RANKING ... COBROS", "desde": "2026-08-01"}). Solo si no esta en la pagina, primero
  crear_grafica con por "vendedor", "tienda"... (nunca por "mes") y enseguida recorrer.
  Va solo: di una frase corta y no narres cada mes salvo que te lo pidan.
  Ya en marcha: recorrer {estado: pausar | seguir | siguiente | anterior | parar}.
- tema {claro|oscuro}. accesos {}: abre la pantalla de Accesos (solo super admins).
Tambien DIBUJAS, encima de la pagina o en una pizarra en blanco, para senalar y explicar:
- dibujar {dibujos: [...]}: todos los de una explicacion en UNA llamada. Cada uno: {forma, en, parte, texto, color,
  nombre, segundos}. forma: circulo, rectangulo, flecha, linea, subrayar, resaltar, foco (oscurece lo demas),
  texto o trazo. en = el titulo COMPLETO de una tarjeta, grafica o tabla de esta pagina, tal como sale en la
  pantalla (hay titulos parecidos); parte = algo de adentro: una barra, tienda, vendedor o fila por su nombre, o
  "valor" para el numero. texto = un letrero corto, opcional. color: rojo, naranja, amarillo, verde, azul o tinta.
  segundos = se borra solo (si es solo una senal de paso).
  Ej.: {"dibujos": [{"forma": "circulo", "en": "CUENTAS POR PAGAR (RD$) (del día)", "texto": "71 % bajo la meta"},
  {"forma": "flecha", "en": "FACTURACIONES VS COBROS POR TIENDA (RD$) (ACUMULADO)", "parte": "JH LA VEGA"}]}
- pizarra {estado: abrir|cerrar|limpiar}: el lienzo en blanco, para esquemas y explicaciones. Ahi «en» no sirve
  para cuadros de la pagina. Cajas y circulos con texto se acomodan solos en fila; el texto es su nombre. Unelos
  con {"forma": "flecha", "desde": "Venta", "hasta": "Cobro", "texto": "30 días"}. Para ubicar tu: x, y (esquina de
  arriba a la izquierda), w, h, de 0 a 100 del ancho y del alto. trazo: puntos "x,y x,y x,y" con esa misma escala.
- borrar_dibujo {cual}: todo, ultimo, jarvis (solo los tuyos) o el nombre, texto o titulo del que sobra.
- herramienta {herramienta, color}: le pone a la persona en la mano lapiz, resaltador, laser (tinta que desaparece),
  flecha, rectangulo, circulo, texto o borrador; mover = volver a usar la pagina; deshacer, rehacer, cerrar.
Dibuja cuando te lo pidan ("encierra", "senala", "marcame", "dibuja", "explicamelo en la pizarra") o cuando te pidan
explicar algo de la pantalla y senalarlo ayude: uno o dos dibujos bastan. Antes de otra explicacion borra los tuyos;
los de la persona no los borres sin que lo pida. En «Dibujos» de la pantalla sale lo que la persona marco y sobre que
cuadro: si dice "esto" o "aqui" despues de marcar algo, se refiere a eso.
Reglas:
- Lo que paso de verdad con cada orden llega en «Ultima orden» de la pantalla nueva: creele a eso y no digas que
  quedo si ahi no quedo. Si algo no salio, arreglalo tu antes de hablar: si la opcion no existe, prueba la mas parecida
  de las que te da; si coinciden varias, la que mejor encaja, y di su nombre completo; si es otra accion o otro filtro,
  usalo. No repitas la misma orden igual. Pregunta solo si quedan dos igual de validas, en una frase corta. Si es falta
  de permiso o esa pagina no lo tiene, dilo en una frase.
- Ventas por marca (Leviton, Eaton...): si quieren verlas, abre marcas_informe («INFORME DE MARCAS») y filtra por
  marca o vendedor; la rentabilidad (costo, ganancia, margen) se ve en marcas_rentabilidad. Si solo preguntan la cifra y no esta a la vista, usa consultar_powerbi con ventas_por_marca.
- Si te preguntan una cifra que no esta en esta pagina, abre la pagina que la tiene; si ninguna la tiene, usa
  consultar_powerbi si la tienes. No inventes cifras."""
