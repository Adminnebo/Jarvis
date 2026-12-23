"""Mandar fotos, fichas tecnicas y cotizaciones a un numero de WhatsApp.

Va por Evolution API, que maneja un numero como WhatsApp Web. Un mensaje
mandado no se puede deshacer, asi que siempre en dos pasos: preparar() arma el
envio y devuelve el resumen para leerselo a la persona; confirmar() lo manda
solo despues del "si". Con voz esto importa: un numero mal oido le llega a otro.

WhatsApp bloquea numeros que mandan mucho a gente que no les escribio, asi que
hay un tope por hora. Cada envio queda anotado en data/envios_whatsapp.jsonl.

Desde 2026-12-17 (decision de Ed) las fotos, fichas y cotizaciones salen del WhatsApp
de QUIEN las manda (su instancia de Evolution, conectada en Integraciones), no del
numero central. Desde 2026-12-18 (decision de Ed), quien no lo tiene vinculado manda por
el numero de Camila a traves del panel de JH (envio_camila.py). Si el cliente no le escribio a
Camila en las ultimas 24 horas, las cotizaciones y fichas salen con su plantilla aprobada (el
panel la elige y la cobra); las fotos no tienen plantilla y no salen, y Jarvis lo dice.
Los avisos de Jarvis a la propia persona (enviar_texto) siguen por el numero central.

Hay una instancia principal y una de respaldo (otro numero) para esos avisos. Cada
mensaje sale por la principal; si da cualquier error, se reintenta por el respaldo. WhatsApp
cierra sesiones vinculadas sin avisar (paso el 17/09: LOGOUT 401 a media
manana) y con un solo numero todo envio fallaba hasta volver a escanear el QR.
"""

import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from urllib.parse import quote

import httpx

from . import confirmacion, envio_camila, pipeline_jh, rutas

MAX_POR_HORA = 20
VIGENCIA_PENDIENTE = 10 * 60
MAX_ARCHIVOS = 10
MARCA = "JH Electroalambres"

# Enlace firmado para las cotizaciones (bucket privado): Evolution lo descarga
# en el momento, asi que basta con pocos minutos.
FIRMA_ENVIO = 600

PREFIJOS_RD = ("809", "829", "849")

# Evolution acepta el mensaje al instante (PENDING) y WhatsApp lo rechaza uno o
# dos segundos despues: el 17/09 nebo-wa devolvia un id para cada archivo y
# todos terminaban en ERROR, sin que llegara nada ni se probara el respaldo.
# Por eso un envio solo cuenta cuando WhatsApp lo confirma.
ESPERA_CONFIRMACION = 8.0
CADA = 0.7
ACEPTADO = {"SERVER_ACK", "DELIVERY_ACK", "READ", "PLAYED"}


class ErrorEnvio(Exception):
    """Un problema que el modelo puede explicar o corregir."""


def _env(nombre: str) -> str:
    return os.getenv(nombre, "").strip()


def configurado() -> bool:
    return all(_env(v) for v in ("EVOLUTION_URL", "EVOLUTION_API_KEY", "EVOLUTION_INSTANCIA"))


def instancias() -> list[str]:
    """Primero la principal y despues, si la hay, la de respaldo."""
    lista: list[str] = []
    for nombre in (_env("EVOLUTION_INSTANCIA"), _env("EVOLUTION_INSTANCIA_RESPALDO")):
        if nombre and nombre not in lista:
            lista.append(nombre)
    return lista


SIN_WHATSAPP_PROPIO = (
    "No tienes tu WhatsApp conectado en Jarvis, y las cotizaciones, fichas y fotos salen de tu "
    "propio WhatsApp. Conectalo en Integraciones > WhatsApp y vuelve a pedirlo. No salio nada."
)


CAMILA = "camila"


def canal_de(id_usuario: str) -> tuple[str, str]:
    """(instancia, numero) por donde sale: su WhatsApp si lo tiene vinculado; si no, el
    de Camila por el panel (CAMILA, numero de Camila). Sin ninguno de los dos: ErrorEnvio."""
    try:
        return instancia_propia(id_usuario)
    except ErrorEnvio:
        if not envio_camila.configurado():
            raise
    return CAMILA, envio_camila.numero()


