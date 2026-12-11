"""Mandar el master plan de la presentacion (Plan 2027 de JH) en PDF, por WhatsApp y/o correo.

Sale del WhatsApp (su instancia de Evolution) y del Gmail de quien presenta, conectados en
Integraciones de Jarvis: no del numero de envios de Jarvis.

La pagina arma el HTML del plan (el mismo que exporta a PDF el navegador) y lo manda a
POST /api/presentacion/master-plan/enviar con los destinatarios. Aqui se convierte una vez
con pdfjh y se manda a cada uno.

Por voz son dos pasos, como preparar_envio_whatsapp / confirmar_envio_whatsapp: Jarvis
prepara (resuelve los nombres contra la agenda del WhatsApp de la persona) y lee a quien
va; con el si, confirmar le pasa a la pagina la orden «enviarplan» y la pagina hace el
envio (tiene el HTML) y muestra el resultado.

Cada PDF, cada documento por WhatsApp y cada correo se anotan en el consumo (consumo.py,
modos pdf, whatsapp y correo) a nombre de la persona y del aparato «panel-presentacion».
"""

import base64
import html as html_lib
import json
import re
import threading
import time

import httpx

from . import consumo

DISPOSITIVO = "panel-presentacion"
MAX_HTML = 3 * 1024 * 1024
MAX_DESTINOS = 10
MAX_CONTACTOS = 12
MAX_MENSAJE = 1000
VIGENCIA_PENDIENTE = 10 * 60
ASUNTO = "Master plan JH 2027"
PIE_POR_DEFECTO = "Master plan de JH para 2027 (propuesta para conversar)."
ARCHIVO_POR_DEFECTO = "Master plan JH 2027"
PREFIJOS_RD = ("809", "829", "849")
CORREO = re.compile(r"^[^@\s<>,;:\"'()\[\]]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")

_pendientes: dict[str, tuple[dict, float]] = {}
_candado = threading.Lock()


class EnvioInvalido(ValueError):
    """Datos que no sirven (400)."""


class SinCanal(Exception):
    """La persona pidio un canal que no tiene conectado (409)."""

    def __init__(self, mensaje: str, falta: str):
        super().__init__(mensaje)
        self.falta = falta


class ErrorPdf(Exception):
    """pdfjh no devolvio el PDF (502)."""


# --------------------------------------------------------------------------
# Cuentas conectadas
# --------------------------------------------------------------------------

def _cuenta_whatsapp(usuario_id: str) -> str | None:
    from . import integraciones, whatsapp_chats

    if not whatsapp_chats._instancia(usuario_id):
        return None
    conexion = integraciones.conexion(usuario_id, "whatsapp") or {}
    return conexion.get("cuenta") or "tu WhatsApp"


def _conexion_gmail(usuario_id: str) -> dict | None:
    from . import integraciones

    conexion = integraciones.conexion(usuario_id)
    if not conexion or conexion["estado"] != "conectado" or not conexion["token"]:
        return None
    return conexion


def cuentas(usuario_id: str) -> dict:
    """Lo que ve la pagina antes de mandar: desde que WhatsApp y que correo saldria."""
    whatsapp = _cuenta_whatsapp(usuario_id)
    gmail = _conexion_gmail(usuario_id)
    return {"whatsapp": {"cuenta": whatsapp} if whatsapp else None,
            "correo": {"cuenta": gmail["cuenta"]} if gmail else None}


# --------------------------------------------------------------------------
# Destinatarios
# --------------------------------------------------------------------------

def jid_de(texto: str) -> str:
    """Un jid tal cual, o un numero escrito a mano: solo sus digitos; diez que empiezan
    por 809/829/849 son de RD y llevan el 1. Lanza EnvioInvalido."""
    from . import apps_whatsapp

    texto = str(texto or "").strip()
    if "@" not in texto:
        digitos = re.sub(r"\D", "", texto)
        if len(digitos) == 10 and digitos.startswith(PREFIJOS_RD):
            return f"1{digitos}@s.whatsapp.net"
        texto = digitos or texto
    try:
        return apps_whatsapp.jid_de(texto)
    except ValueError as error:
        raise EnvioInvalido(str(error)) from error


