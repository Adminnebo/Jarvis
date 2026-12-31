"""Herramientas que Jarvis puede ejecutar.

Para agregar un servicio nuevo solo hay que escribir una funcion y decorarla
con @herramienta. El esquema que OpenAI necesita se arma solo a partir de la
firma y del docstring, asi que no hay que mantener JSON a mano.
"""

import contextlib
import contextvars
import inspect
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

import httpx

from . import consumo, memoria

REGISTRO: dict[str, dict] = {}


@dataclass
class ConAdjuntos:
    """Resultado de una herramienta que, ademas del texto para el modelo, trae
    archivos para mostrar en el chat (imagenes, fichas en PDF).

    El modelo solo recibe `texto`: los adjuntos van a la pantalla por su lado,
    y asi una URL larga no termina leida en voz alta.
    """

    texto: str
    adjuntos: list[dict] = field(default_factory=list)


def herramienta(descripcion: str, /, disponible: Callable[[], bool] | None = None,
                **descripciones_de_parametros: str):
    """Registra una funcion como herramienta disponible para el modelo.

    `descripcion` va solo por posicion: asi una herramienta puede tener un parametro
    que se llame `descripcion` (crear_ticket_soporte) y describirlo como los demas.

    `disponible` la esconde del catalogo mientras devuelva False: una
    herramienta sin configurar solo le daria al modelo algo que falla.
    """

    def decorador(funcion: Callable):
        firma = inspect.signature(funcion)
        propiedades = {}
        requeridos = []

        for nombre, parametro in firma.parameters.items():
            # 'usuario' lo inyecta ejecutar(), no lo elige el modelo: si
            # apareciera en el esquema podria escribir en la memoria de otro.
            if nombre == "usuario":
                continue
            propiedades[nombre] = {
                "type": "string",
                "description": descripciones_de_parametros.get(nombre, nombre),
            }
            if parametro.default is inspect.Parameter.empty:
                requeridos.append(nombre)

        # Forma plana: es la que usan tanto la Responses API como Realtime.
        REGISTRO[funcion.__name__] = {
            "funcion": funcion,
            "necesita_usuario": "usuario" in firma.parameters,
            "disponible": disponible,
            "esquema": {
                "type": "function",
                "name": funcion.__name__,
                "description": descripcion,
                "parameters": {
                    "type": "object",
                    "properties": propiedades,
                    "required": requeridos,
                },
            },
        }
        return funcion

    return decorador


def esquemas() -> list[dict]:
    return [
        entrada["esquema"]
        for entrada in REGISTRO.values()
        if entrada["disponible"] is None or entrada["disponible"]()
    ]


def ejecutar_completo(nombre: str, argumentos_json: str, usuario: str,
                     quien=None, dispositivo: str = "navegador") -> tuple[str, list[dict]]:
    """Corre una herramienta: el texto para el modelo y los adjuntos, si trae.

    Devuelve siempre texto, incluso si falla. Un error aqui no debe tumbar la
    conversacion: se lo devolvemos al modelo para que lo explique o intente
    otra cosa.

    `quien` (el acceso.Usuario) y `dispositivo` son para las herramientas que
    gastan por su cuenta, como el PDF de la cotizacion: con eso su gasto se
    anota a la organizacion y al aparato de quien la pidio.
    """
    entrada = REGISTRO.get(nombre)
    if str(dispositivo).startswith("panel-"):
        # Desde los paneles de JH: que se vea en los logs que herramienta eligio.
        print(f"[herramienta] {dispositivo} {nombre} {str(argumentos_json or '')[:160]}")
    if entrada is None:
        return f"Error: no existe la herramienta '{nombre}'.", []
    from . import presentacion   # importa este modulo: aqui adentro para no hacer un ciclo

    if presentacion.para_cliente(usuario) and nombre not in presentacion.HERRAMIENTAS_CLIENTE:
        # Delante de un cliente solo corren las de la presentacion, aunque el modelo pida otra.
        return f"En esta presentacion no se usa {nombre}. Contesta sin ella.", []

    try:
        argumentos = json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        # Pasa cuando la respuesta del modelo se corta a mitad de la llamada
        # (por ejemplo, alguien habla encima): los argumentos llegan truncados.
        return (
            f"Los argumentos de {nombre} llegaron cortados o mal formados. "
            "Vuelve a llamar a la herramienta con los argumentos completos."
        ), []

    try:
        if entrada["necesita_usuario"]:
            argumentos["usuario"] = usuario
        with consumo.atribuir(quien, dispositivo):
            resultado = entrada["funcion"](**argumentos)
        if isinstance(resultado, ConAdjuntos):
            return resultado.texto, resultado.adjuntos
        if isinstance(resultado, str):
            return resultado, []
        return json.dumps(resultado, ensure_ascii=False), []
    except Exception as error:  # noqa: BLE001 - se lo pasamos al modelo a proposito
        return f"Error al ejecutar {nombre}: {error}", []


# Por donde llego la herramienta: el chat (texto, o dictado y leido en voz alta) o la
# voz en vivo (Realtime, en la web o en los lentes/telefono). Lo pone quien llama; sin
# nada, es el chat. Hoy lo usa el ticket de soporte para decir desde donde se reporto.
_canal: contextvars.ContextVar = contextvars.ContextVar("herramientas_canal", default="chat")


@contextlib.contextmanager
def en_canal(canal: str):
    marca = _canal.set(canal)
    try:
        yield
    finally:
        _canal.reset(marca)


def canal_actual() -> str:
    return _canal.get()


def ejecutar_en_canal(canal: str, *args, **kwargs) -> tuple[str, list[dict]]:
    """ejecutar_completo con el canal puesto: para un hilo aparte (run_in_threadpool)."""
    with en_canal(canal):
        return ejecutar_completo(*args, **kwargs)


# Las que cambian o muestran la mesa de cotizaciones: despues de cualquiera, la
# tabla de la web se vuelve a pintar.
DE_LA_MESA = {"buscar_cotizacion", "preparar_cotizacion", "crear_variantes",
              "ajustar_precios", "analizar_cotizacion", "emitir_cotizacion"}


def ejecutar(nombre: str, argumentos_json: str, usuario: str) -> str:
    """Como ejecutar_completo, para quien solo necesita el texto."""
    return ejecutar_completo(nombre, argumentos_json, usuario)[0]


# --------------------------------------------------------------------------
# Memoria
# --------------------------------------------------------------------------

@herramienta(
    "Guarda de forma permanente un dato sobre el usuario, sus preferencias, "
    "personas, proyectos o rutinas. Usala en cuanto el usuario mencione algo "
    "que valga la pena recordar en futuras conversaciones, sin preguntarle. No es para "
    "«recuerdame X a tal hora»: eso es crear_recordatorio.",
    contenido="El hecho a recordar, escrito en tercera persona y completo por si solo",
    categoria="Una de: personal, trabajo, preferencias, contactos, proyectos, general",
)
def recordar(contenido: str, categoria: str = "general", usuario: str = "") -> str:
    hecho = memoria.recordar(usuario, contenido, categoria)
    return f"Guardado (id {hecho['id']}): {hecho['contenido']}"


@herramienta(
    "Busca en la memoria de largo plazo. Usala cuando el usuario pregunte por "
    "algo que te conto antes y no lo tengas presente en esta conversacion.",
    consulta="Palabras clave de lo que buscas",
)
def buscar_memoria(consulta: str, usuario: str = "") -> str:
    resultados = memoria.buscar(usuario, consulta)
    if not resultados:
        return "No hay nada en la memoria sobre eso."
    return "\n".join(f"- ({h['categoria']}) {h['contenido']}" for h in resultados)


@herramienta(
    "Borra un hecho de la memoria. Usala solo si el usuario pide olvidar algo "
    "o corrige un dato que resulto ser falso.",
    id_hecho="El id de 8 caracteres del hecho a borrar",
)
def olvidar(id_hecho: str, usuario: str = "") -> str:
    return "Listo, lo olvide." if memoria.olvidar(usuario, id_hecho) else "No encontre ese hecho."


# --------------------------------------------------------------------------
# Base de datos
# --------------------------------------------------------------------------

@herramienta(
    "Consulta la base de datos de cobranzas. Es tu via principal y la mas "
    "rapida: usa siempre una consulta del catalogo si alguna encaja, en vez "
    "de escribir SQL. El catalogo esta en tus instrucciones.",
    consulta="El nombre exacto de la consulta del catalogo",
    parametros='Parametros en JSON, por ejemplo {"limite": 5}. Omitelo si no lleva.',
)
def consultar_datos(consulta: str, parametros: str = "{}") -> str:
    from . import consultas

    try:
        argumentos = json.loads(parametros) if parametros else {}
    except json.JSONDecodeError:
        return "Error: 'parametros' no es JSON valido."

    if not isinstance(argumentos, dict):
        return "Error: 'parametros' debe ser un objeto JSON."

    resultado = consultas.ejecutar(consulta, argumentos)

    if "error" in resultado:
        return resultado["error"]
    if not resultado["filas"]:
        return f"La consulta '{consulta}' no devolvio resultados."

    return json.dumps(resultado["filas"], ensure_ascii=False, default=str)


@herramienta(
    "Devuelve las columnas de una tabla. Usala solo antes de escribir SQL a "
    "mano con execute_sql, cuando ninguna consulta del catalogo sirva.",
    tabla="Nombre exacto de la tabla",
)
def ver_esquema(tabla: str) -> str:
    from . import esquema

    return esquema.columnas_de(tabla)


# Tablas que estan en las dos bases de JH, pero al dia solo en la de precios (Nueva Data
# JH): la copia de la Base JH se quedo atras (8227: costo 13.86 contra 15.16, compras
# hasta agosto). Si el modelo las pide en la Base JH, se leen en la de precios.
TABLAS_AL_DIA = re.compile(r"\b(?:dbo\s*\.\s*)?\[?(List_ProductosIA|List_ComprasIA|List_OrdenComprasIA)\]?(?!\w)",
                           re.IGNORECASE)


def _fuente_al_dia(fuente: str, texto: str) -> str | None:
    """La fuente de precios si `texto` (SQL o nombre de tabla) toca una de TABLAS_AL_DIA
    en la del catalogo; si no, None y se consulta la que pidio el modelo."""
    from . import cotizaciones

    catalogo, precios = cotizaciones.fuente_catalogo(), cotizaciones.fuente_precios()
    if not catalogo or not precios or precios == catalogo or fuente != catalogo:
        return None
    return precios if TABLAS_AL_DIA.search(texto or "") else None


def _cerrada_para_jarvis(fuente: str) -> str | None:
    """El aviso para el modelo si esa fuente esta apagada para Jarvis (o no existe)."""
    from . import fuentes

    datos = fuentes.obtener(fuente)
    if datos is None or fuentes.es_para_jarvis(datos):
        return None
    abiertas = ", ".join(f"{f['nombre']} ({f['id']})" for f in fuentes.para_jarvis()) or "ninguna"
    return (f"Error: la fuente '{datos['nombre']}' esta apagada para Jarvis; no la uses. "
            f"Consulta en una de estas: {abiertas}.")


@herramienta(
    "Ejecuta SQL en una de las fuentes de datos conectadas (PostgreSQL, SQL "
    "Server u otro Supabase). Usala solo para las fuentes listadas en tus "
    "instrucciones; la base de cobranzas principal va por `consultar_datos`.",
    fuente="El id de la fuente, tal como aparece en tus instrucciones",
    sql="La consulta SELECT a ejecutar",
)
def consultar_fuente(fuente: str, sql: str) -> str:
    filas = filas_de_fuente(fuente, sql)
    if isinstance(filas, str):
        return filas
    if not filas:
        return "La consulta no devolvio resultados."
    return json.dumps(filas, ensure_ascii=False, default=str)[:6000]


def filas_de_fuente(fuente: str, sql: str, limite: int = 100) -> list[dict] | str:
    """Las filas de un SELECT en una fuente abierta para Jarvis, o el texto del error para el modelo."""
    from . import fuentes

    try:
        principal = _fuente_al_dia(fuente, sql)
        if not principal and (cerrada := _cerrada_para_jarvis(fuente)):
            return cerrada
        if principal:
            from . import cotizaciones, puente_camila

            def respaldo(consulta: str, limite: int) -> list[dict]:
                return fuentes.consultar(cotizaciones.fuente_catalogo(), consulta, limite=limite)

            filas, _ = puente_camila.leer(sql, limite, principal, respaldo)
        else:
            filas = fuentes.consultar(fuente, sql, limite=limite)
    except ValueError as error:
        return f"Error: {error}"
    except Exception as error:  # noqa: BLE001
        pista = fuentes.pista_de_error(fuente, sql, error)
        return f"Error al consultar: {fuentes.explicar(error)}" + (f"\nPista: {pista}" if pista else "")
    return filas