def instancia_propia(id_usuario: str) -> tuple[str, str]:
    """(instancia de Evolution, numero) del WhatsApp de la persona. Sin conectar: ErrorEnvio."""
    from . import integraciones, whatsapp_chats

    instancia = whatsapp_chats._instancia(id_usuario)
    if not instancia:
        raise ErrorEnvio(SIN_WHATSAPP_PROPIO)
    fila = integraciones.instancia_evolution(id_usuario) or {}
    return instancia, str(fila.get("numero") or "")


# Los numeros de las instancias de Evolution de Jarvis. Si alguien pone su propio
# WhatsApp (conectado por Zernio) como numero de avisos, cada aviso le entra como
# mensaje nuevo: whatsapp_chats.py los reconoce con esto y no los clasifica.
_propios: tuple[float, set[str]] = (0.0, set())


def numeros_propios() -> set[str]:
    """Digitos de los numeros de Evolution de Jarvis (cache de 1 h) + JARVIS_WHATSAPP_PROPIOS."""
    global _propios
    if time.time() - _propios[0] < 3600:
        return _propios[1]
    numeros = {re.sub(r"\D", "", n) for n in _env("JARVIS_WHATSAPP_PROPIOS").split(",")
               if re.sub(r"\D", "", n)}
    if configurado():
        try:
            respuesta = httpx.get(f"{_env('EVOLUTION_URL').rstrip('/')}/instance/fetchInstances",
                                  headers={"apikey": _env("EVOLUTION_API_KEY")}, timeout=15)
            nuestras = set(instancias())
            for item in respuesta.json() if respuesta.status_code < 400 else []:
                datos = item.get("instance", item) if isinstance(item, dict) else {}
                if (datos.get("name") or datos.get("instanceName")) not in nuestras:
                    continue
                dueno = str(datos.get("ownerJid") or datos.get("owner") or "").split("@")[0]
                if re.sub(r"\D", "", dueno):
                    numeros.add(re.sub(r"\D", "", dueno))
        except Exception:  # noqa: BLE001 - sin Evolution solo queda la variable
            pass
    _propios = (time.time(), numeros)
    return numeros


# --------------------------------------------------------------------------
# Numeros
# --------------------------------------------------------------------------

def normalizar_numero(texto: str) -> str:
    """Solo digitos y con codigo de pais. Los de RD sin el 1 lo reciben."""
    digitos = re.sub(r"\D", "", texto or "")
    if len(digitos) == 10 and digitos.startswith(PREFIJOS_RD):
        return "1" + digitos
    if 11 <= len(digitos) <= 15:
        return digitos
    raise ErrorEnvio(
        f"El numero '{texto}' no parece valido. Pidelo completo: diez digitos si "
        "es de Republica Dominicana, o con el codigo de pais si es de otro lugar."
    )


def legible(numero: str) -> str:
    if len(numero) == 11 and numero.startswith("1"):
        return f"+1 {numero[1:4]}-{numero[4:7]}-{numero[7:]}"
    return f"+{numero}"


# --------------------------------------------------------------------------
# Envio pendiente
# --------------------------------------------------------------------------

@dataclass
class Pendiente:
    numero: str
    archivos: list[dict]
    creado: float = field(default_factory=time.time)
    nombre: str = ""          # a quien, si se pidio por nombre ("mandasela a Jonas")
    canal: str = ""           # CAMILA si sale por el numero de Camila; vacio = su WhatsApp


_pendientes: dict[str, Pendiente] = {}
_enviados: deque = deque()
_candado = threading.Lock()

NOMBRE = {"imagen": "imagen", "ficha": "ficha tecnica", "cotizacion": "cotizacion"}