def correo_valido(texto: str) -> str:
    correo = str(texto or "").strip()
    if len(correo) > 254 or not CORREO.match(correo):
        raise EnvioInvalido(f"El correo «{correo[:80]}» no parece valido.")
    return correo


def nombre_de_archivo(texto) -> str:
    limpio = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(texto or ""))
    limpio = re.sub(r"\s+", " ", limpio).strip(" .")
    if limpio.lower().endswith(".pdf"):
        limpio = limpio[:-4].strip(" .")
    return (limpio[:100].strip(" .") or ARCHIVO_POR_DEFECTO) + ".pdf"


def _mensaje(valor) -> str:
    lineas = [" ".join(l.split()) for l in str(valor or "").replace("\r", "").split("\n")]
    return "\n".join(lineas).strip()[:MAX_MENSAJE]


def _unicos(valores) -> list:
    vistos: list = []
    for v in valores:
        if v not in vistos:
            vistos.append(v)
    return vistos


def validar(datos) -> dict:
    """Lo que manda la pagina, limpio. Lanza EnvioInvalido."""
    if not isinstance(datos, dict):
        raise EnvioInvalido("Los datos tienen que ser un objeto.")
    html = datos.get("html")
    if not isinstance(html, str) or not html.strip():
        raise EnvioInvalido("Falta el HTML del plan.")
    if len(html.encode("utf-8")) > MAX_HTML:
        raise EnvioInvalido("El HTML del plan pasa de 3 MB.")
    numeros, correos = datos.get("whatsapp") or [], datos.get("correos") or []
    if not isinstance(numeros, list) or not isinstance(correos, list):
        raise EnvioInvalido("«whatsapp» y «correos» tienen que ser listas.")
    if len(numeros) + len(correos) > 4 * MAX_DESTINOS:
        raise EnvioInvalido(f"Como mucho {MAX_DESTINOS} destinatarios.")
    jids = _unicos(jid_de(n) for n in numeros if str(n or "").strip())
    correos = _unicos(correo_valido(c) for c in correos if str(c or "").strip())
    total = len(jids) + len(correos)
    if not total:
        raise EnvioInvalido("Falta a quien mandarlo.")
    if total > MAX_DESTINOS:
        raise EnvioInvalido(f"Son {total} destinatarios; como mucho {MAX_DESTINOS} por envio.")
    return {"html": html, "archivo": nombre_de_archivo(datos.get("archivo")),
            "mensaje": _mensaje(datos.get("mensaje")), "whatsapp": jids, "correos": correos}


# --------------------------------------------------------------------------
# PDF y envio
# --------------------------------------------------------------------------

def convertir(html: str, nombre: str, usuario=None) -> bytes:
    """HTML -> PDF con pdfjh (el mismo servicio de las cotizaciones). pdfjh responde JSON
    con la URL del PDF ({url, credits:0}) y el PDF se baja de ahi; si algun dia lo
    devuelve directo, se toma tal cual."""
    from . import cotizaciones

    try:
        respuesta = httpx.post(
            cotizaciones.url_pdf(), headers={"x-api-key": cotizaciones.clave_pdf()},
            json={"html": html, "name": nombre, "paperSize": "Letter", "margins": "10mm 10mm 10mm 10mm",
                  "async": False, "inline": False},
            timeout=120,
        )
        if respuesta.status_code < 400 and respuesta.content.startswith(b"%PDF"):
            consumo.registrar_unidades("pdf", consumo.MODELO_PDF, 0, usuario, DISPOSITIVO)
            return respuesta.content
        try:
            datos = respuesta.json()
        except ValueError:
            datos = {}
        if not isinstance(datos, dict):
            datos = {}
        if respuesta.status_code >= 400 or datos.get("error") or not datos.get("url"):
            raise ErrorPdf(f"servicio PDF: {datos.get('message') or respuesta.status_code}")
        # Como en las cotizaciones: se anota con los creditos que diga (pdfjh: 0).
        consumo.registrar_unidades("pdf", consumo.MODELO_PDF, datos.get("credits") or 0, usuario, DISPOSITIVO)
        archivo = httpx.get(datos["url"], timeout=60)
        archivo.raise_for_status()
    except httpx.HTTPError as error:
        raise ErrorPdf(f"servicio PDF: {type(error).__name__}") from error
    if not archivo.content.startswith(b"%PDF"):
        raise ErrorPdf("El servicio PDF no devolvio un PDF.")
    return archivo.content