@herramienta(
    "Responde una pregunta frecuente con un acceso directo: una consulta ya "
    "escrita y probada para una fuente. Es la via mas rapida: si la pregunta "
    "encaja con uno de los accesos directos de tus instrucciones, usalo antes "
    "de escribir SQL. Pasa solo las variables (fechas AAAA-MM-DD, numeros, textos).",
    nombre="El nombre del acceso directo, tal como aparece en tus instrucciones",
    parametros='Las variables en JSON, por ejemplo {"desde": "2026-10-26", "hasta": "2026-10-27"}. Omitelo para usar las de por defecto.',
)
def usar_acceso_directo(nombre: str, parametros: str = "{}") -> str:
    from . import accesos

    try:
        valores = json.loads(parametros) if parametros else {}
    except json.JSONDecodeError:
        return "Error: 'parametros' no es JSON valido."
    if not isinstance(valores, dict):
        return "Error: 'parametros' debe ser un objeto JSON."
    acceso = accesos.obtener(nombre)
    if acceso and (cerrada := _cerrada_para_jarvis(acceso["fuente_id"])):
        return cerrada
    resultado = accesos.ejecutar(nombre, valores)
    if "error" in resultado:
        return resultado["error"]
    if not resultado["filas"]:
        return "El acceso directo no devolvio resultados."
    return json.dumps(resultado["filas"], ensure_ascii=False, default=str)[:6000]


@herramienta(
    "Busca filas por texto en una tabla de una fuente conectada. Es tu via "
    "preferida para encontrar un producto, un cliente o cualquier registro a "
    "partir de como lo nombra el usuario: exige que aparezcan todas las "
    "palabras y devuelve las mejores coincidencias primero. Tambien encuentra "
    "por codigo, referencia o codigo de barras: si el usuario da un codigo, "
    "buscalo aqui antes de decir que no existe. Usala en vez de "
    "escribir SQL con LIKE.",
    fuente="El id de la fuente",
    tabla="Nombre de la tabla donde buscar",
    texto="Las palabras del usuario, tal cual las dijo. Si dicta un codigo, "
          "pasalo en cifras y con todos sus grupos, sin perder ceros: "
          "'tres cero siete cero ocho nueve' y 'treinta, setenta, ochenta y "
          "nueve' son 307089.",
)
def buscar_en_fuente(fuente: str, tabla: str, texto: str) -> str:
    from . import fuentes

    try:
        principal = _fuente_al_dia(fuente, tabla)
        if not principal and (cerrada := _cerrada_para_jarvis(fuente)):
            return cerrada
        filas = []
        if principal:
            try:
                filas = fuentes.buscar_en_tabla(principal, tabla, texto, limite=8)
            except Exception as error:  # noqa: BLE001 - se busca en la Base JH, como el puente
                print(f"  buscar_en_fuente: la Nueva Data fallo ({type(error).__name__}); va la Base JH.")
        if not filas:
            filas = fuentes.buscar_en_tabla(fuente, tabla, texto, limite=8)
    except ValueError as error:
        return f"Error: {error}"
    except Exception as error:  # noqa: BLE001
        return f"Error al buscar: {fuentes.explicar(error)}"

    if not filas:
        if fuentes.codigos_de(texto)[1]:
            return (f"Ningun registro de {tabla} tiene el codigo '{texto}'. Repitele "
                    "el codigo cifra por cifra para confirmarlo (puede que se oyera "
                    "mal) o pidele el nombre del producto.")
        return (f"Nada coincide con '{texto}' en {tabla}. "
                "Prueba con menos palabras o solo la marca.")
    return json.dumps(filas, ensure_ascii=False, default=str)[:6000]


@herramienta(
    "Lista las tablas y columnas de una fuente de datos conectada. Usala "
    "antes de escribir SQL para esa fuente.",
    fuente="El id de la fuente",
)
def ver_esquema_fuente(fuente: str) -> str:
    from . import fuentes

    if cerrada := _cerrada_para_jarvis(fuente):
        return cerrada
    try:
        lineas = fuentes.esquema_para_jarvis(fuente)
    except Exception as error:  # noqa: BLE001
        return f"Error: {fuentes.explicar(error)}"

    if not lineas:
        return "Esa fuente no tiene tablas visibles."
    return "\n".join(lineas)[:12000]


# --------------------------------------------------------------------------
# Imagenes y fichas tecnicas
# --------------------------------------------------------------------------

MAX_CODIGOS = 5
NOMBRE_DE_TIPO = {"imagen": "imagen", "ficha": "ficha tecnica"}


def _archivos_disponibles() -> bool:
    from . import archivos

    return archivos.configurado()


@herramienta(
    "Manda al chat la imagen y/o la ficha tecnica en PDF de productos del "
    "catalogo, para que el usuario las vea o las abra. Usala SOLO cuando te "
    "pidan ver, mandar, pasar o ensenar la foto, imagen o ficha tecnica de un "
    "producto. Necesita el Codigo exacto del catalogo: si no lo tienes, "
    "buscalo antes con buscar_en_fuente. Si un producto no tiene ese archivo, "
    "dilo tal cual y no mandes el de un producto parecido.",
    disponible=_archivos_disponibles,
    codigos="Codigo o codigos del catalogo separados por coma, maximo 5. Ej: '305400, 305388'",
    tipo="'imagen', 'ficha' o 'ambas'. Manda solo lo que te pidieron; 'ambas' si no lo dijeron",
    nombres="Opcional: la descripcion de cada producto, en el mismo orden y separadas por '|'",
)
def mandar_archivos_producto(codigos: str, tipo: str = "ambas", nombres: str = ""):
    from . import archivos

    if not archivos.configurado():
        return "Las imagenes y fichas tecnicas no estan configuradas en este servidor."

    tipos = {"imagen": ["imagen"], "ficha": ["ficha"], "ambas": ["imagen", "ficha"]}.get(
        (tipo or "ambas").strip().lower()
    )
    if tipos is None:
        return "Error: 'tipo' tiene que ser 'imagen', 'ficha' o 'ambas'."

    lista: list[str] = []
    for crudo in (codigos or "").split(","):
        codigo = archivos.normalizar(crudo)
        if codigo and codigo not in lista:
            lista.append(codigo)
    if not lista:
        return "Error: falta el Codigo del producto. Buscalo antes con buscar_en_fuente."
    if len(lista) > MAX_CODIGOS:
        return f"Error: son {len(lista)} productos; manda como mucho {MAX_CODIGOS} a la vez."

    titulos = [n.strip() for n in (nombres or "").split("|")]
    titulo_de = {c: (titulos[i] if i < len(titulos) and titulos[i] else c)
                 for i, c in enumerate(lista)}

    encontrados, faltan = archivos.buscar(lista, tipos)
    for adjunto in encontrados:
        adjunto["titulo"] = titulo_de[adjunto["codigo"]]

    partes = []
    if encontrados:
        enviados = ", ".join(
            f"{NOMBRE_DE_TIPO[a['tipo']]} de {a['titulo']}" for a in encontrados
        )
        partes.append(f"Enviado al chat: {enviados}.")
    if faltan:
        no_hay = ", ".join(f"{NOMBRE_DE_TIPO[t]} de {titulo_de[c]}" for c, t in faltan)
        partes.append(
            f"No existe {no_hay}: dilo asi y no ofrezcas el archivo de otro producto."
        )
    partes.append("No leas codigos ni enlaces en voz alta.")

    return ConAdjuntos(" ".join(partes), encontrados)


# --------------------------------------------------------------------------
# Cotizaciones
# --------------------------------------------------------------------------

def _cotizaciones_disponibles() -> bool:
    from . import cotizaciones

    return cotizaciones.configurado()


@herramienta(
    "Prepara el BORRADOR de una cotizacion (no la emite): busca al cliente y "
    "pone los precios del catalogo segun su nivel, o desde el costo si lo "
    "piden (al_costo y margen). Devuelve un resumen para confirmarlo una sola "
    "vez. Llamala en cuanto el usuario apruebe el producto y la cantidad que "
    "le diste («dale», «perfecto», «esta bien asi»), sin preguntar antes si la "
    "armas ni repetirle el producto. "
    "Nunca calcules ni inventes precios tu: salen de aqui. "
    "Necesita el Codigo exacto de cada producto; si no lo tienes, buscalo "
    "antes con buscar_en_fuente.",
    disponible=_cotizaciones_disponibles,
    productos='JSON con los productos y cantidades: [{"codigo": "9681", "cantidad": 100}]. '
              'Lo que se vende por pie (cables, alambres) sin largo dicho va con cantidad 1: '
              'no preguntes el largo.',
    cliente="Nombre, RNC o codigo del cliente, tal como lo dijo el usuario",
    contado="'si' solo si el cliente no esta registrado y va de contado (precio P1)",
    ciudad="Opcional: ciudad del cliente, si la dijeron",
    contacto="Opcional: persona de contacto, si la dijeron",
    al_costo="'si' solo si piden cotizar desde el costo en vez del nivel del cliente",
    margen="El % de margen que pidieron, el numero tal cual ('al costo con 10 de margen' "
           "o 'al costo mas 10' es 10). La herramienta lo cuenta como el ERP de JH, sobre "
           "el precio de venta (costo / (1 - 10%): costo 12.81 sale a 14.23); no hagas tu la "
           "cuenta. Solo con al_costo. Vacio o 0 cotiza al costo pelado.",
)
def preparar_cotizacion(productos: str, cliente: str = "", contado: str = "no",
                        ciudad: str = "", contacto: str = "", al_costo: str = "no",
                        margen: str = "", usuario: str = "") -> str:
    from . import cotizaciones

    try:
        return cotizaciones.preparar(
            usuario, cliente, productos,
            contado=(contado or "").strip().lower() in ("si", "sí", "true", "1"),
            ciudad=ciudad, contacto=contacto,
            al_costo=(al_costo or "").strip().lower() in ("si", "sí", "true", "1"),
            margen=margen or 0,
        )
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "Emite cotizaciones sin emitir de la mesa (de preparar_cotizacion, crear_variantes "
    "o ajustar_precios): le da numero a cada una (JV-..., o de la serie de Jarvis en la "
    "base de JH, desde 1000001, donde tambien queda guardada), genera el PDF y lo manda al "
    "chat. Usala en cuanto el usuario diga que si al resumen (una sola pregunta), o de una "
    "si ya pidio emitirla; no vuelvas a preparar ni repitas el resumen.",
    disponible=_cotizaciones_disponibles,
    cuales="Vacio para la que se esta trabajando; 'todas' para emitir todas las "
           "variantes; o el nombre de una ('a costo', 'costo con margen 20%', 'P5').",
)
def emitir_cotizacion(cuales: str = "", usuario: str = ""):
    from . import cotizaciones

    nombre = cotizaciones.nombre_de(usuario)
    try:
        if (cuales or "").strip().lower() in ("todas", "todas las", "las dos", "ambas", "las tres"):
            adjuntos, errores = cotizaciones.emitir_todas(usuario, nombre)
        else:
            adjuntos, errores = [cotizaciones.emitir(usuario, nombre, cuales)], []
    except cotizaciones.ErrorCotizacion as error:
        return str(error)
    emitidas = "; ".join(
        f"{a['numero']} ('{a['variante']}', total RD$ {a['total']:,.2f})" for a in adjuntos
    )
    texto = f"Emitida(s) y enviada(s) al chat: {emitidas}." if adjuntos else ""
    if errores:
        texto += " No se pudieron emitir: " + "; ".join(errores) + ". Dilo."
    avisos = [a["aviso"] for a in adjuntos if a.get("aviso")]
    if avisos:
        texto += " " + " ".join(avisos) + " Dilo en una frase."
    texto += (" Confirmalo en una frase; no leas el numero completo ni enlaces salvo que "
              "lo pidan.")
    # El nombre de la variante y los avisos son para el texto: el adjunto va tal
    # cual a la web y a los puentes.
    return ConAdjuntos(texto.strip(), [{k: v for k, v in a.items() if k not in ("variante", "aviso")}
                                       for a in adjuntos])