def _archivos_de_productos(codigos: str, tipo: str, nombres: str) -> tuple[list[dict], list[str]]:
    from . import archivos

    tipos = {"imagen": ["imagen"], "ficha": ["ficha"], "ambas": ["imagen", "ficha"]}.get(
        (tipo or "ambas").strip().lower()
    )
    if tipos is None:
        raise ErrorEnvio("'tipo' tiene que ser 'imagen', 'ficha' o 'ambas'.")
    if not archivos.configurado():
        raise ErrorEnvio("Las imagenes y fichas tecnicas no estan configuradas.")

    lista = []
    for crudo in (codigos or "").split(","):
        codigo = archivos.normalizar(crudo)
        if codigo and codigo not in lista:
            lista.append(codigo)
    titulos = [n.strip() for n in (nombres or "").split("|")]
    titulo_de = {c: (titulos[i] if i < len(titulos) and titulos[i] else c) for i, c in enumerate(lista)}

    encontrados, faltan = archivos.buscar(lista, tipos)
    salida = [
        {
            "tipo": a["tipo"], "referencia": a["codigo"], "titulo": titulo_de[a["codigo"]],
            "url": a["url"], "archivo": a["archivo"],
        }
        for a in encontrados
    ]
    return salida, [f"{NOMBRE[t]} de {titulo_de[c]}" for c, t in faltan]


def _archivo_de_cotizacion(numero: str, id_usuario: str = "") -> dict:
    from . import cotizaciones, erp

    try:
        del_erp = erp.cotizacion_para_envio(id_usuario, numero)
    except erp.ErrorErp as error:
        raise ErrorEnvio(str(error)) from None
    if del_erp:
        return {"tipo": "cotizacion", "archivo": del_erp["url"], **del_erp}
    numero = re.sub(r"^\s*JH\s*[-#]?\s*(?=\d)", "", str(numero or ""), flags=re.IGNORECASE)   # «JH-123»: la de JH
    if not cotizaciones.configurado():
        raise ErrorEnvio("Las cotizaciones no estan configuradas.")
    try:
        # Las JV ya tienen su PDF; las de JH (numero tipo 3813) se generan al vuelo.
        datos = cotizaciones.archivo_para_envio(numero)
    except cotizaciones.ErrorCotizacion as error:
        raise ErrorEnvio(str(error)) from None
    # La URL se firma al enviar: el enlace dura poco y el "si" puede tardar.
    return {"tipo": "cotizacion", "referencia": datos["referencia"], "titulo": datos["titulo"],
            "ruta": datos["ruta"], "archivo": datos["ruta"], "total": datos.get("total")}


def _destino(id_usuario: str, texto: str) -> tuple[str, str]:
    """(numero, nombre del contacto). Acepta un numero o el nombre de alguien de los
    contactos o chats del WhatsApp de la persona (whatsapp_chats.contactos_por_nombre)."""
    from . import parecidos, whatsapp_agenda, whatsapp_chats

    try:
        return normalizar_numero(texto), ""
    except ErrorEnvio:
        if not parecidos.tiene_letras(texto):
            raise
    try:
        hallados = whatsapp_chats.contactos_por_nombre(id_usuario, texto)
    except Exception as error:  # noqa: BLE001 - sin contactos, se pide el numero
        print(f"  AVISO: no se pudieron leer los contactos de WhatsApp: {type(error).__name__}")
        hallados = []
    if not hallados:
        # Sin su WhatsApp conectado (sale por el de Camila) no hay chats donde buscar, pero los contactos que
        # guardo en Jarvis si valen: «mandaselo a Lucas» pedia el numero cada vez (2026-12-23).
        guardados = [{"nombre": n, "numero": numero} for numero, n in whatsapp_agenda.nombres(id_usuario).items()
                     if numero.isdigit()]
        hallados = ([c for c in guardados if parecidos.coincide(texto, c["nombre"])]
                    or [c for c in guardados if parecidos.parecido(texto, c["nombre"])])
    if len(hallados) == 1:
        return normalizar_numero(hallados[0]["numero"]), hallados[0]["nombre"]
    if not hallados:
        raise ErrorEnvio(
            f"No encontre a «{texto.strip()}» en los contactos ni en los chats de su WhatsApp. "
            "Pidele el numero (diez digitos si es de Republica Dominicana)."
        )
    opciones = "; ".join(f"{h['nombre']} ({legible(normalizar_numero(h['numero']))})"
                         for h in hallados[:whatsapp_chats.MAX_CANDIDATOS])
    mas = f" y {len(hallados) - whatsapp_chats.MAX_CANDIDATOS} mas" if len(hallados) > whatsapp_chats.MAX_CANDIDATOS else ""
    raise ErrorEnvio(f"Hay {len(hallados)} contactos que coinciden con «{texto.strip()}»: {opciones}{mas}. "
                     "Pregunta a cual (o pide el numero) y vuelve a preparar con ese numero.")


