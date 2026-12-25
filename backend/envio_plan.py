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

Nada sale de una (desde el 11-dic-2026, despues de que un «manda el master plan al equipo de
Nebo» salio al Equipo de JH): Jarvis dice en voz alta a quien va y la pagina cuenta 10 segundos
con un boton Cancelar antes de mandarlo. «Cancela», «para», «no», «espera»... en ese tiempo
llaman cancelar_envio_master_plan (orden «cancelarenvio»).

Cada PDF, cada documento por WhatsApp y cada correo se anotan en el consumo (consumo.py,
modos pdf, whatsapp y correo) a nombre de la persona y del aparato «panel-presentacion».

Presentacion a un cliente (panel «presentacion_cliente», presentacion.PANEL_CLIENTE): lo que sale es la
propuesta de Nebo para ese cliente, solo por correo, con su asunto y su texto (nada de «JH»), sin grupos. En
modo prueba (el guion trae un correo de prueba) solo sale a ese correo y el asunto empieza con «[PRUEBA]».
"""

import base64
import html as html_lib
import json
import re
import threading
import time

import httpx

from . import confirmacion, consumo

DISPOSITIVO = "panel-presentacion"
MAX_HTML = 3 * 1024 * 1024
MAX_DESTINOS = 10
MAX_CONTACTOS = 12
MAX_MENSAJE = 1000
VIGENCIA_PENDIENTE = 10 * 60
CUENTA_SEGUNDOS = 10          # lo que cuenta la pagina antes de mandar (proyeccion.html, CUENTA_ENVIO)
VENTANA_CANCELAR = 5 * 60     # hasta cuando un «cancela» se refiere a la ultima orden de envio
MAX_NOMBRES_DICHOS = 4        # con mas destinatarios Jarvis dice los primeros y «y N mas»
ASUNTO = "Master plan JH 2027"
PIE_POR_DEFECTO = "Master plan de JH para 2027 (propuesta para conversar)."
ARCHIVO_POR_DEFECTO = "Master plan JH 2027"
ASUNTO_CLIENTE = "Propuesta de piloto · Nebo AI × {cliente}"
PIE_CLIENTE = "Gracias por recibirnos. Va adjunta la propuesta que revisamos en la reunión."
FIRMA_CLIENTE = "Nebo AI Consulting · www.neboaiconsulting.com"   # sin «firma» en el guion
PREFIJOS_RD = ("809", "829", "849")
CORREO = re.compile(r"^[^@\s<>,;:\"'()\[\]]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")

_pendientes: dict[str, tuple[dict, float]] = {}
_en_marcha: dict[str, tuple[str, float]] = {}     # usuario -> (a quien, cuando salio la orden de enviar)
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


def _para_cliente(usuario_id: str) -> bool:
    from . import presentacion

    return presentacion.para_cliente(usuario_id)


def _prueba(usuario_id: str) -> str:
    from . import presentacion

    return presentacion.correo_de_prueba(usuario_id)


def _lo(usuario_id: str) -> str:
    """Como se llama lo que se manda: la propuesta (cliente) o el master plan (JH)."""
    return "la propuesta" if _para_cliente(usuario_id) else "el master plan"


def _correo_de(usuario, mensaje: str) -> tuple[str, str]:
    """Asunto y cuerpo del correo de la propuesta a un cliente: su nombre, nada de JH."""
    from . import presentacion

    cliente = presentacion.cliente(usuario.id) or "su empresa"
    g = presentacion.guion(usuario.id) or {}
    asunto = ("[PRUEBA] " if _prueba(usuario.id) else "") + (g.get("asunto") or ASUNTO_CLIENTE.format(cliente=cliente))
    texto = html_lib.escape(mensaje or PIE_CLIENTE).replace("\n", "<br>")
    firma = html_lib.escape(getattr(usuario, "nombre", "") or "")
    cuerpo = (f"<p>{texto}</p>"
              f"<p>La propuesta resume cómo trabajaríamos la inteligencia artificial con {html_lib.escape(cliente)}: "
              "gobierno con ISO/IEC 42001, seguridad de sus datos y un piloto de seis semanas sobre un solo proceso. "
              "Las cifras son supuestos de ejemplo, para reemplazar por sus datos en la primera semana.</p>"
              f"<p>{firma + '<br>' if firma else ''}{html_lib.escape(g.get('firma') or FIRMA_CLIENTE)}</p>")
    return asunto, cuerpo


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
    externo = _para_cliente(usuario.id)
    if externo:
        prueba = _prueba(usuario.id)
        if limpio["whatsapp"]:
            raise EnvioInvalido("En esta presentacion la propuesta va solo por correo.")
        if prueba and limpio["correos"] != [prueba]:
            raise EnvioInvalido(f"Modo prueba: la propuesta solo sale al correo de prueba ({prueba}).")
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
            asunto, cuerpo = _correo_de(usuario, limpio["mensaje"]) if externo else (ASUNTO, _cuerpo_correo(limpio["mensaje"]))
            crudo = apps_correo.armar_mime(de=conexion["cuenta"], para=correo, asunto=asunto, html=cuerpo,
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
    from . import presentacion

    if not presentacion.en_la_presentacion(usuario_id):
        return "Esto solo funciona cuando te hablan desde la presentacion."
    if presentacion.para_cliente(usuario_id):
        return None   # la propuesta la arma la pagina con lo que se ve: no hace falta un plan antes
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
    lo = _lo(usuario_id)
    if _para_cliente(usuario_id):
        if _partes(whatsapp):
            problemas.append("aqui la propuesta va solo por correo, no por WhatsApp")
            whatsapp = ""
        prueba = _prueba(usuario_id)
        if prueba:
            if correos and [c for c in re.split(r"[,;|\s]+", str(correos)) if c.strip() and c.strip().lower() != prueba.lower()]:
                problemas.append(f"modo prueba: va solo al correo de prueba {prueba}, no a los que dijeron")
            correos = prueba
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
        return (f"No queda nadie a quien mandar {lo}." + detalle_problemas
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
    print(f"[presentacion] {usuario_id} envio de {lo} preparado: "
          f"{json.dumps({k: v for k, v in pendiente.items() if k != 'mensaje'}, ensure_ascii=False)}")
    return (f"Envio de {lo} en PDF preparado (aun NO enviado): " + " y ".join(partes) + "."
            + (f" Con el mensaje: «{pendiente['mensaje']}»." if pendiente["mensaje"] else "")
            + " Sale del WhatsApp y del correo de quien presenta." + detalle_problemas
            + " Di a quien va (nombre y numero o correo)."
            + confirmacion.al_preparar("confirmar_envio_master_plan",
                                       "sale del WhatsApp y del correo de quien presenta"))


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
        return (f"No hay un envio de {_lo(usuario_id)} preparado (o pasaron mas de diez minutos). Preparalo otra vez "
                "con preparar_envio_master_plan.")
    pendiente = dato[0]
    orden = {"tipo": "presentacion", "orden": True, "accion": "enviarplan", "esperar_voz": False,
             "whatsapp": pendiente["whatsapp"], "correos": pendiente["correos"], "mensaje": pendiente["mensaje"]}
    print(f"[presentacion] {usuario_id} {json.dumps({k: v for k, v in orden.items() if k != 'mensaje'}, ensure_ascii=False)}")
    _marcar_en_marcha(usuario_id, "lo preparado")
    frase = f"Va. Sale en {CUENTA_SEGUNDOS} segundos; si quieres pararlo, di cancela."
    return ConAdjuntos(f"Todavia NO salio: en la pantalla corre una cuenta de {CUENTA_SEGUNDOS} segundos con un boton "
                       f"Cancelar y al llegar a cero la pagina arma el PDF y lo manda. Di ahora, tal cual y sin agregar "
                       f"nada: «{frase}» " + _SI_CANCELAN, [orden])


# --------------------------------------------------------------------------
# A quien va, en voz alta, y la cuenta regresiva
# --------------------------------------------------------------------------

_SI_CANCELAN = ("Si mientras corre la cuenta dicen «cancela», «para», «no», «espera», «no lo mandes» o «detente», "
                "llama de inmediato cancelar_envio_master_plan.")


def _nombre_dicho(destino: str) -> str:
    """«admin@neboaiconsulting.com» -> «admin»; un WhatsApp, su numero legible."""
    destino = str(destino or "")
    if destino.endswith("@s.whatsapp.net"):
        return telefono_legible(destino.split("@")[0])
    return destino.split("@")[0] or destino


def _lista_dicha(nombres: list[str]) -> str:
    """«a, b, c y d»; con mas de MAX_NOMBRES_DICHOS, los primeros y «y N mas»."""
    if len(nombres) > MAX_NOMBRES_DICHOS:
        primeros = MAX_NOMBRES_DICHOS - 1
        return ", ".join(nombres[:primeros]) + f" y {len(nombres) - primeros} más"
    if len(nombres) <= 1:
        return "".join(nombres)
    return ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _al_grupo(nombre: str) -> str:
    """«al Equipo de Nebo», pero «al grupo Gerencia»."""
    from . import grupos_envio

    primera = (grupos_envio.normal(nombre).split() or [""])[0]
    return f"al {nombre}" if primera in ("equipo", "grupo") else f"al grupo {nombre}"


def a_quien(nombre: str, correos: list[str], numeros: list[str]) -> str:
    """«al Equipo de Nebo: admin, edmond, jorge y lucas»."""
    return f"{_al_grupo(nombre)}: {_lista_dicha([_nombre_dicho(d) for d in list(correos) + list(numeros)])}"


def _marcar_en_marcha(usuario_id: str, quien: str) -> None:
    with _candado:
        _en_marcha[usuario_id] = (quien, time.time())


def cancelar(usuario_id: str):
    """«Cancela» durante la cuenta: la pagina para el envio (si todavia no salio) y lo dice en pantalla."""
    from . import presentacion
    from .herramientas import ConAdjuntos

    if not presentacion.en_la_presentacion(usuario_id):
        return "Esto solo funciona cuando te hablan desde la presentacion."
    lo = _lo(usuario_id)
    with _candado:
        _pendientes.pop(usuario_id, None)        # un envio preparado a mano tampoco queda para un «si» despues
        marcha = _en_marcha.pop(usuario_id, None)
    orden = {"tipo": "presentacion", "orden": True, "accion": "cancelarenvio", "esperar_voz": False}
    print(f"[presentacion] {usuario_id} {json.dumps(orden, ensure_ascii=False)}")
    # La orden va siempre (el servidor pudo reiniciar y no saber de la cuenta): a la pagina no le hace nada
    # si no hay envio en marcha.
    if not marcha or time.time() - marcha[1] > VENTANA_CANCELAR:
        return ConAdjuntos(f"No habia ningun envio de {lo} en marcha: no hay nada que cancelar. Dilo en una "
                           "frase corta.", [orden])
    return ConAdjuntos(f"Se paro el envio de {lo} ({marcha[0]}): si la cuenta regresiva seguia, no salio nada y "
                       "la pantalla lo muestra. Di SOLO «Cancelado, no se mandó nada». Pero si antes ya te habia llegado "
                       "el resultado de que salio, di en cambio que ya habia salido.", [orden])


# --------------------------------------------------------------------------
# Por voz, a un grupo guardado: directo, sin preparar ni confirmar
# --------------------------------------------------------------------------

def enviar_a_grupo(usuario_id: str, grupo: str, lo_que_dijo: str = "", mensaje: str = ""):
    """«Manda el master plan al equipo de JH»: busca el grupo guardado (grupos_envio) y le pasa a la
    pagina la orden de mandarlo, sin el paso de preparar y confirmar. No sale de una: Jarvis dice a quien
    va y la pagina cuenta CUENTA_SEGUNDOS con Cancelar antes de mandar. Si la pagina todavia no tiene
    master plan, lo arma primero con el mismo camino de «masterplan» y la cuenta empieza cuando esta
    listo. La pagina hace el envio (tiene el HTML) y al terminar le pasa el resultado a Jarvis para
    que lo diga en una frase.

    `lo_que_dijo` son las palabras de la persona: si nombran OTRO grupo que el elegido, o no nombran
    ninguno y hay varios, no se manda nada (el 11-dic «al equipo de Nebo» salio al Equipo de JH)."""
    from . import grupos_envio, paneles_jh, presentacion
    from .herramientas import ConAdjuntos

    if presentacion.para_cliente(usuario_id):
        return ("En esta presentacion no se manda nada a grupos: la propuesta va solo a un correo, preparado y "
                "confirmado. No mandaste nada.")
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
    dicho = " ".join(str(lo_que_dijo or "").split())[:300]
    if dicho:
        nombrados = grupos_envio.nombrados(dicho, grupos)
        if nombrados and all(g["id"] != hallado["id"] for g in nombrados):
            otro = nombrados[0]["nombre"]
            print(f"[presentacion] {usuario_id} grupo rechazado: eligio «{nombre}» pero dijo «{dicho}»")
            return (f"No mandaste nada: la persona dijo «{dicho}», que es «{otro}», no «{nombre}». Si pidio «{otro}», "
                    f"vuelve a llamar con ese grupo; si no esta claro, pregunta a cual en una frase corta.")
        if not nombrados and len(grupos) > 1:
            return (f"No mandaste nada: en lo que dijo («{dicho}») no nombra ningun grupo y hay varios "
                    f"({grupos_envio.en_texto(grupos)}). Pregunta a cual en una frase corta.")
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
    print(f"[presentacion] {usuario_id} master plan al grupo «{nombre}» (dijo «{dicho}»): "
          f"{json.dumps({k: v for k, v in orden.items() if k != 'mensaje'}, ensure_ascii=False)}")
    _marcar_en_marcha(usuario_id, f"al grupo «{nombre}»")
    cuenta = grupos_envio.cuantos(hallado)
    if presentacion.ultimo_plan(usuario_id):
        frase = f"Lo mando {a_quien(nombre, correos, numeros)}. Tienes {CUENTA_SEGUNDOS} segundos para cancelar."
        texto = (f"Todavia NO salio: en la pantalla corre una cuenta de {CUENTA_SEGUNDOS} segundos con un boton "
                 f"Cancelar y al llegar a cero se manda al grupo «{nombre}» ({cuenta}). Di ahora, tal cual y sin "
                 f"agregar nada: «{frase}» " + _SI_CANCELAN + " Cuando salga te llega el resultado y ahi lo dices.")
    else:
        frase = (f"Primero armo el plan. Después lo mando {a_quien(nombre, correos, numeros)}, con "
                 f"{CUENTA_SEGUNDOS} segundos para cancelar.")
        texto = (f"Todavia no habia master plan: se esta armando (como medio minuto) y, cuando este, la pantalla "
                 f"cuenta {CUENTA_SEGUNDOS} segundos con un boton Cancelar antes de mandarlo al grupo «{nombre}» "
                 f"({cuenta}). Di ahora, tal cual y sin agregar nada: «{frase}» No inventes el plan. "
                 + _SI_CANCELAN + " Sirve tambien mientras se arma. Cuando salga te llega el resultado y ahi lo dices.")
    return ConAdjuntos(texto, [orden])