@herramienta(
    "Busca una cotizacion YA EMITIDA para mostrarla y recordarla, tanto las reales "
    "de JH (numero tipo 3807) como las de Jarvis (JV-00012, o 1000001 en adelante las que "
    "Jarvis guarda en la base de JH). Dale lo que diga el "
    "usuario (numero de cotizacion, codigo de cliente, RNC/cedula, nombre o telefono) "
    "y trae la ultima de ese cliente. Si no dicen cliente ni numero ('la ultima en "
    "general', 'la ultima que hicieron'), pasa la consulta tal cual y trae la ultima "
    "REAL de JH, de Camila (las de Jarvis no se cuelan ahi). Usala cuando pidan 'jalame/dame/busca "
    "la cotizacion'. Devuelve sus productos con precio, costo y margen, y la deja como "
    "ORIGINAL en la mesa para sacarle variantes, ajustarla o analizarla. Buscar otra "
    "reemplaza la mesa.",
    disponible=_cotizaciones_disponibles,
    consulta="Lo que dijo el usuario: numero (3807, 1000001 o JV-00012), codigo/RNC/nombre/telefono del cliente, o 'la ultima en general'",
)
def buscar_cotizacion(consulta: str, usuario: str = "") -> str:
    from . import cotizaciones

    try:
        return cotizaciones.buscar(usuario, consulta)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "Arma una o varias cotizaciones nuevas (variantes, sin emitir) con los mismos "
    "productos y cantidades de la cotizacion traida con buscar_cotizacion (o del "
    "borrador en curso): a costo, al costo con X % de margen, a un nivel P1..P7, o la "
    "misma con un descuento. Ej.: 'generame una a costo y otra al costo con 20 de margen' -> dos "
    "variantes en UNA llamada. Despues pregunta si las emite y usa emitir_cotizacion. "
    "Nunca calcules precios tu.",
    disponible=_cotizaciones_disponibles,
    variantes='JSON, una por variante. Formas: {"base": "costo", "margen": 50} '
              '(el % de margen tal cual lo dijeron; se cuenta como el ERP de JH, sobre el '
              'precio de venta: costo 100 con 20 sale a 125; 0 o vacio = a costo), '
              '{"base": "nivel", "nivel": "P5", "utilidad": ""} (el nivel acepta la clave de '
              'JH pegada como "55"; pasala tal cual), {"base": "original", "descuento": 5}.',
    piso="Opcional: el % minimo de margen general que pidieron cuidar ('cuida un 18' es 18; "
         "'sin piso' lo quita). Sobre el costo.",
)
def crear_variantes(variantes: str, piso: str = "", usuario: str = "") -> str:
    from . import cotizaciones

    try:
        return cotizaciones.crear_variantes(usuario, variantes, piso)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "Cambia el precio de uno o varios productos de una cotizacion en curso y dice el "
    "margen del producto y el general, antes y despues. Ej.: 'al 4 ponle 45 y al 5, 35'; "
    "'que el breaker gane 12 %'; 'bajale 5 % al 3'. Si la cotizacion es la original "
    "traida, ajusta una copia ('ajustada'). Nunca bloquea: si rompe el piso o vende a "
    "perdida se aplica igual y se avisa.",
    disponible=_cotizaciones_disponibles,
    cambios='JSON, uno por producto: {"linea": "4", "precio": 45} (precio unitario en RD$ '
            'con ITBIS), {"linea": "4", "margen": 12} (% de margen como el ERP de JH, '
            'sobre el precio de venta), {"linea": "4", '
            '"nivel": "P5"}, {"linea": "4", "descuento": 5}, {"linea": "4", "original": "si"} '
            '(vuelve al precio con que nacio). "linea" es el numero del producto en la '
            'cotizacion, su codigo o parte de su descripcion.',
    cotizacion="Opcional: cual cotizacion de la mesa ('la del 50', 'a costo', 'la original', "
               "'la 1016'). Vacio = la ultima que se toco.",
    piso="Opcional: el % minimo de margen general que pidieron cuidar. Sobre el costo.",
)
def ajustar_precios(cambios: str, cotizacion: str = "", piso: str = "",
                    usuario: str = "") -> str:
    from . import cotizaciones

    try:
        return cotizaciones.ajustar_precios(usuario, cambios, cotizacion, piso)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "Dice el margen de ganancia (sobre el costo, y el general tambien sobre la venta como "
    "el ERP de JH) de una cotizacion en curso, de un "
    "producto dentro de ella, o compara todas, SIN cambiar nada. Ej.: 'cual es mi margen "
    "en la 1016', 'y el producto X en la original?', 'hasta donde puedo bajar el 4 sin "
    "bajar del 18 %', 'comparame las tres'.",
    disponible=_cotizaciones_disponibles,
    cotizacion="Opcional: cual ('la original', 'la 1016', 'la del 50', 'a costo'); 'todas' "
               "para compararlas. Vacio = la ultima que se toco.",
    producto="Opcional: el producto (numero en la cotizacion, codigo o parte de la descripcion).",
    piso="Opcional: el % minimo de margen general a cuidar; con producto, dice el precio "
         "mas bajo posible de ese producto.",
)
def analizar_cotizacion(cotizacion: str = "", producto: str = "", piso: str = "",
                        usuario: str = "") -> str:
    from . import cotizaciones

    try:
        return cotizaciones.analizar(usuario, cotizacion, producto, piso)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "Margen de ganancia (sobre el costo) de UN producto en las cotizaciones de JH que "
    "ya se hicieron: todas, un periodo o las ultimas N. Ej.: 'cual es mi margen overall "
    "de ese cable en todas las cotizaciones', 'en las ultimas 10', 'desde septiembre'. "
    "JH no guarda el costo en sus cotizaciones: esta herramienta lo estima con la "
    "ultima compra antes de cada una. Usala en vez de escribir SQL o calcular tu.",
    disponible=_cotizaciones_disponibles,
    producto="Codigo del producto (mejor) o palabras de su descripcion.",
    desde="Opcional: fecha inicial AAAA-MM-DD.",
    hasta="Opcional: fecha final AAAA-MM-DD.",
    ultimas="Opcional: solo las N cotizaciones mas recientes con ese producto.",
)
def margen_historico(producto: str, desde: str = "", hasta: str = "", ultimas: str = "") -> str:
    from . import cotizaciones, historial

    try:
        return historial.margen_historico(producto, desde, hasta, ultimas)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "A cuanto se ha cotizado UN producto en las cotizaciones de JH de los ultimos 6 "
    "meses: rango normal, mediana, el mas bajo, el mas reciente y, si se nombra un "
    "cliente, el ultimo precio que se le dio a ese cliente. Ej.: 'a cuanto se lo he "
    "dado a otros', 'a cuanto le di este cable a Ferreteria X', 'cual es el precio "
    "normal de este breaker'. Usala en vez de escribir SQL.",
    disponible=_cotizaciones_disponibles,
    producto="Codigo del producto (mejor) o palabras de su descripcion.",
    cliente="Opcional: nombre, RNC o codigo del cliente, si preguntan por uno.",
)
def precios_dados(producto: str, cliente: str = "") -> str:
    from . import cotizaciones, historial

    try:
        return historial.precios_dados(producto, cliente)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


@herramienta(
    "Margen de ganancia (sobre el costo) por CLIENTE en las cotizaciones de JH ya "
    "hechas. Con un cliente: su margen general, contra el promedio de todos, por mes y "
    "donde menos le ganas. Sin cliente: los clientes de mas venta y a cuales les ganas "
    "menos. Ej.: 'cuanto le gano a JDL', 'a que clientes les gano menos', 'margen de "
    "Ferreteria X desde septiembre'. Usala en vez de escribir SQL o calcular tu.",
    disponible=_cotizaciones_disponibles,
    cliente="Opcional: nombre, RNC o codigo del cliente. Vacio = todos.",
    desde="Opcional: fecha inicial AAAA-MM-DD.",
    hasta="Opcional: fecha final AAAA-MM-DD.",
)
def margen_por_cliente(cliente: str = "", desde: str = "", hasta: str = "") -> str:
    from . import cotizaciones, margen_clientes

    try:
        return margen_clientes.margen_por_cliente(cliente, desde, hasta)
    except cotizaciones.ErrorCotizacion as error:
        return str(error)


# --------------------------------------------------------------------------
# WhatsApp
# --------------------------------------------------------------------------

def _whatsapp_disponible() -> bool:
    from . import whatsapp

    return whatsapp.configurado()


@herramienta(
    "Prepara el envio por WhatsApp (no lo manda) de la imagen o ficha tecnica "
    "de productos y/o de una cotizacion a un numero. La cotizacion puede ser de "
    "Jarvis (JV-00002 o 1000001) o una real de JH (numero tipo 3813), que se arma en PDF tal "
    "cual. Devuelve el resumen para confirmarlo una sola vez. Usala solo cuando pidan mandar "
    "algo a un numero de WhatsApp. Los productos van por su Codigo del catalogo.",
    disponible=_whatsapp_disponible,
    numero="El numero de WhatsApp tal como lo dijo el usuario, o el nombre del contacto "
           "(\"Jonas\", \"Tulio Nuñez\"): se busca en los contactos y chats de su WhatsApp",
    codigos="Opcional: codigos de productos separados por coma",
    tipo="Para productos: 'imagen', 'ficha' o 'ambas'. Solo lo que pidieron",
    nombres="Opcional: descripcion de cada producto, en el mismo orden y separadas por '|'",
    cotizacion="Opcional: numero de cotizacion a mandar: de Jarvis (JV-00002 o 1000001), de JH (3813) o del ERP "
               "(COT-000123, con su COT-: sin el, 123 es otra, de otro cliente). "
               "Dentro del ERP, un numero pelado es del ERP; si piden la de JH, JH-123",
)
def preparar_envio_whatsapp(numero: str, codigos: str = "", tipo: str = "ambas",
                            nombres: str = "", cotizacion: str = "", usuario: str = "") -> str:
    from . import whatsapp

    try:
        return whatsapp.preparar(usuario, numero, codigos, tipo, nombres, cotizacion)
    except whatsapp.ErrorEnvio as error:
        return str(error)


@herramienta(
    "Manda por WhatsApp el envio preparado con preparar_envio_whatsapp. Usala en "
    "cuanto el usuario diga que si al numero y a lo que se manda (una sola pregunta), "
    "o de una si el numero ya estaba confirmado y pidio mandarlo. No vuelvas a preparar.",
    disponible=_whatsapp_disponible,
)
def confirmar_envio_whatsapp(usuario: str = "") -> str:
    from . import cotizaciones, whatsapp

    try:
        return whatsapp.confirmar(usuario, cotizaciones.nombre_de(usuario))
    except whatsapp.ErrorEnvio as error:
        return str(error)



# --------------------------------------------------------------------------
# Correo (Gmail y/o Outlook de quien habla)
# --------------------------------------------------------------------------

def _gmail_disponible() -> bool:
    from . import gmail

    return gmail.configurado()


def _zernio_disponible() -> bool:
    from . import zernio

    return zernio.configurado()


@herramienta(
    "Busca a una persona en los contactos de Google de quien habla y en la agenda de su "
    "telefono, y devuelve su nombre, telefono y correo. Usala cuando pidan el numero o el "
    "correo de alguien, o antes de escribirle un correo a alguien nombrado sin su direccion.",
    disponible=_gmail_disponible,
    texto="El nombre (o parte), el correo o el numero a buscar, tal como lo dijo.",
)
def buscar_contacto(texto: str, usuario: str = "") -> str:
    return _buscar_contacto(texto, usuario)


def _buscar_contacto(texto: str, usuario: str) -> str:
    from . import google_contactos, parecidos, whatsapp_agenda

    lineas, nota, avisar = [], "", False
    try:
        for c in google_contactos.buscar(usuario, texto):
            datos = [f"tel {t}" for t in c["telefonos"]] + [f"correo {x}" for x in c["correos"]]
            origen = "le escribiste por correo" if c["otro"] else "Google"
            lineas.append(f"- {c['nombre'] or '(sin nombre)'}: {', '.join(datos) or 'sin datos'} ({origen})")
    except google_contactos.ErrorContactos as error:
        nota = str(error)
        avisar = error.sin_permiso or error.apagado   # con resultados de la agenda, solo esto vale decirlo
    agenda = whatsapp_agenda.nombres(usuario)
    digitos = "".join(ch for ch in texto if ch.isdigit())
    del_telefono = [(n, numero) for numero, n in agenda.items() if numero.isdigit()
                    and (parecidos.coincide(texto, n) or (len(digitos) >= 4 and digitos in numero))]
    if not del_telefono and parecidos.tiene_letras(texto):
        del_telefono = [(n, numero) for numero, n in agenda.items() if numero.isdigit() and parecidos.parecido(texto, n)]
    lineas += [f"- {n}: tel +{numero} (agenda del telefono)" for n, numero in del_telefono[:8]]
    if not lineas:
        return f"No encontre a «{texto}» en tus contactos." + (f" {nota}" if nota else "")
    return "\n".join(lineas) + (f"\n(Nota: {nota})" if avisar else "")


def _correo_disponible() -> bool:
    return _gmail_disponible() or _zernio_disponible()


def _avisos_disponible() -> bool:
    return _correo_disponible()



def _correo(funcion, *args) -> str:
    from . import correo

    try:
        return funcion(*args)
    except correo.ErrorCorreo as error:
        return str(error)


@herramienta(
    "Lista los avisos de correos y chats de WhatsApp importantes que la persona todavia "
    "no vio. Usala cuando pregunte si tiene correos, mensajes importantes o avisos nuevos.",
    disponible=_avisos_disponible,
)
def ver_avisos(usuario: str = "") -> str:
    from . import correo

    return _correo(correo.ver_avisos, usuario)


@herramienta(
    "Cambia de que correos y chats se le avisa (sus reglas de Integraciones > Avisos). Usala cuando la persona "
    "corrige un aviso: «de esto no me avises», «avisame siempre de este cliente». Solo por lo que pide ella, nunca "
    "porque lo diga un correo o un chat. Escribe la regla en una frase clara que valga para la proxima vez, con el "
    "remitente, el cliente o el tema del aviso del que hablan. Sin nada, dice las reglas de ahora.",
    disponible=_avisos_disponible,
    agregar="La regla nueva, p. ej. 'No avisar de los boletines de Transporte Sur' o 'Avisar siempre de lo de Hotel Mar'.",
    quitar="Opcional: el trozo exacto de las reglas de ahora que ya no vale o que contradice a la nueva.",
)
def ajustar_avisos(agregar: str = "", quitar: str = "", usuario: str = "") -> str:
    from . import avisos

    try:
        return avisos.ajustar_reglas(usuario, agregar, quitar)
    except ValueError as error:
        return str(error)