def _cuerpo_correo(mensaje: str) -> str:
    texto = html_lib.escape(mensaje or PIE_POR_DEFECTO).replace("\n", "<br>")
    return (f"<p>{texto}</p>"
            "<p>Va adjunto el master plan de JH para 2027 en PDF: es una propuesta estimada para conversar.</p>")


def _canales(usuario_id: str, limpio: dict) -> tuple[str | None, str | None, dict | None, str]:
    """(instancia, token de Gmail, conexion de Gmail, motivo si Gmail fallo) de lo que se pidio.
    Lanza SinCanal si falta un canal pedido."""
    from . import apps_whatsapp, gmail, integraciones

    instancia = token = conexion = None
    fallo_gmail = ""
    if limpio["whatsapp"]:
        if not _cuenta_whatsapp(usuario_id):
            raise SinCanal("No tienes tu WhatsApp conectado en Jarvis.", "whatsapp")
        try:
            instancia = apps_whatsapp.instancia_de(usuario_id)
        except apps_whatsapp.SinWhatsApp as error:
            raise SinCanal(str(error), "whatsapp") from error
    if limpio["correos"]:
        conexion = _conexion_gmail(usuario_id)
        if not conexion:
            raise SinCanal("No tienes tu Gmail conectado en Jarvis.", "correo")
        try:
            token = gmail.token_de_acceso(conexion["token"])
        except gmail.ErrorGmail as error:
            if error.revocado:
                integraciones.marcar_desconectado(usuario_id, str(error))
                raise SinCanal("Google retiro el acceso: vuelve a conectar tu Gmail.", "correo") from error
            fallo_gmail = str(error)[:200] or "Gmail no respondio."   # los correos salen como fallidos
    return instancia, token, conexion, fallo_gmail


def enviar(usuario, datos) -> dict:
    """Convierte el plan una vez y lo manda a cada uno. Lanza EnvioInvalido, SinCanal o ErrorPdf."""
    from . import apps_correo, evolution_wa, gmail

    limpio = validar(datos)
    instancia, token, conexion, fallo_gmail = _canales(usuario.id, limpio)
    pdf = convertir(limpio["html"], limpio["archivo"], usuario)
    print(f"[presentacion] {usuario.id} PDF del master plan: {len(pdf)} bytes, "
          f"{len(limpio['whatsapp'])} por WhatsApp y {len(limpio['correos'])} por correo")

    resultados = []
    if limpio["whatsapp"]:
        contenido = base64.b64encode(pdf).decode()
        pie = limpio["mensaje"] or PIE_POR_DEFECTO
        for jid in limpio["whatsapp"]:
            resultado = {"tipo": "whatsapp", "destino": jid, "ok": True}
            try:
                evolution_wa.enviar_archivo(instancia, jid, "application/pdf", limpio["archivo"], contenido, pie)
                consumo.registrar_unidades("whatsapp", consumo.MODELO_WHATSAPP, 1, usuario, DISPOSITIVO)
            except Exception as error:  # noqa: BLE001 - uno que falla no frena a los demas
                resultado.update(ok=False, error=str(error)[:200] or type(error).__name__)
            print(f"[presentacion] {usuario.id} master plan por WhatsApp a {jid}: "
                  f"{'ok' if resultado['ok'] else resultado['error']}")
            resultados.append(resultado)
    for correo in limpio["correos"]:
        resultado = {"tipo": "correo", "destino": correo, "ok": True}
        try:
            if not token:
                raise gmail.ErrorGmail(fallo_gmail or "Gmail no respondio.")
            crudo = apps_correo.armar_mime(de=conexion["cuenta"], para=correo, asunto=ASUNTO,
                                           html=_cuerpo_correo(limpio["mensaje"]),
                                           adjuntos=[(limpio["archivo"], "application/pdf", pdf)])
            gmail.enviar_mime(token, crudo)
            consumo.registrar_unidades("correo", consumo.MODELO_CORREO, 1, usuario, DISPOSITIVO)
        except Exception as error:  # noqa: BLE001
            resultado.update(ok=False, error=str(error)[:200] or type(error).__name__)
        print(f"[presentacion] {usuario.id} master plan por correo a {correo}: "
              f"{'ok' if resultado['ok'] else resultado['error']}")
        resultados.append(resultado)
    return {"resultados": resultados, "enviados": sum(1 for r in resultados if r["ok"])}