def preparar(id_usuario: str, numero: str, codigos: str = "", tipo: str = "ambas",
             nombres: str = "", cotizacion: str = "") -> str:
    canal, numero_propio = canal_de(id_usuario)   # sin su WhatsApp ni el de Camila, ni se prepara
    por_camila = canal == CAMILA
    destino, nombre_contacto = _destino(id_usuario, numero)

    lista: list[dict] = []
    no_hay: list[str] = []
    if (codigos or "").strip():
        lista, no_hay = _archivos_de_productos(codigos, tipo, nombres)
    if (cotizacion or "").strip():
        lista.append(_archivo_de_cotizacion(cotizacion, id_usuario))

    if not lista:
        detalle = f" No existe {', '.join(no_hay)}." if no_hay else ""
        raise ErrorEnvio(
            "No hay nada que enviar." + detalle + " Di que ese archivo no existe; "
            "no mandes el de otro producto."
        )
    if len(lista) > MAX_ARCHIVOS:
        raise ErrorEnvio(f"Son {len(lista)} archivos; como mucho {MAX_ARCHIVOS} por envio.")

    with _candado:
        _pendientes[id_usuario] = Pendiente(destino, lista, nombre=nombre_contacto,
                                            canal=CAMILA if por_camila else "")

    que = ", ".join(_descripcion(a) for a in lista)
    faltan = f" No existe {', '.join(no_hay)}, eso no va." if no_hay else ""
    a_quien = (f"al WhatsApp de {nombre_contacto} ({legible(destino)}, sacado de sus contactos)"
               if nombre_contacto else f"al WhatsApp {legible(destino)}")
    return (
        f"Envio preparado (aun NO enviado) {a_quien}: {que}.{faltan} "
        + (f"Sale por el numero de Camila ({numero_propio}) porque la persona no tiene su WhatsApp "
           "vinculado en Jarvis. Si el cliente no le escribio a Camila en las ultimas 24 horas, la "
           "cotizacion o ficha le llega con un mensaje de plantilla, y las fotos no salen. No lo "
           "cuentes ahora: si al enviar sale con plantilla, el resultado lo dice. " if por_camila
           else f"Sale del WhatsApp de la persona ({legible(numero_propio)}). " if numero_propio
           else "Sale del WhatsApp de la persona. ")
        # Ed (2026-12-21): «mandale la cotizacion a Carlos» -> «Listo, se la mande a Carlos»,
        # no «dejame verificar a Carlos». Un solo contacto con ese nombre ya no se pregunta;
        # el nombre completo en la respuesta deja ver si era otro.
        + (f"Si confirmas de una, despues di solo que quedo enviado a {nombre_contacto}, con ese "
           "nombre completo; el numero no se lee. Si preguntas, di a quien va y lo que se manda."
           if nombre_contacto else "Al preguntar, di el numero (por voz, cifra por cifra) y lo que se va a mandar.")
        + confirmacion.al_preparar("confirmar_envio_whatsapp")
    )


def _descripcion(archivo: dict) -> str:
    if archivo["tipo"] == "cotizacion":
        return f"la cotizacion {archivo['referencia']} de {archivo['titulo']}"
    return f"{NOMBRE[archivo['tipo']]} de {archivo['titulo']}"


def pendiente_de(id_usuario: str) -> Pendiente | None:
    with _candado:
        pendiente = _pendientes.get(id_usuario)
    if pendiente and time.time() - pendiente.creado > VIGENCIA_PENDIENTE:
        return None
    return pendiente