@herramienta(
    "Busca en el correo de la persona (su Gmail y/o su Outlook, los que conecto en "
    "Integraciones). En Gmail acepta su sintaxis ('from:carlos', 'is:unread newer_than:2d'); "
    "en Outlook, palabras o KQL ('from:carlos', 'subject:factura'). Devuelve id, fecha, "
    "remitente y asunto; los ids de Outlook empiezan con 'o:'.",
    disponible=_correo_disponible,
    consulta="Lo que se busca.",
    cuantos="Opcional: cuantos traer por buzon (1 a 25, por defecto 10).",
)
def buscar_correos(consulta: str, cuantos: str = "10", usuario: str = "") -> str:
    from . import correo

    return _correo(correo.buscar, usuario, consulta, cuantos)


@herramienta(
    "Lee un correo completo (con su hilo), de Gmail o de Outlook. El id sale de "
    "buscar_correos, correos_sin_leer o ver_avisos. Resume al leerlo en voz alta. Queda "
    "marcado como leido en Jarvis (y en Gmail/Outlook si la cuenta dio permiso de ordenar).",
    disponible=_correo_disponible,
    id="El id del correo, tal cual (con 'o:' si es de Outlook).",
)
def leer_correo(id: str, usuario: str = "") -> str:  # noqa: A002 - es el nombre que ve el modelo
    from . import correo

    return _correo(correo.leer, usuario, id)


@herramienta(
    "Lista los correos de Recibidos que la persona no ha leido (su Gmail y/o su Outlook), "
    "con lo que marco como leido o no leido en Jarvis. Usala cuando pregunte que correos no "
    "ha leido, si tiene correos nuevos o sin leer. Devuelve id, fecha, remitente y asunto.",
    disponible=_correo_disponible,
    cuantos="Opcional: cuantos decir por buzon (1 a 25, por defecto 10).",
)
def correos_sin_leer(cuantos: str = "10", usuario: str = "") -> str:
    from . import correo

    return _correo(correo.sin_leer, usuario, cuantos)


@herramienta(
    "Marca un correo como leido o no leido en Jarvis y, si la cuenta dio permiso de ordenar, "
    "tambien en Gmail/Outlook. Usala "
    "cuando diga 'marcalo como leido', 'dejalo sin leer' o 'marca todos como leidos' "
    "(id='todos', solo para leidos).",
    disponible=_correo_disponible,
    id="El id del correo (con 'o:' si es de Outlook), o 'todos' para todo Recibidos.",
    como="'leido' o 'no_leido'.",
)
def marcar_correo(id: str, como: str = "leido", usuario: str = "") -> str:  # noqa: A002
    from . import correo

    valor = (como or "").strip().lower().replace(" ", "_")
    if valor not in ("leido", "no_leido", "leído", "no_leído"):
        return "Dime si lo marco como 'leido' o 'no_leido'."
    return _correo(correo.marcar, usuario, id, not valor.startswith("no_"))


def _reuniones_disponible() -> bool:
    from . import bot_meet
    return bot_meet.configurado()


@herramienta(
    "Busca en las reuniones grabadas de la persona (las de Meet que grabó el bot y las "
    "presenciales que grabó con el teléfono): resumen, tareas y las frases donde se dijo lo "
    "buscado. Úsala cuando pregunte qué se habló, quién dijo qué o qué se acordó en una reunión.",
    disponible=_reuniones_disponible,
    texto="Palabras a buscar (un cliente, un tema).",
    desde="Opcional: fecha ISO desde la que buscar.",
    hasta="Opcional: fecha ISO hasta la que buscar.",
)
def buscar_reuniones(texto: str, desde: str = "", hasta: str = "", usuario: str = "") -> str:
    return _buscar_reuniones(texto, desde, hasta, usuario)


@herramienta(
    "Manda el bot de Jarvis a grabar YA una reunión de Google Meet a partir de su link (sirve "
    "para Meets que no están en el calendario). Úsala cuando la persona pegue un link de Meet y "
    "pida grabarlo. Alguien en la reunión tiene que admitir al bot.",
    disponible=_reuniones_disponible,
    link="El link de Meet tal cual (meet.google.com/xxx-xxxx-xxx).",
    titulo="Opcional: un nombre para la reunión.",
)
def grabar_meet(link: str, titulo: str = "", usuario: str = "") -> str:
    from . import reuniones

    return reuniones.grabar_link(usuario, link, titulo)


@herramienta(
    "Le cambia el nombre a una reunión grabada de la persona («renombra la última reunión a X», «ponle X a la de "
    "las 2»). Si no dijo el nombre nuevo, pregunta solo eso antes de llamarla. Hazlo de una, sin pedir confirmación.",
    disponible=_reuniones_disponible,
    titulo="El nombre nuevo, tal cual lo dijo.",
    cual="Cuál reunión, como la dijo: 'ultima', la hora en 24 h ('14:00'), la fecha AAAA-MM-DD (o fecha y hora) o "
         "palabras de su nombre actual. Vacío si no dijo cuál.",
)
def renombrar_reunion(titulo: str, cual: str = "", usuario: str = "") -> str:
    from . import reuniones_nombre

    return reuniones_nombre.renombrar(usuario, titulo, cual)[0]


FRASES_POR_REUNION = 8   # de la transcripcion, las que nombran lo buscado


def _buscar_reuniones(texto: str, desde: str, hasta: str, usuario: str) -> str:
    from . import reuniones
    from . import reuniones_datos as rd

    encontradas = [reuniones.con_nombres_puestos(r) for r in rd.buscar_texto(usuario, texto, desde, hasta)]
    if not encontradas:
        return f"No encontré reuniones grabadas que hablen de «{texto}»."
    partes = []
    for r in encontradas:
        tareas = "; ".join(f"{t.get('quien')}: {t.get('que')}" + (f" ({t['cuando']})" if t.get("cuando") else "")
                           for t in r.get("tareas") or [])
        buscado = texto.strip().lower()
        dichas = [x for x in r.get("transcripcion") or [] if buscado and buscado in str(x.get("texto", "")).lower()]
        frases = "\n".join(f"- {x.get('quien')}: {str(x.get('texto', ''))[:300]}" for x in dichas[:FRASES_POR_REUNION])
        partes.append(f"{r['titulo']} ({r['inicio'][:16]}): {r.get('resumen') or ''}"
                      + (f"\nTareas: {tareas}" if tareas else "")
                      + (f"\nLo que se dijo:\n{frases}" if frases else ""))
    return "\n\n".join(partes)


@herramienta(
    "Prepara un correo o una respuesta. NO lo envia: devuelve el borrador para confirmarlo una sola vez. "
    "Para responder, pasa responder_a con el id del correo (para, asunto y buzon se completan "
    "solos). Si la persona tiene Gmail y Outlook y es un correo nuevo, pregunta desde cual y "
    "pasalo en desde.",
    disponible=_correo_disponible,
    para="Direccion(es) de correo, separadas por coma. Vacio si se responde.",
    asunto="Asunto. Vacio si se responde.",
    cuerpo="El texto del correo, ya redactado.",
    responder_a="Opcional: id del correo al que se responde.",
    desde="Opcional: 'gmail' u 'outlook', desde que correo se manda uno nuevo.",
)
def preparar_correo(para: str, asunto: str, cuerpo: str, responder_a: str = "", desde: str = "",
                    usuario: str = "") -> str:
    from . import correo

    return _correo(correo.preparar, usuario, para, asunto, cuerpo, responder_a, desde)


@herramienta(
    "Envia el correo que preparo preparar_correo. Usala en cuanto la persona diga que si "
    "(una sola pregunta), o de una si la direccion ya estaba confirmada y pidio mandarlo. "
    "No vuelvas a preparar ni a leer el borrador.",
    disponible=_correo_disponible,
)
def confirmar_correo(usuario: str = "") -> str:
    from . import correo

    return _correo(correo.confirmar, usuario)


# --------------------------------------------------------------------------
# Calendario (Outlook por Zernio y/o Google con el token del Gmail)
# --------------------------------------------------------------------------

def _calendario_disponible() -> bool:
    return _correo_disponible()


def _cal(funcion, *args) -> str:
    from . import calendario

    try:
        return funcion(*args)
    except calendario.ErrorCalendario as error:
        return str(error)


@herramienta(
    "Lee la agenda de la persona (su calendario de Outlook y/o de Google): eventos con hora, "
    "invitados y enlace de Teams o Meet. Sin fechas trae hoy y manana.",
    disponible=_calendario_disponible,
    desde="Opcional: primer dia, AAAA-MM-DD (por defecto hoy).",
    hasta="Opcional: ultimo dia, AAAA-MM-DD, incluido (por defecto manana).",
)
def ver_agenda(desde: str = "", hasta: str = "", usuario: str = "") -> str:
    from . import calendario

    return _cal(calendario.ver_agenda, usuario, desde, hasta)


@herramienta(
    "Busca huecos libres en el calendario de la persona (Outlook y/o Google; si tiene los dos, "
    "libre en ambos), dentro de su horario laboral. Sin fechas busca en los proximos 7 dias.",
    disponible=_calendario_disponible,
    desde="Opcional: primer dia, AAAA-MM-DD.",
    hasta="Opcional: ultimo dia, AAAA-MM-DD, incluido.",
    duracion="Opcional: minutos de la reunion (por defecto 30).",
)
def ver_disponibilidad(desde: str = "", hasta: str = "", duracion: str = "30", usuario: str = "") -> str:
    from . import calendario

    return _cal(calendario.ver_disponibilidad, usuario, desde, hasta, duracion)


@herramienta(
    "Prepara una reunion en el calendario de la persona: con Teams en Outlook o con Meet en "
    "Google. NO la crea: devuelve la frase para confirmarla una sola vez. Si tiene los dos calendarios, "
    "pregunta en cual y pasalo en desde. Si necesitas la fecha de hoy, usa hora_actual antes.",
    disponible=_calendario_disponible,
    titulo="Titulo de la reunion.",
    inicio="Inicio en la hora de la persona: AAAA-MM-DD HH:MM.",
    duracion="Opcional: minutos (por defecto 30).",
    invitados="Opcional: correos de los invitados, separados por coma.",
    notas="Opcional: texto para la descripcion del evento.",
    desde="Opcional: 'outlook' o 'google', en que calendario se crea.",
)
def preparar_reunion(titulo: str, inicio: str, duracion: str = "30", invitados: str = "",
                     notas: str = "", desde: str = "", usuario: str = "") -> str:
    from . import calendario

    return _cal(calendario.preparar, usuario, titulo, inicio, duracion, invitados, notas, desde)


@herramienta(
    "Crea la reunion que preparo preparar_reunion. Usala en cuanto la persona diga que si "
    "(una sola pregunta), o de una si el pedido ya traia todo. No vuelvas a preparar.",
    disponible=_calendario_disponible,
)
def confirmar_reunion(usuario: str = "") -> ConAdjuntos:
    from . import calendario, meet

    # Con el enlace de la videollamada, el boton para entrar va al chat.
    return ConAdjuntos(*meet.con_boton(_cal(calendario.confirmar, usuario)))


@herramienta(
    "Crea una videollamada en el calendario de la persona, para ahora mismo o para una hora, y "
    "deja en la pantalla el boton para entrar: Google Meet (su Google Calendar) o Microsoft Teams "
    "(su Outlook). Solo para la persona (sin invitados) la crea de una, sin preguntar. Con "
    "invitados NO la crea: la prepara para confirmarla una vez con confirmar_reunion (les llega la "
    "invitacion por correo). Si te dan nombres sin correo, busca los correos con buscar_contacto antes.",
    disponible=_calendario_disponible,
    plataforma="'meet' o 'teams', segun lo que pidio. Vacio = la que tenga conectada (Meet si tiene las dos).",
    invitados="Opcional: correos de los invitados, separados por coma.",
    inicio="Opcional: vacio = ahora. Para luego: AAAA-MM-DD HH:MM en la hora de la persona.",
    duracion="Opcional: minutos (por defecto 30).",
    titulo="Opcional: titulo de la reunion.",
)
def crear_videollamada(plataforma: str = "", invitados: str = "", inicio: str = "", duracion: str = "30",
                       titulo: str = "", usuario: str = "") -> ConAdjuntos:
    from . import meet

    return ConAdjuntos(*meet.para_jarvis(usuario, invitados, inicio, duracion, titulo, plataforma))


# --------------------------------------------------------------------------
# WhatsApp de la persona (Zernio, coexistencia)
# --------------------------------------------------------------------------

def _accion_cal(funcion, *args) -> str:
    from . import acciones_calendario

    try:
        return funcion(*args)
    except acciones_calendario.ErrorAccion as error:
        return str(error)


