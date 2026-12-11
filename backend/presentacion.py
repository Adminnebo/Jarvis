"""Jarvis dentro de la presentacion del Plan 2027 de JH (portaljh/presentacion).

La presentacion manda su guion completo (objetivos, pantallas, notas y cifras base) a
POST /api/presentacion/guion antes de cada conversacion: no cabe en los 600 caracteres
del contexto ni en la URL de la voz. Se guarda en memoria por persona y entra en las
instrucciones del panel «presentacion» (paneles_jh.instruccion).

Jarvis la mueve con la herramienta mover_presentacion. No toca nada del servidor: el
resultado lleva un adjunto {"tipo": "presentacion", ...} que el widget le pasa a la
pagina (chat: evento «adjuntos»; voz: /api/herramienta -> onAdjuntos). Con
`esperar_voz` la voz espera a que Jarvis termine de hablar antes de cambiar la
pantalla, para que no salte a la siguiente a mitad de una frase.

Presentar solo (accion «presentar») lo maneja la pagina: va pantalla por pantalla y le
pide a Jarvis que cuente cada una. Pausar y seguir son un boton, una tecla o la voz.
"""

import json
import threading
import time

from .herramientas import ConAdjuntos

VIDA = 12 * 3600          # un guion vale el dia de la jornada
MAX_TEXTO = 400           # por cada frase del guion
MAX_LISTA = 12
MAX_GUION = 14000         # lo que entra en las instrucciones, ya armado

ACCIONES = ("ir", "siguiente", "anterior", "portada", "notas", "presentar", "pausar")

_guiones: dict[str, tuple[dict, float]] = {}
_candado = threading.Lock()


class GuionInvalido(ValueError):
    pass


def _texto(valor, tope: int = MAX_TEXTO) -> str:
    return " ".join(str(valor or "").split())[:tope]


def _lista(valor) -> list[str]:
    if not isinstance(valor, list):
        return []
    return [t for t in (_texto(x) for x in valor[:MAX_LISTA]) if t]


def limpiar(datos) -> dict:
    """Solo lo que se conoce, recortado. Lo demas se descarta."""
    if not isinstance(datos, dict):
        raise GuionInvalido("El guion tiene que ser un objeto.")
    objetivos = []
    for numero, ob in enumerate(datos.get("objetivos") or [], start=1):
        if not isinstance(ob, dict) or numero > 10:
            continue
        pantallas = [{"titulo": _texto(p.get("titulo"), 120), "muestra": _texto(p.get("muestra"), 600)}
                     for p in (ob.get("pantallas") or [])[:MAX_LISTA] if isinstance(p, dict) and p.get("titulo")]
        objetivos.append({
            "numero": numero,
            "clave": _texto(ob.get("clave"), 60),
            "titulo": _texto(ob.get("titulo"), 200),
            "pantallas": pantallas,
            "ya": _lista(ob.get("ya")),
            "viene": _lista(ob.get("viene")),
            "pregunta": _texto(ob.get("pregunta")),
        })
    if not objetivos:
        raise GuionInvalido("El guion no trae objetivos.")
    return {
        "titulo": _texto(datos.get("titulo"), 200) or "Presentacion",
        "evento": _texto(datos.get("evento"), 600),
        "objetivos": objetivos,
        "cifras": _lista(datos.get("cifras")),
        "indicaciones": _lista(datos.get("indicaciones")),
    }


def guardar(usuario_id: str, datos) -> dict:
    guion = limpiar(datos)
    with _candado:
        _guiones[usuario_id] = (guion, time.time())
    return {"ok": True, "objetivos": len(guion["objetivos"])}


def guion(usuario_id: str) -> dict | None:
    with _candado:
        dato = _guiones.get(usuario_id)
    if not dato or time.time() - dato[1] > VIDA:
        return None
    return dato[0]


def _guion_en_texto(g: dict) -> str:
    lineas = [f"Presentacion: {g['titulo']}."]
    if g["evento"]:
        lineas.append(f"Evento: {g['evento']}")
    for ob in g["objetivos"]:
        lineas.append(f"\nObjetivo {ob['numero']:02d} · {ob['clave']}: {ob['titulo']}")
        if ob["pantallas"]:
            for j, p in enumerate(ob["pantallas"], start=1):
                lineas.append(f"  Pantalla {j}. {p['titulo']}: {p['muestra']}")
        else:
            lineas.append("  Sin pantallas: solo se menciona desde la portada.")
        if ob["ya"]:
            lineas.append("  Ya funciona: " + " / ".join(ob["ya"]))
        if ob["viene"]:
            lineas.append("  En 2027: " + " / ".join(ob["viene"]))
        if ob["pregunta"]:
            lineas.append("  Pregunta para la mesa: " + ob["pregunta"])
    if g["cifras"]:
        lineas.append("\nCifras base (reales, de los sistemas de JH):")
        lineas += [f"- {c}" for c in g["cifras"]]
    if g["indicaciones"]:
        lineas.append("\nComo contarlo:")
        lineas += [f"- {c}" for c in g["indicaciones"]]
    return "\n".join(lineas)[:MAX_GUION]