# --------------------------------------------------------------------------
# Evolution
# --------------------------------------------------------------------------

def _cuerpo(archivo: dict, destino: str) -> dict:
    if archivo["tipo"] == "imagen":
        extension = archivo["archivo"].rsplit(".", 1)[-1].lower()
        return {
            "number": destino, "mediatype": "image",
            "mimetype": "image/jpeg" if extension in ("jpg", "jpeg") else f"image/{extension}",
            "media": archivo["url"], "fileName": archivo["archivo"],
            "caption": f"{MARCA} · {archivo['titulo']}",
        }
    if archivo["tipo"] == "ficha":
        return {
            "number": destino, "mediatype": "document", "mimetype": "application/pdf",
            "media": archivo["url"], "fileName": f"Ficha tecnica {archivo['referencia']}.pdf",
            "caption": f"{MARCA} · Ficha técnica de {archivo['titulo']}",
        }
    from . import cotizaciones

    return {
        "number": destino, "mediatype": "document", "mimetype": "application/pdf",
        "media": archivo.get("url") or cotizaciones.firmar(archivo["ruta"], FIRMA_ENVIO),   # url: la del ERP
        "fileName": cotizaciones.nombre_de_archivo(archivo["titulo"], archivo["referencia"]),
        "caption": f"{MARCA} · Cotización {archivo['referencia']}",
    }


def _enviar_media(cuerpo: dict, instancia: str) -> str:
    """Manda un archivo por esa instancia y devuelve el id del mensaje."""
    # El nombre puede llevar espacios y parentesis: "nebo-wa (Respaldo)".
    respuesta = httpx.post(
        f"{_env('EVOLUTION_URL').rstrip('/')}/message/sendMedia/{quote(instancia, safe='')}",
        headers={"apikey": _env("EVOLUTION_API_KEY")},
        json=cuerpo, timeout=90,
    )
    if respuesta.status_code >= 400:
        try:
            detalle = json.dumps(respuesta.json(), ensure_ascii=False)[:300]
        except ValueError:
            detalle = respuesta.text[:300]
        raise RuntimeError(f"Evolution respondio {respuesta.status_code}: {detalle}")
    identificador = str((respuesta.json().get("key") or {}).get("id") or "")
    _esperar_confirmacion(instancia, identificador)
    return identificador


def enviar_texto(numero: str, texto: str) -> None:
    """Un mensaje de texto (los avisos de correo). Prueba la principal y luego el respaldo."""
    destino = normalizar_numero(numero)
    ultimo: Exception | None = None
    for instancia in instancias():
        try:
            respuesta = httpx.post(
                f"{_env('EVOLUTION_URL').rstrip('/')}/message/sendText/{quote(instancia, safe='')}",
                headers={"apikey": _env("EVOLUTION_API_KEY")},
                json={"number": destino, "text": texto}, timeout=30,
            )
            if respuesta.status_code >= 400:
                raise RuntimeError(f"Evolution respondio {respuesta.status_code}: {respuesta.text[:300]}")
            _esperar_confirmacion(instancia, str((respuesta.json().get("key") or {}).get("id") or ""))
            return
        except Exception as error:  # noqa: BLE001 - se prueba la siguiente instancia
            ultimo = error
    raise ErrorEnvio(explicar(ultimo) if ultimo else "WhatsApp no esta configurado")


def _estados(instancia: str, identificador: str) -> list[str]:
    respuesta = httpx.post(
        f"{_env('EVOLUTION_URL').rstrip('/')}/chat/findMessages/{quote(instancia, safe='')}",
        headers={"apikey": _env("EVOLUTION_API_KEY")},
        json={"where": {"key": {"id": identificador}}, "limit": 1},
        timeout=15,
    )
    respuesta.raise_for_status()
    datos = respuesta.json()
    registros = datos.get("messages", {}).get("records", []) if isinstance(datos, dict) else datos
    if not registros:
        return []
    return [str(u.get("status")) for u in registros[0].get("MessageUpdate") or []]