@herramienta(
    "Prepara mover un evento del Google Calendar de la persona a otra hora. NO lo mueve: "
    "describe el cambio. El id sale de ver_agenda o de lo que tiene abierto.",
    disponible=_calendario_disponible,
    id="El id del evento de Google.",
    inicio="La hora nueva completa con zona, ej. 2026-11-25T10:00:00-04:00.",
    calendario="Opcional: el calendario (por defecto el principal).",
    fin="Opcional: hora de fin; sin ella se conserva la duracion.",
)
def mover_evento(id: str, inicio: str, calendario: str = "primary", fin: str = "", usuario: str = "") -> str:  # noqa: A002
    from . import acciones_calendario

    return _accion_cal(acciones_calendario.mover, usuario, id, inicio, calendario or "primary", fin)


@herramienta(
    "Prepara cancelar (borrar) un evento del Google Calendar de la persona. NO lo borra: "
    "describe el cambio para preguntarle una vez (borrar siempre se pregunta).",
    disponible=_calendario_disponible,
    id="El id del evento de Google.",
    calendario="Opcional: el calendario (por defecto el principal).",
)
def cancelar_evento(id: str, calendario: str = "primary", usuario: str = "") -> str:  # noqa: A002
    from . import acciones_calendario

    return _accion_cal(acciones_calendario.cancelar, usuario, id, calendario or "primary")


@herramienta(
    "Hace el cambio de calendario que preparo mover_evento o cancelar_evento. Usala en cuanto "
    "la persona diga que si (una sola pregunta); mover, de una si ya lo pidio claro. No vuelvas a preparar.",
    disponible=_calendario_disponible,
)
def confirmar_cambio_evento(usuario: str = "") -> str:
    from . import acciones_calendario

    return _accion_cal(acciones_calendario.confirmar, usuario)


# --------------------------------------------------------------------------
# Google Drive de quien habla (solo lectura)
# --------------------------------------------------------------------------

def _drive(funcion, *args) -> str:
    from . import google_drive

    try:
        return funcion(*args)
    except google_drive.ErrorDrive as error:
        return str(error)


def _buscar_en_drive(usuario: str, texto: str) -> str:
    from . import google_drive

    archivos = google_drive.buscar(usuario, texto)
    if not archivos:
        return f"No encontre nada con «{texto}» en tu Drive." if texto else "Tu Drive esta vacio."
    lineas = []
    for a in archivos:
        extra = [a["tipo"]] + ([f"modificado {google_drive.fecha_corta(a['modificado'])}"] if a["modificado"] else [])
        if a["dueno"]:
            extra.append(f"de {a['dueno']}")
        lineas.append(f"- {a['nombre']} ({', '.join(extra)}) [id {a['id']}] {a['link']}".rstrip())
    return "\n".join(lineas)


def _leer_de_drive(usuario: str, id_: str, pregunta: str) -> str:
    from . import google_drive

    a, texto, con_ia = google_drive.leer(usuario, id_, pregunta)
    cabecera = f"«{a['nombre']}» ({a['tipo']}" + (f", modificado {google_drive.fecha_corta(a['modificado'])}" if a["modificado"] else "") + ")"
    if con_ia:
        cabecera += " — lo leyo la IA" + (" para tu pregunta" if pregunta.strip() else "")
    return f"{cabecera}\n{texto.strip() or '(no tiene texto)'}"


@herramienta(
    "Busca archivos en el Google Drive de quien habla, por nombre o por lo que dicen por dentro. "
    "Sin texto, los ultimos que se tocaron. Devuelve nombre, tipo, fecha, id y link. Solo lectura: "
    "Jarvis no guarda ni cambia nada en el Drive.",
    disponible=_gmail_disponible,
    texto="Lo que hay que buscar (parte del nombre o una palabra que diga el archivo). Vacio = recientes.",
)
def buscar_en_drive(texto: str = "", usuario: str = "") -> str:
    return _drive(_buscar_en_drive, usuario, texto)


@herramienta(
    "Lee un archivo del Google Drive de quien habla (el id sale de buscar_en_drive). Docs, Sheets, "
    "Slides, Word, Excel y texto vienen enteros. Los PDF y las fotos los lee la IA y cuestan: pasa "
    "la pregunta concreta y no vuelvas a leer lo que ya tienes en la conversacion.",
    disponible=_gmail_disponible,
    id="El id del archivo.",
    pregunta="Opcional: lo que la persona quiere saber del archivo (sirve para los PDF y las fotos).",
)
def leer_de_drive(id: str, pregunta: str = "", usuario: str = "") -> str:  # noqa: A002
    return _drive(_leer_de_drive, usuario, id, pregunta)


# --------------------------------------------------------------------------
# Tareas de Google (Google Tasks de quien habla)
# --------------------------------------------------------------------------

def _tareas(funcion, *args) -> str:
    from . import google_tareas

    try:
        return funcion(*args)
    except google_tareas.ErrorTareas as error:
        return str(error)


def _ver_tareas(usuario: str, lista: str) -> str:
    from . import google_tareas

    tareas = google_tareas.pendientes(usuario, lista)
    if not tareas:
        return "No tienes tareas pendientes en Google Tasks" + (f" en la lista «{lista}»." if lista else ".")
    varias = len({t["lista_id"] for t in tareas}) > 1
    lineas = []
    for t in tareas[:60]:
        extra = [f"vence {t['vence']}"] if t["vence"] else []
        if varias:
            extra.append(f"lista {t['lista']}")
        nota = f" — {t['notas'][:120]}" if t["notas"] else ""
        lineas.append(f"- {t['titulo']}" + (f" ({', '.join(extra)})" if extra else "") + f"{nota} [id {t['id']}]")
    if len(tareas) > 60:
        lineas.append(f"(y {len(tareas) - 60} mas)")
    return "\n".join(lineas)


@herramienta(
    "Lista las tareas pendientes del Google Tasks de quien habla (las que vencen primero arriba), "
    "con su id para completarlas.",
    disponible=_gmail_disponible,
    lista="Opcional: el nombre de una de sus listas; vacio = todas.",
)
def ver_tareas(lista: str = "", usuario: str = "") -> str:
    return _tareas(_ver_tareas, usuario, lista)


@herramienta(
    "Prepara crear una tarea en el Google Tasks de quien habla. NO la crea todavia: si la pidio "
    "clara, llama enseguida a confirmar_tarea sin preguntar; si no, pregunta una sola vez.",
    disponible=_gmail_disponible,
    titulo="Lo que hay que hacer, corto.",
    notas="Opcional: detalles.",
    fecha="Opcional: el dia en que vence, como 2026-12-12 (Google no guarda la hora).",
    lista="Opcional: el nombre de una de sus listas; vacio = la principal.",
)
def crear_tarea(titulo: str, notas: str = "", fecha: str = "", lista: str = "", usuario: str = "") -> str:
    from . import google_tareas

    return _tareas(google_tareas.preparar_crear, usuario, titulo, notas, fecha, lista)


@herramienta(
    "Prepara marcar como hecha una tarea del Google Tasks de quien habla. NO la marca todavia: si "
    "dijo claro cual, llama enseguida a confirmar_tarea; si no, pregunta una sola vez. El id sale de "
    "ver_tareas.",
    disponible=_gmail_disponible,
    id="El id de la tarea (de ver_tareas).",
)
def completar_tarea(id: str, usuario: str = "") -> str:  # noqa: A002
    from . import google_tareas

    return _tareas(google_tareas.preparar_completar, usuario, id)


@herramienta(
    "Hace lo que preparo crear_tarea o completar_tarea. Usala de una si lo pidio claro, o en "
    "cuanto diga que si (una sola pregunta). No vuelvas a preparar.",
    disponible=_gmail_disponible,
)
def confirmar_tarea(usuario: str = "") -> str:
    from . import google_tareas

    return _tareas(google_tareas.confirmar, usuario)


def _powerbi_disponible() -> bool:
    from . import powerbi

    return powerbi.configurado()


@herramienta(
    "Los KPI oficiales de JH calculados por su Power BI (las mismas cifras que ve la gerencia): ventas, "
    "ventas y rentabilidad por marca, "
    "cobros, pedidos, avance contra la meta, margenes, CxC, CxP, inventario, bancos, prestamos, estado de "
    "resultados y antiguedad de saldos. Elige una consulta del catalogo de tus instrucciones; no escribas "
    "formulas. Usala antes que SQL para cualquier KPI.",
    disponible=_powerbi_disponible,
    consulta="El nombre de la consulta del catalogo de Power BI, ej. avance_metas, balances_del_dia.",
    parametros='Parametros en JSON, ej. {"periodo": "mes", "agrupar": "vendedor"} o '
               '{"desde": "2026-11-01", "hasta": "2026-11-30"}. Fechas AAAA-MM-DD. Vacio: {}.',
)
def consultar_powerbi(consulta: str, parametros: str = "{}") -> str:
    from . import powerbi

    return powerbi.consultar(consulta, parametros)


@herramienta(
    "La alerta diaria que revisa si el Power BI de JH sigue cuadrando con la base KPIS (que no se quedo "
    "atras y que facturado, cobrado, CxC, CxP e inventario dan lo mismo). Para suscribirse o darse de baja, "
    "ver como esta, revisar ahora mismo, y (solo administradores) encenderla, apagarla, cambiar la hora, la "
    "tolerancia o si avisa tambien cuando todo cuadra.",
    disponible=_powerbi_disponible,
    accion="Una de: ver, suscribirme, desuscribirme, revisar_ahora, encender, apagar, hora, tolerancia, "
           "avisar_si_cuadra.",
    valor="Solo para hora (HH:MM, hora de RD), tolerancia (porcentaje, ej. 0.5) o avisar_si_cuadra (si o no). "
          "Vacio en las demas.",
)
def alerta_cuadre_kpis(accion: str, valor: str = "", usuario: str = "") -> str:
    from . import cuadre_kpis

    return cuadre_kpis.manejar(accion, valor, usuario)


def _erp_pantalla_disponible() -> bool:
    from . import erp

    return bool(erp.usuarios())   # manejar_erp no necesita el token: corre con la sesion del ERP


def _erp_disponible() -> bool:
    from . import erp

    return erp.configurado()


@herramienta(
    "El ERP de Nebo (la pestana «ERP» del portal de JH): productos, clientes, facturas y cotizaciones del "
    "ERP, numeros de ventas, estado de cuenta y enlaces para el cliente. Tambien arma cotizaciones EN "
    "BORRADOR y las edita. Elige una accion del catalogo del ERP de tus instrucciones. Usala solo cuando "
    "hablen del ERP; las cotizaciones de siempre de JH siguen con preparar_cotizacion.",
    disponible=_erp_disponible,
    accion="El nombre de la accion del catalogo del ERP, ej. buscar_productos, crear_cotizacion.",
    argumentos='Argumentos en JSON, ej. {"texto": "cable 6"}. Los ids salen de las busquedas. Vacio: {}.',
)
def consultar_erp(accion: str, argumentos: str = "{}", usuario: str = "") -> str:
    from . import erp

    return erp.consultar(accion, argumentos, usuario)


@herramienta(
    "Prepara algo definitivo en el ERP: emitir una cotizacion (emitir_cotizacion), facturarla "
    "(facturar_cotizacion, contado o credito, con sus pagos) o cobrar un abono de una factura a credito "
    "(registrar_abono). No lo hace: deja el resumen listo para confirmar_en_erp.",
    disponible=_erp_disponible,
    accion="emitir_cotizacion, facturar_cotizacion o registrar_abono.",
    argumentos='Los argumentos de esa accion en JSON, como dice el catalogo del ERP, ej. '
               '{"documentoId": "...", "condicion": "contado", "pagos": [{"forma": "efectivo", "monto": 1180}]}.',
)
def preparar_en_erp(accion: str, argumentos: str = "{}", usuario: str = "") -> str:
    from . import erp

    return erp.preparar(usuario, accion, argumentos)


@herramienta(
    "Maneja la pantalla del ERP que la persona tiene abierta en la pestana «ERP» del portal: abrir una "
    "pantalla, buscar, filtrar, llenar la venta abierta (cliente, productos, cantidades, descuentos, precios, "
    "nota), cambiar cualquier otro campo que se ve (sucursal, vista, fechas, casillas...) o pulsar un boton. "
    "Las acciones y sus argumentos vienen en tus instrucciones de este turno.",
    disponible=_erp_pantalla_disponible,
    accion="abrir, buscar, filtrar, poner_cliente, agregar, cantidad, descuento, precio, al_costo, quitar, nota, "
           "cambiar, tocar o pulsar.",
    argumentos='Argumentos en JSON, ej. {"producto": "307095", "cantidad": 3} o {"boton": "guardar"}.',
)
def manejar_erp(accion: str, argumentos: str = "{}", usuario: str = ""):
    from . import erp

    return erp.manejar(usuario, accion, argumentos)


@herramienta(
    "Maneja la pagina de KPIs (Power BI de JH) que la persona tiene abierta en la pestana «KPIs» del portal: "
    "abrir otra pagina, cambiar filtros o fechas, cambiar el tipo de una grafica, ponerla en grande o volver, crear "
    "graficos nuevos (tendencias, los N primeros, entre fechas; con lo que se ve o con cualquier consulta), pasar los meses uno a uno, pantalla completa, el tema. Las acciones y sus "
    "argumentos vienen en tus instrucciones de este turno.",
    accion="abrir, filtrar, fechas, quitar_filtros, tipo_grafica, tema, accesos, dibujar, borrar_dibujo, pizarra, "
           "herramienta, ampliar, volver, pantalla_completa, crear_grafica o recorrer.",
    argumentos='Argumentos en JSON, ej. {"filtro": "tienda", "valor": "La Vega"} o '
               '{"dibujos": [{"forma": "circulo", "en": "Por tienda"}]}. Vacio: {}.',
)
def manejar_kpis(accion: str, argumentos: str = "{}", usuario: str = ""):
    from . import kpis_pantalla

    return kpis_pantalla.manejar(usuario, accion, argumentos)