# --------------------------------------------------------------------------
# Contactos para elegir a quien
# --------------------------------------------------------------------------

def telefono_legible(numero: str) -> str:
    if len(numero) == 11 and numero.startswith("1"):
        return f"+1 {numero[1:4]} {numero[4:7]} {numero[7:]}"
    return f"+{numero}"


def _de_whatsapp(usuario_id: str, q: str) -> list[dict]:
    from . import parecidos, whatsapp_agenda, whatsapp_chats

    if parecidos.tiene_letras(q):
        hallados = whatsapp_chats.contactos_por_nombre(usuario_id, q)
    else:
        digitos = re.sub(r"\D", "", q)
        if len(digitos) < 4 or not whatsapp_chats._instancia(usuario_id):
            return []
        hallados = [{"nombre": n, "numero": numero} for numero, n in whatsapp_agenda.nombres(usuario_id).items()
                    if numero.isdigit() and digitos in numero]
    return [{"tipo": "whatsapp", "nombre": h["nombre"], "destino": f"{h['numero']}@s.whatsapp.net",
             "detalle": telefono_legible(h["numero"])} for h in hallados if str(h.get("numero") or "").isdigit()]


def _de_correo(usuario_id: str, q: str) -> list[dict]:
    from . import google_contactos

    return [{"tipo": "correo", "nombre": c["nombre"] or c["correo"], "destino": c["correo"], "detalle": c["correo"]}
            for c in google_contactos.para_el_correo(usuario_id, q[:80], limite=MAX_CONTACTOS)]


def contactos(usuario_id: str, q: str) -> dict:
    """Sugerencias de los dos lados, mezcladas, hasta 12. Si un lado falla queda el otro."""
    q = (q or "").strip()[:80]
    if len(q) < 2:
        return {"contactos": []}
    listas = []
    for fuente in (_de_whatsapp, _de_correo):
        try:
            listas.append(fuente(usuario_id, q))
        except Exception as error:  # noqa: BLE001 - nunca falla entera
            print(f"  AVISO: contactos para el master plan ({fuente.__name__}): {type(error).__name__}")
            listas.append([])
    salida = []
    for k in range(MAX_CONTACTOS):
        for lista in listas:
            if k < len(lista) and len(salida) < MAX_CONTACTOS:
                salida.append(lista[k])
    return {"contactos": salida}


# --------------------------------------------------------------------------
# Por voz: preparar y confirmar
# --------------------------------------------------------------------------

def _partes(texto: str) -> list[str]:
    return [p.strip() for p in re.split(r"[,;|\n]", str(texto or "")) if p.strip()]


def _desde_la_presentacion(usuario_id: str) -> str | None:
    """El motivo por el que no se puede, o None."""
    from . import paneles_jh, presentacion

    actual = paneles_jh.activo(usuario_id)
    if not actual or actual["panel"] != "presentacion":
        return "Esto solo funciona cuando te hablan desde la presentacion."
    if not presentacion.ultimo_plan(usuario_id):
        return ("Todavia no hay master plan en pantalla: primero hay que armarlo (accion masterplan) y "
                "despues se puede mandar.")
    return None