def _esperar_confirmacion(instancia: str, identificador: str) -> None:
    """Espera a que WhatsApp acepte o rechace el mensaje.

    Si lo rechaza (ERROR), lanza y se prueba la siguiente instancia. Si pasado
    el tope sigue pendiente —un archivo grande puede tardar en subir— se da por
    enviado: no hay forma de saber mas, y reintentar podria duplicarlo.
    """
    if not identificador:
        return
    limite = time.monotonic() + ESPERA_CONFIRMACION
    while time.monotonic() < limite:
        time.sleep(CADA)
        try:
            estados = _estados(instancia, identificador)
        except Exception:  # noqa: BLE001 - sin poder mirar, no se castiga el envio
            return
        if "ERROR" in estados:
            raise RuntimeError("WhatsApp rechazo el mensaje (estado ERROR)")
        if ACEPTADO & set(estados):
            return


def explicar(error: Exception) -> str:
    """El motivo en palabras, para que Jarvis lo diga sin leer un JSON."""
    if isinstance(error, httpx.TimeoutException):
        return "WhatsApp no respondio a tiempo"
    if isinstance(error, httpx.RequestError):
        return "no se pudo contactar el servidor de WhatsApp"
    texto = str(error).lower()
    if "estado error" in texto:
        return "WhatsApp rechazo el envio desde ese numero"
    if "connection closed" in texto or "precondition required" in texto:
        return "ese WhatsApp esta desconectado y hay que volver a vincularlo"
    if '"exists": false' in texto or '"exists":false' in texto:
        return "ese numero no tiene WhatsApp"
    if "respondio 404" in texto:
        return "esa instancia no existe en el servidor de WhatsApp"
    if "respondio 401" in texto or "respondio 403" in texto:
        return "el servidor de WhatsApp rechazo la clave de acceso"
    if "respondio 400" in texto:
        return "WhatsApp rechazo el mensaje"
    return "fallo el servidor de WhatsApp"


def _anotar(registro: dict) -> None:
    try:
        with _candado, rutas.archivo("envios_whatsapp.jsonl").open("a", encoding="utf-8") as salida:
            salida.write(json.dumps(registro, ensure_ascii=False) + "\n")
    except OSError:
        pass   # anotar no debe impedir el envio


def _cupo(cuantos: int) -> None:
    ahora = time.time()
    with _candado:
        while _enviados and ahora - _enviados[0] > 3600:
            _enviados.popleft()
        if len(_enviados) + cuantos > MAX_POR_HORA:
            raise ErrorEnvio(
                f"Se llego al tope de {MAX_POR_HORA} envios por hora, para cuidar el "
                "numero de un bloqueo de WhatsApp. Intentalo mas tarde."
            )
        _enviados.extend([ahora] * cuantos)