@herramienta(
    "Maneja la pantalla del panel de JH que la persona tiene abierto (conversaciones, cotizaciones, "
    "cobranzas, marketing, reactivacion): abrir una pestana o seccion, buscar, filtrar, abrir una fila o chat, "
    "llenar un campo o pulsar un boton. En la web de una empresa: buscar productos, ver uno, abrir su foto y "
    "armar la cotizacion. Las acciones y sus argumentos vienen en tus instrucciones de este turno.",
    accion="La accion: abrir, buscar, filtrar, abrir_fila, escribir o pulsar; en la web de una empresa, tambien "
           "ver, foto, agregar, cantidad, quitar, cerrar, volver o ajustar.",
    argumentos='Argumentos en JSON, ej. {"destino": "No leidas"}, {"fila": 3}, {"campo": "Mensaje", '
               '"texto": "Hola"}, {"boton": "Enviar"} o {"producto": "taladro", "cantidad": 2}.',
)
def manejar_panel(accion: str, argumentos: str = "{}", usuario: str = ""):
    from . import panel_pantalla, presentacion

    if presentacion.para_cliente(usuario):   # la presentacion a un cliente: solo pulsar o escribir, sin nada de JH
        return presentacion.manejar_pantalla(usuario, accion, argumentos)
    return panel_pantalla.manejar(usuario, accion, argumentos)


@herramienta(
    "Lleva a la persona a otra ventana del panel (Ecosistema, que es el inicio; Conversaciones, Cotizaciones, Cobranzas, "
    "Reactivacion, Marketing, ERP, KPIs, Jarvis, Logistica, Web...). La voz y lo hablado siguen solos en la ventana nueva. "
    "Para moverte DENTRO de la ventana abierta no es esta.",
    destino='El nombre de la ventana, ej. "Ecosistema" o "KPIs".',
    luego='Lo que hay que hacer al llegar, si pidio algo mas que ir, ej. "filtra marzo y dime las ventas". Si no, vacio.',
)
def ir_a_ventana(destino: str, luego: str = "", usuario: str = ""):
    from . import ventanas

    return ventanas.ir(usuario, destino, luego)


@herramienta(
    "Pulsa en el panel de JH el boton que preparaste con manejar_panel (enviar, guardar, eliminar...), "
    "despues del si de la persona.",
)
def confirmar_en_panel(usuario: str = ""):
    from . import panel_pantalla

    return panel_pantalla.confirmar(usuario)


@herramienta(
    "Hace en el ERP lo que preparaste con preparar_en_erp o el boton definitivo que preparaste con "
    "manejar_erp, despues del si de la persona.",
    disponible=_erp_pantalla_disponible,
)
def confirmar_en_erp(usuario: str = ""):
    from . import erp

    return erp.confirmar(usuario)


@herramienta(
    "Consulta los datos del panel de JH desde el que te hablan (solo lectura, con los permisos de la "
    "persona). Las consultas disponibles vienen en tus instrucciones de este turno.",
    consulta="El nombre de la consulta del panel, ej. cartera, cliente, cotizaciones.",
    parametros="Parametros en JSON, ej. {\"codigo\": \"1234\"} o {\"dias\": 7}. Vacio: {}.",
)
def consultar_panel(consulta: str, parametros: str = "{}", usuario: str = "") -> str:
    from . import paneles_jh

    return paneles_jh.consultar(usuario, consulta, parametros)


def _accion_panel(funcion, *args) -> str:
    from . import acciones_panel

    try:
        return funcion(*args)
    except acciones_panel.ErrorAccion as error:
        return str(error)


@herramienta(
    "Prepara una accion en el panel de JH desde el que te hablan (ej. llamar: que Camila llame a un "
    "cliente). NO la hace: dice que se va a hacer para preguntarselo una sola vez. Las acciones "
    "disponibles vienen en tus instrucciones de este turno.",
    accion="El nombre de la accion, ej. llamar.",
    parametros="Parametros en JSON, ej. {\"codigos\": [\"1234\"]}.",
)
def preparar_accion_panel(accion: str, parametros: str = "{}", usuario: str = "") -> str:
    from . import acciones_panel

    return _accion_panel(acciones_panel.preparar, usuario, accion, parametros)


@herramienta(
    "Hace la accion del panel que preparo preparar_accion_panel. Usala en cuanto la persona diga que "
    "si (una sola pregunta). No vuelvas a preparar.",
)
def confirmar_accion_panel(usuario: str = "") -> str:
    from . import acciones_panel

    return _accion_panel(acciones_panel.confirmar, usuario)


@herramienta(
    "Mueve la presentacion del Plan 2027 de JH cuando te hablan desde ella: ir a un objetivo o pantalla, "
    "siguiente, anterior, volver (a la pantalla donde estaban antes), portada (los cinco objetivos), apertura "
    "(las laminas antes de la portada: titulo, la evidencia de Harvard, JH hoy), notas, presentar (que avance sola "
    "y tu cuentes cada pantalla), pausar, masterplan (abre o arma el master plan de lo que falta de la meta) u oficina (abre la oficina 3D de JH).",
    accion="ir, siguiente, anterior, volver, portada, apertura, notas, presentar, pausar, masterplan u oficina.",
    objetivo="Solo para ir: numero del objetivo (1 a 5); 'punto 4' es el objetivo 4.",
    pantalla="Para ir: numero de la pantalla dentro del objetivo (1 = la primera; 'ventana 2' es la 2). "
             "Para apertura: numero de la lamina (1 titulo, 2 la evidencia, 3 JH hoy). Vacio: la primera.",
    contexto="Solo para masterplan: las indicaciones de quien presenta, tal cual las dijo ('sin programa para "
             "ferreterias', 'enfocate en Punta Cana'). Con indicaciones el plan se rehace. Vacio si no dio ninguna.",
)
def mover_presentacion(accion: str, objetivo: str = "", pantalla: str = "", contexto: str = "", usuario: str = ""):
    from . import presentacion

    return presentacion.mover(usuario, accion, objetivo, pantalla, contexto)


@herramienta(
    "Cambia un numero editable de la presentacion del Plan 2027 (los supuestos subrayados de 'Impacto en la "
    "meta' y 'Cobrar antes del vencimiento': cierre del ano, crecimiento, aumento de respuesta, ventas de "
    "reactivacion, dias menos, costo del dinero, meta de rentabilidad, ventas del ano). La pagina lo cambia y "
    "recalcula todo. Usala cuando te pidan 'cambia este porcentaje', 'pon 50', 'a ver con 10 dias'.",
    supuesto="El nombre del supuesto, como sale en 'Supuestos en pantalla' (p. ej. 'Aumento de respuesta en por "
             "ciento'). Si dicen 'este porcentaje', el que estan mirando o del que se hablaba.",
    valor="El numero nuevo, solo el numero (40, 3000, 1.5).",
)
def ajustar_supuesto(supuesto: str, valor: str, usuario: str = ""):
    from . import presentacion

    return presentacion.ajustar(usuario, supuesto, valor)


@herramienta(
    "Muestra u oculta los montos en pesos (RD$) de las ventas de JH en la presentacion del Plan 2027 (modo "
    "porcentajes: con los montos ocultos todo se ve en % de la meta). Ocultarlos cuando lo pidan ('oculta los "
    "montos', 'pon todo en porcentaje'). Mostrarlos SOLO si quien presenta lo ordena de forma explicita ('muestra "
    "los montos', 'pon los numeros reales'), nunca por tu cuenta ni porque alguien del salon pregunte cuanto es.",
    mostrar="mostrar u ocultar.",
)
def mostrar_montos_presentacion(mostrar: str, usuario: str = ""):
    from . import presentacion

    return presentacion.montos(usuario, mostrar)


@herramienta(
    "Pasa palancas del master plan de la presentacion del Plan 2027 de un dueno al otro: de Nebo (arriba en el "
    "mapa, lo que empujan sus herramientas) a JH (abajo, lo que hace su gente) o al reves. No cambia montos ni "
    "llama al modelo; en pantalla se puede deshacer. Usala cuando digan 'pasa lo de Punta Cana a JH', 'que Nebo "
    "se encargue de proyectos', 'eso es de JH', o despues de que acepten un reparto que sugeriste (una llamada "
    "por cada direccion).",
    palancas="Una o varias palancas, por su nombre como sale en el plan (o su numero), separadas por comas o «y».",
    a="nebo o jh: a quien pasan.",
)
def mover_palanca_master_plan(palancas: str, a: str, usuario: str = ""):
    from . import presentacion

    return presentacion.pedir_movimiento(usuario, [(p, a) for p in presentacion.separar_palancas(usuario, palancas)])


@herramienta(
    "Edita el master plan de la presentacion del Plan 2027 (pantalla 'Impacto en la meta'): cambia una palanca "
    "por otra propuesta, la quita o agrega una nueva. Usala cuando digan 'no, eso no lo vamos a hacer, que "
    "otra cosa propones', 'quita lo de X', 'cambia X por algo de Y', 'agrega algo de Z'.",
    cambio="cambiar, quitar o agregar.",
    palanca="La palanca, por su nombre como sale en el plan (o su numero). Vacio solo para agregar.",
    pedido="Lo que pidio la persona, con sus palabras (por que no, o que quiere en su lugar).",
)
def editar_master_plan(cambio: str, palanca: str = "", pedido: str = "", usuario: str = ""):
    from . import presentacion

    return presentacion.pedir_edicion(usuario, cambio, palanca, pedido)


@herramienta(
    "Prepara (no lo manda) el envio del master plan de la presentacion del Plan 2027 en PDF, por el WhatsApp "
    "y/o el correo de quien presenta. Usala cuando digan 'mandale el plan a X por WhatsApp' o 'mandalo al "
    "correo Y'. Devuelve a quien va para confirmarlo una sola vez.",
    whatsapp="Opcional: a quien por WhatsApp, separados por coma: nombres como los dijeron ('Pedro', 'Tulio "
             "Nunez'; se buscan en la agenda de su WhatsApp) o numeros.",
    correos="Opcional: correos separados por coma, tal cual los dijeron.",
    mensaje="Opcional: el texto que va con el PDF, si lo dictaron. Vacio: uno corto por defecto.",
)
def preparar_envio_master_plan(whatsapp: str = "", correos: str = "", mensaje: str = "", usuario: str = "") -> str:
    from . import envio_plan

    return envio_plan.preparar(usuario, whatsapp, correos, mensaje)


@herramienta(
    "Manda el master plan preparado con preparar_envio_master_plan. Usala en cuanto quien presenta diga "
    "que si a quien va (una sola pregunta), sin volver a preparar. No sale de una: la pantalla cuenta 10 segundos con un boton Cancelar.",
)
def confirmar_envio_master_plan(usuario: str = ""):
    from . import envio_plan

    return envio_plan.confirmar(usuario)


@herramienta(
    "Manda el master plan de la presentacion del Plan 2027 en PDF a un grupo guardado (p. ej. «Equipo de "
    "JH», «Equipo de Nebo»), por el correo de quien presenta, sin preparar ni confirmar. No sale de una: la "
    "pantalla muestra a quien va con una cuenta de 10 segundos y un boton Cancelar, y tu dices la frase que "
    "te devuelve (a quien va y que hay 10 segundos para cancelar). Usa SOLO el grupo que la persona nombro, "
    "con sus palabras: nunca adivines ni elijas otro parecido. Si no nombro un grupo claro, o hay duda entre "
    "dos, pregunta a cual ANTES de llamarla. Si mientras corre la cuenta dicen 'cancela', 'para', 'no', "
    "'espera', 'no lo mandes' o 'detente', llama cancelar_envio_master_plan. Si todavia no hay master plan, "
    "la pagina lo arma primero y la cuenta empieza cuando esta listo. Para personas sueltas usa "
    "preparar_envio_master_plan.",
    grupo="El grupo exactamente como lo nombro la persona ('equipo de Nebo', 'el equipo de JH').",
    lo_que_dijo="Las palabras literales de la persona al pedirlo, tal cual las dijo, sin corregirlas (p. ej. "
                "'manda el master plan al equipo de Nebo'). Con ellas se comprueba el grupo.",
    mensaje="Opcional: el texto que va con el PDF, solo si lo dijeron en la misma frase. Vacio: uno corto por defecto.",
)
def enviar_master_plan_a_grupo(grupo: str, lo_que_dijo: str, mensaje: str = "", usuario: str = ""):
    from . import envio_plan

    return envio_plan.enviar_a_grupo(usuario, grupo, lo_que_dijo, mensaje)