def preparar(usuario_id: str, whatsapp: str = "", correos: str = "", mensaje: str = "") -> str:
    """Resuelve a quien va y lo deja pendiente. Devuelve el texto para Jarvis."""
    from . import whatsapp as wa

    motivo = _desde_la_presentacion(usuario_id)
    if motivo:
        return motivo
    with _candado:
        _pendientes.pop(usuario_id, None)
    nombres_wa, numeros_wa, problemas, para_correo = [], [], [], []
    if _partes(whatsapp) and not _cuenta_whatsapp(usuario_id):
        problemas.append("la persona no tiene su WhatsApp conectado en Jarvis (Integraciones), asi que por "
                         "WhatsApp no va nada")
    else:
        for pedido in _partes(whatsapp):
            try:
                numero, nombre = wa._destino(usuario_id, pedido)
            except wa.ErrorEnvio as error:
                problemas.append(f"«{pedido}»: {error}")
                continue
            jid = f"{numero}@s.whatsapp.net"
            if jid not in numeros_wa:
                numeros_wa.append(jid)
                nombres_wa.append(f"{nombre} ({telefono_legible(numero)})" if nombre else telefono_legible(numero))
    if _partes(correos) and not _conexion_gmail(usuario_id):
        problemas.append("la persona no tiene su Gmail conectado en Jarvis, asi que por correo no va nada")
    else:
        for pedido in re.split(r"[,;|\s]+", str(correos or "")):
            if not pedido.strip():
                continue
            try:
                correo = correo_valido(pedido)
            except EnvioInvalido as error:
                problemas.append(str(error))
                continue
            if correo not in para_correo:
                para_correo.append(correo)
    total = len(numeros_wa) + len(para_correo)
    detalle_problemas = (" Problemas (eso NO va): " + " / ".join(problemas) + ".") if problemas else ""
    if not total:
        return ("No queda nadie a quien mandar el master plan." + detalle_problemas
                + " Dilo en una frase y pide el numero o el correo que falte.")
    if total > MAX_DESTINOS:
        return f"Son {total} destinatarios; como mucho {MAX_DESTINOS} por envio. Pide que elijan menos."
    pendiente = {"whatsapp": numeros_wa, "correos": para_correo, "mensaje": _mensaje(mensaje)}
    with _candado:
        _pendientes[usuario_id] = (pendiente, time.time())
    partes = []
    if numeros_wa:
        partes.append("por WhatsApp a " + "; ".join(nombres_wa))
    if para_correo:
        partes.append("por correo a " + "; ".join(para_correo))
    print(f"[presentacion] {usuario_id} envio del master plan preparado: "
          f"{json.dumps({k: v for k, v in pendiente.items() if k != 'mensaje'}, ensure_ascii=False)}")
    return ("Envio del master plan en PDF preparado (aun NO enviado): " + " y ".join(partes) + "."
            + (f" Con el mensaje: «{pendiente['mensaje']}»." if pendiente["mensaje"] else "")
            + " Sale del WhatsApp y del correo de quien presenta." + detalle_problemas
            + " Di a quien va (nombre y numero o correo) y pregunta a quien presenta si lo mandas. "
            "Llama a confirmar_envio_master_plan solo si dice que si.")


def confirmar(usuario_id: str):
    """Le pasa a la pagina la orden de mandar lo preparado (la pagina tiene el HTML)."""
    from .herramientas import ConAdjuntos

    motivo = _desde_la_presentacion(usuario_id)
    if motivo:
        return motivo
    with _candado:
        # Se saca antes: un «si» repetido no manda dos veces.
        dato = _pendientes.pop(usuario_id, None)
    if not dato or time.time() - dato[1] > VIGENCIA_PENDIENTE:
        return ("No hay un envio del master plan preparado (o pasaron mas de diez minutos). Preparalo otra vez "
                "con preparar_envio_master_plan.")
    pendiente = dato[0]
    orden = {"tipo": "presentacion", "orden": True, "accion": "enviarplan", "esperar_voz": False,
             "whatsapp": pendiente["whatsapp"], "correos": pendiente["correos"], "mensaje": pendiente["mensaje"]}
    print(f"[presentacion] {usuario_id} {json.dumps({k: v for k, v in orden.items() if k != 'mensaje'}, ensure_ascii=False)}")
    return ConAdjuntos("La pagina esta armando el PDF del master plan y mandandolo; el resultado sale en pantalla. "
                       "Dilo en una sola frase corta.", [orden])