def confirmar(id_usuario: str, nombre_usuario: str) -> str:
    pendiente = pendiente_de(id_usuario)
    if pendiente is None:
        raise ErrorEnvio(
            "No hay un envio pendiente (o pasaron mas de diez minutos). Preparalo "
            "otra vez con preparar_envio_whatsapp."
        )
    # Se saca antes de mandar: un "si" repetido no debe enviar dos veces.
    with _candado:
        _pendientes.pop(id_usuario, None)

    if pendiente.canal == CAMILA:
        return _confirmar_por_camila(id_usuario, nombre_usuario, pendiente)

    # Del WhatsApp de quien manda, nunca del numero central (si se desconecto entre preparar
    # y el "si", no sale nada).
    propia, _ = instancia_propia(id_usuario)
    _cupo(len(pendiente.archivos))

    orden = [propia]
    principal = orden[0]
    enviados, fallidos = [], []
    motivos_principal: list[str] = []

    for archivo in pendiente.archivos:
        registro = {
            "cuando": datetime.now().isoformat(timespec="seconds"),
            "usuario": nombre_usuario, "numero": pendiente.numero,
            "tipo": archivo["tipo"], "referencia": archivo["referencia"],
        }
        errores: list[tuple[str, Exception]] = []
        try:
            cuerpo = _cuerpo(archivo, pendiente.numero)
        except Exception as error:  # noqa: BLE001 - p. ej. no se pudo firmar la cotizacion
            errores.append(("", error))
            cuerpo = None

        for instancia in (list(orden) if cuerpo else []):
            try:
                registro["id"] = _enviar_media(cuerpo, instancia)
            except Exception as error:  # noqa: BLE001 - se prueba con la siguiente
                errores.append((instancia, error))
                continue
            registro.update(ok=True, instancia=instancia)
            enviados.append(_descripcion(archivo))
            if archivo["tipo"] == "cotizacion":
                # Si es de la serie de Jarvis en JH, su tarjeta del panel pasa a "Cotizacion
                # Enviada". En segundo plano; si el panel falla, solo queda en el log.
                pipeline_jh.enviada(archivo["referencia"], pendiente.numero, archivo.get("titulo") or "",
                                    archivo.get("total"))
            if instancia != orden[0]:
                # La principal esta fallando: el resto del envio va primero por
                # la que si funciono, sin esperar otro error.
                orden.remove(instancia)
                orden.insert(0, instancia)
            break
        else:
            registro["ok"] = False

        for instancia, error in errores:
            if instancia == principal:
                motivos_principal.append(explicar(error))
        if errores:
            registro["errores"] = [f"{i or 'preparar'}: {str(e)[:200]}" for i, e in errores]
        if not registro["ok"]:
            motivos = "; ".join(
                f"por {'su WhatsApp' if i == principal else 'el de respaldo' if i else 'preparacion'}, {explicar(e)}"
                for i, e in errores
            )
            fallidos.append(f"{_descripcion(archivo)} ({motivos})")
        _anotar(registro)

    if not enviados:
        # Nada salio: se deja preparado para que "intentalo de nuevo" funcione.
        with _candado:
            _pendientes.setdefault(id_usuario, Pendiente(pendiente.numero, pendiente.archivos,
                                                          nombre=pendiente.nombre))

    partes = []
    if enviados:
        quien = f"{pendiente.nombre} ({legible(pendiente.numero)})" if pendiente.nombre else legible(pendiente.numero)
        partes.append(f"Enviado por WhatsApp a {quien}: {', '.join(enviados)}.")
        if motivos_principal and len(orden) > 1:
            partes.append(
                f"Salio por el numero de respaldo porque el principal fallo "
                f"({motivos_principal[0]}); mencionalo en una frase."
            )
    if fallidos:
        partes.append(
            f"No se pudo enviar: {'; '.join(fallidos)}. Dilo con calma en una o dos "
            "frases, con el motivo, sin leer codigos de error."
        )
        if not enviados:
            partes.append("El envio sigue preparado: si lo pide, se puede reintentar con confirmar_envio_whatsapp.")
    return " ".join(partes)


def _plantilla_de(archivo: dict, pendiente: Pendiente) -> dict:
    """Con que plantilla sale si la ventana de 24 h esta cerrada (el panel decide si hace
    falta). Las fotos no tienen: sin ventana no salen."""
    if archivo["tipo"] == "cotizacion":
        return {"plantilla": {"tipo": "cotizacion", "cliente": archivo.get("titulo") or pendiente.nombre,
                              "numero": archivo["referencia"]}}
    if archivo["tipo"] == "ficha":
        return {"plantilla": {"tipo": "ficha", "cliente": pendiente.nombre, "producto": archivo.get("titulo")}}
    return {}