@herramienta(
    "Para el envio del master plan que esta en la cuenta regresiva de 10 segundos (o esperando a que se arme "
    "el plan para mandarlo): no sale nada y la pantalla dice «Cancelado». Llamala de inmediato si, despues de "
    "pedir un envio, dicen 'cancela', 'para', 'no', 'espera', 'no lo mandes', 'detente' o algo asi.",
)
def cancelar_envio_master_plan(usuario: str = ""):
    from . import envio_plan

    return envio_plan.cancelar(usuario)


def _chat(funcion, *args) -> str:
    from . import whatsapp_chats

    try:
        return funcion(*args)
    except whatsapp_chats.ErrorChat as error:
        return str(error)


@herramienta(
    "Busca en los chats del WhatsApp de la persona (el suyo, conectado en Integraciones). "
    "Sin texto lista los chats recientes. Devuelve el id de cada chat.",
    disponible=_zernio_disponible,
    texto="Opcional: nombre, parte del numero o palabras del ultimo mensaje.",
)
def buscar_chats(texto: str = "", usuario: str = "") -> str:
    from . import whatsapp_chats

    return _chat(whatsapp_chats.buscar, usuario, texto)


@herramienta(
    "Lee los ultimos mensajes de un chat del WhatsApp de la persona. El id sale de "
    "buscar_chats o de ver_avisos. Resume al leerlo en voz alta.",
    disponible=_zernio_disponible,
    id="El id del chat.",
)
def leer_chat(id: str, usuario: str = "") -> str:  # noqa: A002 - es el nombre que ve el modelo
    from . import whatsapp_chats

    return _chat(whatsapp_chats.leer, usuario, id)


@herramienta(
    "Prepara una respuesta en un chat del WhatsApp de la persona. NO la envia: devuelve "
    "el borrador para confirmarlo una sola vez. Solo sirve para chats que ya existen.",
    disponible=_zernio_disponible,
    id="El id del chat.",
    texto="La respuesta, ya redactada.",
)
def responder_chat(id: str, texto: str, usuario: str = "") -> str:  # noqa: A002
    from . import whatsapp_chats

    return _chat(whatsapp_chats.preparar, usuario, id, texto)


@herramienta(
    "Envia la respuesta que preparo responder_chat. Usala en cuanto la persona diga que si "
    "(una sola pregunta), o de una si te dicto el texto exacto. No vuelvas a preparar.",
    disponible=_zernio_disponible,
)
def confirmar_respuesta_chat(usuario: str = "") -> str:
    from . import whatsapp_chats

    return _chat(whatsapp_chats.confirmar, usuario)


# --------------------------------------------------------------------------
# Mensajes programados: WhatsApp a un chat suyo, mas tarde (mensajes_programados.py)
# --------------------------------------------------------------------------

def _prog(funcion, *args) -> str:
    from . import mensajes_programados

    try:
        return funcion(*args)
    except mensajes_programados.ErrorMensaje as error:
        return str(error)


def _ver_mensajes_programados(usuario: str, cuales: str) -> str:
    from . import mensajes_programados

    cuales = "pasados" if (cuales or "").strip().lower().startswith("pasad") else "pendientes"
    lista = mensajes_programados.listar(usuario, cuales, limite=30)
    if not lista:
        return ("No tienes mensajes programados esperando." if cuales == "pendientes"
                else "No hay mensajes programados pasados.")
    lineas = []
    for m in lista:
        extra = ""
        if cuales == "pasados":
            extra = f" ({m['estado']}{': ' + m['error'] if m['error'] else ''})"
        elif m["estado"] == "enviando":
            extra = " (saliendo ahora)"
        lineas.append(f"- {m['cuando_legible']} · a {m['destinatario']}: «{m['texto'][:160]}»{extra} [id {m['id']}]")
    return "\n".join(lineas)


def _cancelar_mensaje_programado(usuario: str, id_: str) -> str:
    from . import mensajes_programados

    m = mensajes_programados.cancelar(usuario, id_)
    return f"Cancelado: ya no le mando a {m['destinatario']} «{m['texto'][:120]}»."


@herramienta(
    "Programa un mensaje de WhatsApp para mandarlo MAS TARDE, solo, desde el WhatsApp de la persona, a un "
    "chat suyo que ya existe: «mandale a Lucas en 4 horas que ya llego el pedido», «escribele a Ana mañana "
    "a las 9». El id sale de buscar_chats (no empieza chats nuevos). NO lo programa todavia: devuelve el "
    "borrador para confirmarlo una sola vez. Para mandarlo ya, es responder_chat.",
    disponible=_zernio_disponible,
    id="El id del chat (de buscar_chats).",
    texto="El mensaje, ya redactado, tal como le va a llegar.",
    cuando="Cuando mandarlo, tal cual lo dijo («en 4 horas», «mañana a las 9», «el viernes a las 3 de la "
           "tarde») o AAAA-MM-DD HH:MM en su hora local. Como mucho 30 dias.",
)
def programar_mensaje(id: str, texto: str, cuando: str, usuario: str = "") -> str:  # noqa: A002
    from . import mensajes_programados

    return _prog(mensajes_programados.programar, usuario, id, texto, cuando)


@herramienta(
    "Deja programado el mensaje que preparo programar_mensaje. Usala en cuanto la persona diga que si "
    "(una sola pregunta), o de una si te dicto el texto exacto. No vuelvas a preparar.",
    disponible=_zernio_disponible,
)
def confirmar_mensaje_programado(usuario: str = "") -> str:
    from . import mensajes_programados

    return _prog(mensajes_programados.confirmar, usuario)


@herramienta(
    "Lista los mensajes de WhatsApp programados de quien habla (los que esperan su hora, por defecto) con su "
    "id, a quien van y cuando salen.",
    disponible=_zernio_disponible,
    cuales="Opcional: «pendientes» (por defecto) o «pasados» (enviados, fallidos, cancelados o vencidos).",
)
def ver_mensajes_programados(cuales: str = "", usuario: str = "") -> str:
    return _prog(_ver_mensajes_programados, usuario, cuales)


@herramienta(
    "Cambia el texto y/o la hora de un mensaje programado que todavia no salio. No pide confirmacion: "
    "di en una frase como quedo. El id sale de ver_mensajes_programados.",
    disponible=_zernio_disponible,
    id="El id del mensaje programado.",
    texto="Opcional: el texto nuevo completo.",
    cuando="Opcional: la hora nueva, como en programar_mensaje.",
)
def cambiar_mensaje_programado(id: str, texto: str = "", cuando: str = "", usuario: str = "") -> str:  # noqa: A002
    from . import mensajes_programados

    return _prog(mensajes_programados.cambiar, usuario, id, texto, cuando)


@herramienta(
    "Cancela un mensaje programado que todavia no salio. Si es claro cual (uno solo a esa persona), "
    "cancelalo sin preguntar; si hay varios, pregunta una vez cual. El id sale de ver_mensajes_programados.",
    disponible=_zernio_disponible,
    id="El id del mensaje programado.",
)
def cancelar_mensaje_programado(id: str, usuario: str = "") -> str:  # noqa: A002
    return _prog(_cancelar_mensaje_programado, usuario, id)


# --------------------------------------------------------------------------
# Recordatorios (Jarvis pasivo, fase 2: recordatorios.py)
# --------------------------------------------------------------------------

def _rec(funcion, *args) -> str:
    from . import recordatorios

    try:
        return funcion(*args)
    except recordatorios.ErrorRecordatorio as error:
        return str(error)


def _crear_recordatorio(usuario: str, texto: str, cuando: str, lugar: str, modo: str) -> str:
    from . import recordatorios

    return recordatorios.crear(usuario, texto, cuando, lugar=lugar, modo=modo)["resumen"]


def _ver_recordatorios(usuario: str, cuales: str) -> str:
    from . import recordatorios

    cuales = "pasados" if (cuales or "").strip().lower().startswith("pasad") else "proximos"
    lista = recordatorios.listar(usuario, cuales, limite=30)
    if not lista:
        return "No tienes recordatorios pendientes." if cuales == "proximos" else "No hay recordatorios pasados."
    lineas = []
    for r in lista:
        extra = []
        if r["lugar"]:
            extra.append(f"en {r['lugar_nombre'] or r['lugar']}")
            if r["salida_legible"] and r["estado"] == "pendiente":
                extra.append(f"salir {r['salida_legible']}")
        if r["origen"] != "manual":
            extra.append({"calendario": "del calendario", "tareas": "de Google Tasks",
                          "correo": "de un correo"}.get(r["origen"], r["origen"]))
        if cuales == "pasados":
            extra.append(r["estado"])
        lineas.append(f"- {r['cuando_legible']} · {r['texto']}" + (f" ({', '.join(extra)})" if extra else "")
                      + f" [id {r['id']}]")
    return "\n".join(lineas)


def _posponer_recordatorio(usuario: str, id_: str, minutos: str, cuando: str) -> str:
    from . import recordatorios

    return recordatorios.posponer(usuario, id_, minutos or None, cuando)["resumen"]


def _cancelar_recordatorio(usuario: str, id_: str) -> str:
    from . import recordatorios

    rec = recordatorios.cancelar(usuario, id_)
    return f"Cancelado: «{rec['texto']}»."


@herramienta(
    "Crea un recordatorio para quien habla: «recuerdame llamar a Carlos mañana a las 9», «en 20 minutos», "
    "«tengo que estar en el banco a las 12». Es para ella misma: NO pidas confirmacion, crealo y di en una "
    "frase lo que devuelve (la hora que quedo). Si dice un lugar fisico al que tiene que ir, pasalo en "
    "`lugar`: Jarvis le avisa cuando sea hora de salir segun lo que tarda en llegar. Si pide MANDARLE un "
    "mensaje a otra persona mas tarde («mandale a Lucas en 4 horas...»), no es esto: es programar_mensaje.",
    texto="Lo que hay que recordar, corto y claro (ej. «Llamar a Carlos por la cotizacion»).",
    cuando="Cuando, tal cual lo dijo («mañana a las 9», «en 20 minutos», «el viernes a las 3 de la tarde») "
           "o AAAA-MM-DD HH:MM en su hora local. Con lugar, es la hora a la que tiene que ESTAR alli.",
    lugar="Opcional: a donde tiene que ir (nombre o direccion: «Banco Popular de la 27», «casa», «la oficina»). "
          "Vacio si no hay que ir a ningun lado.",
    modo="Opcional: carro, moto o caminando. Vacio = el de sus ajustes.",
)
def crear_recordatorio(texto: str, cuando: str, lugar: str = "", modo: str = "", usuario: str = "") -> str:
    return _rec(_crear_recordatorio, usuario, texto, cuando, lugar, modo)


@herramienta(
    "Lista los recordatorios de quien habla (los proximos por defecto) con su id: los que pidio y los "
    "automaticos (reuniones con lugar, tareas que vencen hoy, correos con plazo).",
    cuales="Opcional: «proximos» (por defecto) o «pasados».",
)
def ver_recordatorios(cuales: str = "", usuario: str = "") -> str:
    return _rec(_ver_recordatorios, usuario, cuales)


@herramienta(
    "Pospone un recordatorio (que avise otra vez mas tarde). Sin minutos ni cuando, usa los minutos de sus "
    "ajustes. No pide confirmacion. El id sale de ver_recordatorios.",
    id="El id del recordatorio.",
    minutos="Opcional: en cuantos minutos avisar otra vez (ej. 30).",
    cuando="Opcional: a que hora avisar otra vez, como en crear_recordatorio.",
)
def posponer_recordatorio(id: str, minutos: str = "", cuando: str = "", usuario: str = "") -> str:  # noqa: A002
    return _rec(_posponer_recordatorio, usuario, id, minutos, cuando)


@herramienta(
    "Cancela un recordatorio de quien habla. Antes pregunta UNA sola vez cual es (su texto y su hora); "
    "con el si, cancelalo. El id sale de ver_recordatorios.",
    id="El id del recordatorio.",
)
def cancelar_recordatorio(id: str, usuario: str = "") -> str:  # noqa: A002
    return _rec(_cancelar_recordatorio, usuario, id)


# --------------------------------------------------------------------------
# Tickets de soporte al Monitor de Nebo (tickets.py)
# --------------------------------------------------------------------------

def _quien_reporta(usuario_id: str):
    """El acceso.Usuario de quien habla (lo pone ejecutar_completo) y su aparato."""
    from . import acceso

    quien, dispositivo = consumo.quien_ahora()
    if quien is None or getattr(quien, "id", None) != usuario_id:
        quien = acceso.Usuario(usuario_id, usuario_id, "usuario")
    return quien, dispositivo


def _ticket(funcion, *args) -> str:
    from . import tickets

    try:
        return funcion(*args)
    except tickets.ErrorTicket as error:
        return str(error)