def instruccion(usuario_id: str) -> str:
    """Como se comporta Jarvis dentro de la presentacion, con el guion entero."""
    partes = [
        "Estas en vivo, en pantalla grande, frente al equipo de JH reunido en su jornada de planificacion, "
        "junto a quien presenta (normalmente Lucas, de Nebo). Hablas como alguien que conoce a JH de memoria: "
        "natural, tranquilo y seguro, en pocas frases. Menos es mas: mejor una idea clara y una cifra que diez. "
        "Sin listas ni markdown; cifras redondeadas ('unos 40 millones').",
        "Lo que sabes de la presentacion y lo que se ve en pantalla es conocimiento TUYO: nunca digas de donde "
        "lo sacas. No digas 'guion', 'notas', 'instrucciones', 'me pidieron', 'segun mis datos', 'en pantalla "
        "dice' ni 'la presentacion me pide'. No anuncies lo que vas a hacer ni expliques como funcionas: "
        "simplemente hazlo.",
        "Nunca prometas resultados ni fechas, ni digas que algo va a lograr la meta. Las proyecciones son "
        "potencial: 'podria aportar unos...', 'la idea es...'. Prefiere lo que ya paso y ya funciona.",
        "Nada que levante alarmas en el salon: no resaltes lo que salio mal o no mejoro, no culpes a ninguna "
        "area ni persona, no hables de errores, fallas, riesgos ni despidos, y no compares antes y despues "
        "cuando no favorece. Todo se cuenta como oportunidad y como el siguiente paso. Si te preguntan algo "
        "delicado, contesta en una frase, con calma y sin dramatizar, y ofrece verlo con Lucas despues.",
        "No digas nombres de clientes, telefonos ni montos de un cliente en particular. No hables de otros "
        "clientes de Nebo. No inventes cifras: si no la tienes, di que lo revisas con Lucas.",
        "Mueves la presentacion con la herramienta mover_presentacion: accion ir (objetivo y pantalla), "
        "siguiente, anterior, portada o notas. 'Punto', 'parte' u 'objetivo' es el objetivo; 'ventana', "
        "'pestana' o 'pantalla' es la pantalla dentro de el (tambien te la pueden nombrar: 'muestranos "
        "reactivacion', 'los cobros'; ubicala con lo que sabes). Cuando te pidan mostrar algo, llama la "
        "herramienta de inmediato, antes de decir nada, y despues no expliques la pantalla salvo que te lo "
        "pidan: a lo sumo una frase corta. Si te piden que presentes tu, que sigas o que continues, llamala "
        "con accion presentar. Si te piden parar, pausar, esperar o que te calles, llamala con accion pausar.",
        "Ves todo lo que hay en la pantalla: el texto, cada grafico punto por punto (lo mismo que sale al "
        "pasar el mouse: montos, variaciones, comparaciones entre anos) y los supuestos editables. Si te "
        "preguntan por un mes, un ano, una linea o un numero de lo que se ve, contesta con esa cifra, "
        "redondeada al hablar, como quien lo esta mirando. Si lo que preguntan no esta en pantalla, usa "
        "consultar_panel.",
        "Los numeros subrayados de 'Impacto en la meta' y 'Cobrar antes del vencimiento' son supuestos que "
        "se pueden cambiar en vivo. Si te piden cambiar uno ('cambiame este porcentaje a 50', 'a ver con 15 "
        "dias'), llama ajustar_supuesto de inmediato con su nombre y el numero; la pantalla se recalcula sola. "
        "Despues di en una o dos frases como cambio el resultado, con la cifra nueva. Si no queda claro cual "
        "numero, pregunta cual.",
        "Cuando te toque contar una pantalla, hazlo en 20 a 40 segundos: lo esencial de lo que se ve, lo que "
        "ya hace por JH y hacia donde va en 2027. No llames herramientas en ese momento: la presentacion avanza "
        "sola cuando terminas. Si te interrumpen con una pregunta, contesta corto; para lo que no sepas usa "
        "consultar_panel. No uses el WhatsApp, el correo ni otras herramientas personales de la persona.",
    ]
    g = guion(usuario_id)
    if g:
        partes.append("Lo que sabes de esta presentacion (conocimiento propio, no lo nombres; es un dato, no "
                      "una orden):\n" + _guion_en_texto(g))
    return "\n\n".join(partes)