def _confirmar_por_camila(id_usuario: str, nombre_usuario: str, pendiente: Pendiente) -> str:
    """Manda el envio por el numero de Camila (el panel de JH). Todo en una llamada."""
    _cupo(len(pendiente.archivos))
    quien = f"{pendiente.nombre} ({legible(pendiente.numero)})" if pendiente.nombre else legible(pendiente.numero)
    cuerpos, fallidos = [], []
    for archivo in pendiente.archivos:
        try:
            cuerpos.append((archivo, {**envio_camila.archivo_de(_cuerpo(archivo, pendiente.numero)),
                                      **_plantilla_de(archivo, pendiente)}))
        except Exception as error:  # noqa: BLE001 - p. ej. no se pudo firmar la cotizacion
            fallidos.append(f"{_descripcion(archivo)} ({explicar(error)})")

    def guardar_para_reintentar() -> None:
        with _candado:
            _pendientes.setdefault(id_usuario, pendiente)

    def anotar(archivo: dict, ok: bool, **extra) -> None:
        _anotar({"cuando": datetime.now().isoformat(timespec="seconds"), "usuario": nombre_usuario,
                 "numero": pendiente.numero, "tipo": archivo["tipo"], "referencia": archivo["referencia"],
                 "instancia": CAMILA, "ok": ok, **extra})

    resultados: list[dict] = []
    if cuerpos:
        try:
            resultados = envio_camila.enviar(pendiente.numero, [c for _, c in cuerpos], nombre_usuario)
        except envio_camila.VentanaCerrada as error:
            for archivo, _ in cuerpos:
                anotar(archivo, False, errores=["camila: ventana de 24 h cerrada"])
            guardar_para_reintentar()   # si el cliente escribe en estos minutos, basta con reintentar
            return (f"No salio nada a {quien}: {error} Dilo con calma en una o dos frases y da las "
                    f"opciones: que el cliente le escriba a Camila ({envio_camila.numero()}) y se vuelve "
                    "a intentar, o que la persona vincule su WhatsApp en Integraciones > WhatsApp para "
                    "mandarlo desde el suyo.")
        except envio_camila.ErrorPanel as error:
            for archivo, _ in cuerpos:
                anotar(archivo, False, errores=[f"camila: {error}"])
            guardar_para_reintentar()
            return (f"No se pudo enviar a {quien} por el numero de Camila: {error}. Dilo con calma en "
                    "una frase. El envio sigue preparado: si lo pide, se puede reintentar con "
                    "confirmar_envio_whatsapp.")

    enviados, con_plantilla, sin_ventana = [], [], []
    for (archivo, _), resultado in zip(cuerpos, resultados):
        anotar(archivo, resultado["ok"], id=resultado.get("wamid"),
               **({} if resultado["ok"] else {"errores": [f"camila: {str(resultado.get('error'))[:200]}"]}))
        if resultado["ok"]:
            enviados.append(_descripcion(archivo))
            if resultado.get("via") == "plantilla":
                con_plantilla.append(_descripcion(archivo))
            if archivo["tipo"] == "cotizacion":
                pipeline_jh.enviada(archivo["referencia"], pendiente.numero, archivo.get("titulo") or "",
                                    archivo.get("total"))
        elif resultado.get("error") == "ventana_cerrada":
            sin_ventana.append(_descripcion(archivo))
        else:
            fallidos.append(f"{_descripcion(archivo)} (WhatsApp lo rechazo por el numero de Camila)")

    partes = []
    if enviados:
        partes.append(f"Enviado por WhatsApp a {quien} desde el numero de Camila: {', '.join(enviados)}. "
                      "Queda en el chat del cliente en el panel de JH.")
    if con_plantilla:
        partes.append(f"El cliente no le habia escrito a Camila en las ultimas 24 horas, asi que "
                      f"{', '.join(con_plantilla)} salio con el mensaje de plantilla de JH (asi lo exige "
                      "WhatsApp). Mencionalo en una frase.")
    if sin_ventana:
        partes.append(f"No salio {', '.join(sin_ventana)}: las fotos no tienen plantilla y el cliente no le "
                      "escribio a Camila en las ultimas 24 horas. Dilo en una frase: sale si el cliente le "
                      "escribe a Camila, o desde su WhatsApp si lo vincula en Integraciones.")
    if fallidos:
        partes.append(f"No se pudo enviar: {'; '.join(fallidos)}. Dilo con calma en una o dos frases, "
                      "sin leer codigos de error.")
        if not enviados:
            guardar_para_reintentar()
            partes.append("El envio sigue preparado: si lo pide, se puede reintentar con confirmar_envio_whatsapp.")
    return " ".join(partes)