# --------------------------------------------------------------------------
# Por voz, a un grupo guardado: directo, sin preparar ni confirmar
# --------------------------------------------------------------------------

def enviar_a_grupo(usuario_id: str, grupo: str, mensaje: str = ""):
    """«Manda el master plan al equipo de JH»: busca el grupo guardado (grupos_envio) y le pasa a la
    pagina la orden de mandarlo YA, sin el paso de confirmar (asi lo pidio Ed para los grupos). Si la
    pagina todavia no tiene master plan, lo arma primero con el mismo camino de «masterplan» y despues
    lo manda. La pagina hace el envio (tiene el HTML) y al terminar le pasa el resultado a Jarvis para
    que lo diga en una frase."""
    from . import grupos_envio, paneles_jh, presentacion
    from .herramientas import ConAdjuntos

    actual = paneles_jh.activo(usuario_id)
    if not actual or actual["panel"] != "presentacion":
        return "Esto solo funciona cuando te hablan desde la presentacion."
    grupos = grupos_envio.listar()
    hallado, dudas = grupos_envio.buscar(grupo, grupos)
    if not hallado:
        if dudas:
            return ("¿A cual grupo: " + " o ".join(f"«{g['nombre']}»" for g in dudas)
                    + "? Preguntalo en una frase corta. No mandaste nada.")
        if not grupos:
            return ("No hay grupos guardados para mandar el plan. Dilo en una frase corta: se crean en la "
                    "ventana de enviar el plan. No mandaste nada.")
        return (f"No tengo un grupo «{' '.join(str(grupo or '').split())[:60]}». Tengo: "
                f"{grupos_envio.en_texto(grupos)}. Dilo en una frase corta. No mandaste nada.")
    nombre, correos, numeros = hallado["nombre"], hallado["correos"], hallado["whatsapp"]
    if not correos and not numeros:
        return f"El grupo «{nombre}» esta vacio. Dilo en una frase corta. No mandaste nada."
    if len(correos) + len(numeros) > MAX_DESTINOS:
        return (f"El grupo «{nombre}» tiene mas de {MAX_DESTINOS} destinos y un envio lleva como mucho "
                f"{MAX_DESTINOS}. Dilo en una frase corta. No mandaste nada.")
    if correos and not _conexion_gmail(usuario_id):
        return ("No tienes tu Gmail conectado en Jarvis (Integraciones), asi que no salio nada. Dilo en una "
                "frase corta.")
    if numeros and not _cuenta_whatsapp(usuario_id):
        return ("No tienes tu WhatsApp conectado en Jarvis (Integraciones), asi que no salio nada. Dilo en una "
                "frase corta.")
    with _candado:
        _pendientes.pop(usuario_id, None)       # un envio preparado a mano no se mezcla con este
    orden = {"tipo": "presentacion", "orden": True, "accion": "enviarplan", "esperar_voz": False,
             "whatsapp": list(numeros), "correos": list(correos), "mensaje": _mensaje(mensaje),
             "grupo": nombre, "generar": True}
    print(f"[presentacion] {usuario_id} master plan al grupo «{nombre}»: "
          f"{json.dumps({k: v for k, v in orden.items() if k != 'mensaje'}, ensure_ascii=False)}")
    cuenta = grupos_envio.cuantos(hallado)
    if presentacion.ultimo_plan(usuario_id):
        texto = (f"Ya se esta mandando el master plan en PDF al grupo «{nombre}» ({cuenta}). Di SOLO una frase "
                 f"muy corta, como «Va, se lo mando al {nombre}». No digas a quien ni leas correos. Cuando "
                 "termine te llega el resultado y ahi lo dices.")
    else:
        texto = (f"Todavia no habia master plan: se esta armando (como medio minuto) y en cuanto este se manda "
                 f"solo al grupo «{nombre}» ({cuenta}). Di SOLO una frase muy corta, como «Lo armo y se lo mando "
                 f"al {nombre}». No inventes el plan. Cuando termine te llega el resultado y ahi lo dices.")
    return ConAdjuntos(texto, [orden])