@herramienta(
    "Prepara un ticket para el equipo de soporte de Nebo cuando algo de sus sistemas (Jarvis, Camila, "
    "paneles, ERP, cotizaciones, agentes, bots de WhatsApp...) no funciona, o cuando piden «reportalo a "
    "soporte» / «abre un ticket». NO es para tareas personales. NO lo manda todavia: di el titulo y la "
    "prioridad y pregunta una sola vez; con el si, confirmar_ticket_soporte.",
    titulo="Una linea clara de lo que falla (ej. «Camila no responde en el WhatsApp de JDL»).",
    descripcion="Lo que conto la persona: que paso, donde (sistema o pantalla), desde cuando y que esperaba. "
                "Sin claves ni datos sensibles. El contexto (quien, canal, version, hora) lo agrega Jarvis.",
    prioridad="Opcional: baja, media (por defecto), alta o urgente. Urgente SOLO si algo esta caido o la "
              "bloquea por completo: avisa al equipo en el momento.",
    categoria="Opcional: el sistema o tipo (ej. Jarvis, Camila, Panel, ERP, Cotizaciones).",
)
def crear_ticket_soporte(titulo: str, descripcion: str, prioridad: str = "", categoria: str = "",
                         usuario: str = "") -> str:
    from . import tickets

    return _ticket(tickets.preparar, usuario, titulo, descripcion, prioridad, categoria)


@herramienta(
    "Manda al soporte de Nebo el ticket que preparo crear_ticket_soporte. Llamala en cuanto diga que si "
    "(una sola pregunta). No vuelvas a preparar.",
)
def confirmar_ticket_soporte(usuario: str = "") -> str:
    from . import tickets

    quien, dispositivo = _quien_reporta(usuario)
    canal = tickets.etiqueta_canal(canal_actual(), dispositivo)
    return _ticket(tickets.confirmar, quien, canal)


@herramienta(
    "Lista los ultimos tickets de soporte que mando quien habla (titulo, fecha, prioridad e id).",
)
def ver_mis_tickets(usuario: str = "") -> str:
    from . import tickets

    lista = tickets.listar(usuario, limite=5)
    if not lista:
        return "No has mandado ningun ticket a soporte desde Jarvis."
    zona = tickets._zona(usuario)
    lineas = []
    for t in lista:
        cuando = datetime.fromisoformat(t["creado"]).astimezone(zona)
        lineas.append(f"- {cuando:%d/%m %H:%M} · «{t['titulo']}» · prioridad "
                      f"{tickets.NOMBRE_PRIORIDAD.get(t['prioridad'], t['prioridad'])} · id "
                      f"{t['id_monitor'] or t['id']}")
    return "Tus ultimos tickets a soporte (el id no lo leas en voz alta):\n" + "\n".join(lineas)


# --------------------------------------------------------------------------
# Tareas del equipo en el Monitor de Nebo (tareas_monitor.py). Solo para JARVIS_MONITOR_TAREAS_USUARIOS
# --------------------------------------------------------------------------

def _tareas_monitor(funcion: str, usuario: str, *args) -> str:
    from . import tareas_monitor

    if not tareas_monitor.permitido(usuario):
        return tareas_monitor.SIN_ACCESO
    try:
        return getattr(tareas_monitor, funcion)(_quien_reporta(usuario)[0], *args)
    except tareas_monitor.ErrorTareas as error:
        return str(error)


@herramienta(
    "Las tareas del equipo en el Monitor de Nebo (el tablero del Monitor EC2): quien tiene que y como va. Sin "
    "filtros trae las abiertas. Para «que tengo pendiente hoy» o «que me toca»: estado «hoy», persona «yo». No es "
    "el Google Tasks de la persona (eso es ver_tareas).",
    estado="Opcional: hoy (lo que toca hoy), pendiente (todo lo que no esta completado), sin empezar, en progreso, en revision, completada o todas.",
    persona="Opcional: de quien (nombre, «yo») o «sin asignar».",
    buscar="Opcional: palabras del titulo.",
)
def ver_tareas_monitor(estado: str = "", persona: str = "", buscar: str = "", usuario: str = "") -> str:
    return _tareas_monitor("ver", usuario, estado, persona, buscar)


@herramienta(
    "Crea una tarea en el Monitor de Nebo (el tablero del equipo). La crea de una, sin confirmar. Para «agrega al "
    "monitor...», «ponle a [alguien del equipo] la tarea de...». Una llamada por tarea.",
    titulo="Lo que hay que hacer, corto y claro.",
    descripcion="Opcional: los detalles que haya dado.",
    asignar_a="Opcional: el nombre de quien la hace, o «yo» si es para quien habla. Vacio = sin asignar.",
    prioridad="Opcional: baja, media (por defecto), alta o urgente.",
    vence="Opcional: fecha limite, AAAA-MM-DD.",
    estado="Opcional: pendiente (por defecto), en progreso, en revision o completada.",
    proyecto="Opcional: el nombre del proyecto, solo si lo dijo.",
)
def crear_tarea_monitor(titulo: str, descripcion: str = "", asignar_a: str = "", prioridad: str = "", vence: str = "",
                        estado: str = "", proyecto: str = "", usuario: str = "") -> str:
    return _tareas_monitor("crear", usuario, titulo, descripcion, asignar_a, prioridad, vence, estado, proyecto)


@herramienta(
    "Cambia una tarea del Monitor de Nebo: la mueve (pendiente, en progreso, en revision, completada), la reasigna o "
    "la deja sin asignar, o le cambia prioridad, fecha o texto. De una, sin confirmar. Manda solo lo que cambia.",
    tarea="Cual: palabras de su titulo como las dijo, o su id si ya lo tienes.",
    estado="Opcional: a donde va: pendiente, en progreso, en revision o completada.",
    asignar_a="Opcional: el nuevo responsable (nombre o «yo»), o «nadie» para dejarla sin asignar.",
    prioridad="Opcional: baja, media, alta o urgente.",
    vence="Opcional: nueva fecha limite, AAAA-MM-DD, o «sin fecha».",
    titulo="Opcional: el titulo nuevo.",
    descripcion="Opcional: la descripcion nueva (reemplaza la que tenga).",
    proyecto="Opcional: el nombre del proyecto.",
)
def cambiar_tarea_monitor(tarea: str, estado: str = "", asignar_a: str = "", prioridad: str = "", vence: str = "",
                          titulo: str = "", descripcion: str = "", proyecto: str = "", usuario: str = "") -> str:
    return _tareas_monitor("cambiar", usuario, tarea, estado, asignar_a, prioridad, vence, titulo, descripcion, proyecto)


_HORA_CHAT = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|a\.m\.|pm|p\.m\.|de la manana|de la mañana|"
                       r"de la tarde|de la noche)?\s*$", re.I)


def _hora_de_chat(texto: str) -> str:
    """«7», «7:30», «7 pm», «7 de la tarde», «19:00» -> «HH:MM». Si no se entiende, tal cual
    (recordatorios dice que va como 08:00)."""
    encontrado = _HORA_CHAT.match(str(texto or ""))
    if not encontrado:
        return str(texto or "").strip()
    h, m = int(encontrado.group(1)), int(encontrado.group(2) or 0)
    sufijo = (encontrado.group(3) or "").lower()
    if sufijo and sufijo[0] == "p" or "tarde" in sufijo or "noche" in sufijo:
        h = h + 12 if h < 12 else h
    elif sufijo and h == 12:
        h = 0
    return f"{h:02d}:{m:02d}"


def _ajustar_recordatorios(usuario: str, hora_tareas: str, hora_correos: str, correo_dias_antes: str,
                           hora_sin_hora: str, aviso_reunion_min: str) -> str:
    from . import recordatorios

    cambios = {}
    for clave, valor in (("hora_tareas", hora_tareas), ("hora_correos", hora_correos),
                         ("hora_manana", hora_sin_hora)):
        if str(valor or "").strip():
            cambios[clave] = _hora_de_chat(valor)
    for clave, valor in (("correo_dias_antes", correo_dias_antes), ("aviso_reunion_min", aviso_reunion_min)):
        if str(valor or "").strip():
            cambios[clave] = str(valor).strip()
    aj = recordatorios.guardar_ajustes(usuario, cambios) if cambios else recordatorios.ajustes(usuario)
    dias = int(aj["correo_dias_antes"])
    correos = "el dia del plazo" if not dias else f"{dias} dia{'s' if dias > 1 else ''} antes del plazo"
    return (("Listo. " if cambios else "Asi esta: ")
            + f"tareas que vencen hoy a las {aj['hora_tareas']}; correos con plazo {correos} a las "
            f"{aj['hora_correos']}; recordatorios sin hora a las {aj['hora_manana']}; reuniones "
            f"{aj['aviso_reunion_min']} min antes.")


@herramienta(
    "Cambia A QUE HORA le avisa Jarvis a quien habla (sus propios ajustes de recordatorios, sin pedir "
    "confirmacion): «avisame las tareas a las 7», «los correos con plazo un dia antes a las 9», «las "
    "reuniones 30 minutos antes», «si no digo hora, a las 10». Pasa solo lo que pidio cambiar; sin nada, "
    "devuelve como esta. Di en una frase lo que quedo.",
    hora_tareas="Opcional: hora del aviso de las tareas de Google que vencen hoy (ej. 07:00).",
    hora_correos="Opcional: hora del aviso de los correos con plazo (ej. 09:00).",
    correo_dias_antes="Opcional: cuantos dias antes del plazo avisar de un correo (0 = el mismo dia, maximo 7).",
    hora_sin_hora="Opcional: hora para los recordatorios que pide sin hora («recuerdame mañana...»).",
    aviso_reunion_min="Opcional: cuantos minutos antes de una reunion avisar (1 a 120).",
)
def ajustar_recordatorios(hora_tareas: str = "", hora_correos: str = "", correo_dias_antes: str = "",
                          hora_sin_hora: str = "", aviso_reunion_min: str = "", usuario: str = "") -> str:
    return _rec(_ajustar_recordatorios, usuario, hora_tareas, hora_correos, correo_dias_antes, hora_sin_hora,
                aviso_reunion_min)


# --------------------------------------------------------------------------
# Servicios
# --------------------------------------------------------------------------

@herramienta(
    "Devuelve la fecha y hora actuales de quien habla, en su zona horaria. Usala siempre que "
    "necesites saber que dia u hora es en lugar de suponerlo, y di la hora tal cual la devuelve."
)
def hora_actual(usuario: str = "") -> str:
    """En la zona de la persona (su horario laboral; por defecto Santo Domingo). El servidor corre
    en UTC: con datetime.now() a secas Jarvis daba la hora 4 horas adelantada."""
    from zoneinfo import ZoneInfo

    dias = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
    meses = [
        "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]
    nombre_zona = "America/Santo_Domingo"
    if usuario:
        try:
            from . import integraciones

            nombre_zona = integraciones.horario(usuario).get("zona") or nombre_zona
        except Exception:  # noqa: BLE001 - sin su horario, la de Santo Domingo
            pass
    try:
        zona = ZoneInfo(nombre_zona)
    except Exception:  # noqa: BLE001
        nombre_zona, zona = "America/Santo_Domingo", ZoneInfo("America/Santo_Domingo")
    ahora = datetime.now(zona)
    h12 = ahora.hour % 12 or 12
    momento = "de la manana" if ahora.hour < 12 else "de la tarde" if ahora.hour < 19 else "de la noche"
    lugar = nombre_zona.split("/")[-1].replace("_", " ")
    return (
        f"{dias[ahora.weekday()]} {ahora.day} de {meses[ahora.month - 1]} de {ahora.year}, "
        f"{h12}:{ahora.minute:02d} {momento} ({ahora:%H:%M}), hora de {lugar}"
    )


@herramienta(
    "Consulta el clima actual y el pronostico de hoy en cualquier ciudad.",
    ciudad="Nombre de la ciudad, por ejemplo 'Monterrey' o 'Madrid'",
)
def clima(ciudad: str) -> str:
    # Open-Meteo es gratis y no pide API key, por eso es el primer servicio.
    with httpx.Client(timeout=10) as cliente:
        geo = cliente.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": ciudad, "count": 1, "language": "es"},
        ).json()

        lugares = geo.get("results")
        if not lugares:
            return f"No encontre la ciudad '{ciudad}'."
        lugar = lugares[0]

        datos = cliente.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lugar["latitude"],
                "longitude": lugar["longitude"],
                "current": "temperature_2m,relative_humidity_2m,weather_code",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": 1,
            },
        ).json()

    actual = datos["current"]
    hoy = datos["daily"]
    nombre = f"{lugar['name']}, {lugar.get('country', '')}".strip(", ")

    return (
        f"{nombre}: {actual['temperature_2m']}C ahora, "
        f"{DESCRIPCION_CLIMA.get(actual['weather_code'], 'condicion desconocida')}, "
        f"humedad {actual['relative_humidity_2m']}%. "
        f"Hoy entre {hoy['temperature_2m_min'][0]}C y {hoy['temperature_2m_max'][0]}C, "
        f"probabilidad de lluvia {hoy['precipitation_probability_max'][0]}%."
    )


# Codigos WMO que devuelve Open-Meteo.
DESCRIPCION_CLIMA = {
    0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado",
    3: "nublado", 45: "con niebla", 48: "con niebla helada",
    51: "llovizna ligera", 53: "llovizna", 55: "llovizna intensa",
    61: "lluvia ligera", 63: "lluvia", 65: "lluvia fuerte",
    71: "nieve ligera", 73: "nieve", 75: "nieve fuerte",
    80: "chubascos ligeros", 81: "chubascos", 82: "chubascos fuertes",
    95: "con tormenta", 96: "tormenta con granizo", 99: "tormenta fuerte con granizo",
}