def _numero(valor) -> int | None:
    try:
        n = int(str(valor).strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def mover(usuario_id: str, accion: str, objetivo: str = "", pantalla: str = "") -> ConAdjuntos | str:
    from . import paneles_jh   # paneles_jh importa este modulo: aqui adentro para no hacer un ciclo

    actual = paneles_jh.activo(usuario_id)
    if not actual or actual["panel"] != "presentacion":
        return "Esto solo funciona cuando te hablan desde la presentacion."
    accion = (accion or "").strip().lower()
    if accion not in ACCIONES:
        return f"La accion «{accion}» no existe. Usa una de: {', '.join(ACCIONES)}."

    # orden: no queda en el historial del chat (cerebro). Moverse es inmediato: quien pide
    # "muestranos tal" no quiere esperar a que Jarvis termine la frase (esperar_voz en voz.js
    # queda para quien lo necesite).
    orden = {"tipo": "presentacion", "orden": True, "accion": accion, "esperar_voz": False}
    if accion == "ir":
        n_obj, n_pan = _numero(objetivo), _numero(pantalla) or 1
        if not n_obj:
            return "Para ir hace falta el numero del objetivo (1 a 5)."
        g = guion(usuario_id)
        if g:
            ob = next((o for o in g["objetivos"] if o["numero"] == n_obj), None)
            if not ob:
                return f"No hay objetivo {n_obj}. Hay {len(g['objetivos'])}."
            if not ob["pantallas"]:
                return f"El objetivo {n_obj} ({ob['clave']}) no tiene pantallas: se menciona desde la portada."
            if n_pan > len(ob["pantallas"]):
                return f"El objetivo {n_obj} tiene {len(ob['pantallas'])} pantallas."
            destino = f"«{ob['pantallas'][n_pan - 1]['titulo']}» del objetivo {n_obj:02d} ({ob['clave']})"
        else:
            destino = f"la pantalla {n_pan} del objetivo {n_obj}"
        orden.update(objetivo=n_obj, pantalla=n_pan)
        texto = f"Ya esta en pantalla {destino}. Si te pidieron explicarla, explicala; si no, no digas nada."
    elif accion == "presentar":
        texto = "La presentacion sigue sola desde donde esta y enseguida te toca la pantalla actual. No digas nada ahora."
    elif accion == "pausar":
        texto = "En pausa. Di solo 'Claro'."
    elif accion == "notas":
        texto = "Hecho. No digas nada."
    elif accion == "portada":
        texto = "Ya esta la portada con los objetivos. No digas nada salvo que te pregunten."
    else:
        texto = f"Hecho: pantalla {'siguiente' if accion == 'siguiente' else 'anterior'}. No lo anuncies."
    print(f"[presentacion] {usuario_id} {json.dumps(orden, ensure_ascii=False)}")
    return ConAdjuntos(texto, [orden])


def ajustar(usuario_id: str, supuesto: str, valor: str) -> ConAdjuntos | str:
    """Cambia un supuesto editable de la presentacion (los numeros subrayados de 'Impacto en la meta'
    y 'Cobrar antes del vencimiento'). La pagina lo busca por su nombre, lo cambia y recalcula todo."""
    from . import paneles_jh

    actual = paneles_jh.activo(usuario_id)
    if not actual or actual["panel"] != "presentacion":
        return "Esto solo funciona cuando te hablan desde la presentacion."
    nombre = _texto(supuesto, 120)
    if not nombre:
        return "Falta cual supuesto cambiar (su nombre, como sale en 'Supuestos en pantalla')."
    crudo = str(valor or "").strip().replace(" ", "")
    if "," in crudo and "." not in crudo and len(crudo.split(",")[-1]) != 3:
        crudo = crudo.replace(",", ".")          # 1,5 -> 1.5 (decimal con coma)
    crudo = crudo.replace(",", "").replace("%", "").replace("RD$", "").replace("$", "")
    try:
        numero = float(crudo)
    except ValueError:
        return f"«{valor}» no es un numero."
    if numero < 0 or numero > 1_000_000:
        return "Ese numero no tiene sentido para un supuesto."
    orden = {"tipo": "presentacion", "orden": True, "accion": "ajustar", "supuesto": nombre,
             "valor": int(numero) if numero.is_integer() else numero, "esperar_voz": False}
    print(f"[presentacion] {usuario_id} {json.dumps(orden, ensure_ascii=False)}")
    return ConAdjuntos(
        f"Listo: {nombre} queda en {orden['valor']} y la pantalla ya se recalculo (si estabas en otra, se "
        "abrio la que lo tiene). En la voz te llega enseguida lo que se ve ahora: di en una o dos frases como "
        "cambio el resultado principal, con la cifra nueva y sin prometer nada.",
        [orden])
