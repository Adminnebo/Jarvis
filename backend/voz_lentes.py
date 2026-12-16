"""Voz en vivo de los lentes, directo en Jarvis (lo que antes hacia su puente).

Los lentes no pueden usar WebRTC como la web y el reloj: el audio tiene que
entrar y salir por el enlace Bluetooth de los lentes, y esa eleccion la hace
la app, no una libreria. Asi que la app manda PCM crudo por un WebSocket y
Jarvis abre por su cuenta la sesion de OpenAI Realtime, tambien por WebSocket.

El protocolo con la app es el mismo que hablaba el puente, para que la app
cambie solo de direccion y de llave:

- app -> Jarvis: binario = PCM 16-bit mono a 16 kHz (el microfono).
  Texto JSON: {"tipo": "fin"} cierra el turno a mano; {"tipo": "imagen", ...}
  es la foto que se le pidio con "captura".
- Jarvis -> app: binario = PCM 16-bit mono a 24 kHz (la voz de Jarvis).
  Texto JSON con "tipo": listo, transcripcion, finTurno, interrumpir, captura,
  imagen_jarvis, documento_jarvis, aviso, error, fin.

La diferencia con el puente es de quien es la sesion: entra con la llave del
aparato de cada persona (o con su sesion de la app), asi que la memoria, las
integraciones y el gasto son de esa persona y de su organizacion, con su margen.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
import time
import uuid
from array import array
from datetime import datetime, timezone
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import acceso, cerebro, claves_propias, consumo, continuidad, dispositivos, herramientas, memoria, supabase_sesion, voz_registro

URL_REALTIME = "wss://api.openai.com/v1/realtime"

#: Lo que habla Realtime: PCM 16-bit mono a 24 kHz.
TASA_OPENAI = 24_000
#: Lo que graban los lentes: el enlace SCO no da mas que esto.
TASA_LENTES = 16_000

# El detector de turno de la PC esta pensado para alguien sentado frente a la
# laptop (700 ms de silencio). Con los lentes puestos y caminando eso se siente
# lento: estos son los numeros que el puente ya habia afinado midiendo.
SILENCIO_MS = int(os.getenv("JARVIS_LENTES_SILENCIO_MS", "300"))
PREFIJO_MS = int(os.getenv("JARVIS_LENTES_PREFIJO_MS", "200"))
UMBRAL = float(os.getenv("JARVIS_LENTES_UMBRAL", "0.55"))
# El microfono de unos lentes esta a centimetros de la boca.
MICROFONO = os.getenv("JARVIS_LENTES_MICROFONO", "near_field")

FOTO_ESPERA_S = float(os.getenv("JARVIS_LENTES_FOTO_ESPERA_S", "60"))
FOTO_MAX_BYTES = int(os.getenv("JARVIS_LENTES_FOTO_MAX_KB", "1500")) * 1024
FOTOS_POR_MINUTO = int(os.getenv("JARVIS_LENTES_FOTOS_POR_MINUTO", "10"))
MAX_ADJUNTOS = 6

NOMBRE_HERRAMIENTA_FOTO = "tomar_foto"

HERRAMIENTA_FOTO = {
    "type": "function",
    "name": NOMBRE_HERRAMIENTA_FOTO,
    "description": (
        "Toma una foto con la camara de los lentes que lleva puestos el usuario: "
        "captura lo que tiene delante en este momento. Usala siempre que para "
        "responder haga falta ver, aunque el usuario no diga 'foto': cuando se "
        "refiere a algo con 'esto', 'eso', 'aqui' o 'lo que tengo delante', o "
        "pregunta que es, que dice, cuanto cuesta, de que marca es, si sirve o "
        "como se usa algo que tiene enfrente. Ejemplos: 'que es esto que tengo al "
        "frente', 'lee esto', 'cuanto vale esto', 'mira aqui'. No preguntes si "
        "quiere que la tomes: tomala. No la uses si para responder no hace falta "
        "ver. Antes de llamarla di algo muy corto, como 'a ver' o 'dejame mirar', "
        "para que el usuario no se quede en silencio."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "motivo": {
                "type": "string",
                "description": "Para que se toma la foto, en pocas palabras. Ej: 'leer la etiqueta'.",
            },
            "camara": {
                "type": "string",
                "enum": ["lentes", "telefono"],
                "description": (
                    "Con que camara. 'lentes' (por defecto) es lo que el usuario tiene delante. "
                    "'telefono' solo si pide expresamente la camara del telefono o del celular."
                ),
            },
        },
        "required": [],
    },
}

INSTRUCCIONES_LENTES = (
    "Contexto de este dispositivo: el usuario te habla desde unos lentes "
    "inteligentes con camara. Cuando se refiera a algo que tiene delante "
    "('esto', 'eso', 'aqui', 'lo que tengo al frente') o pregunte algo que solo "
    "se responde viendo, llama a tomar_foto sin pedir permiso ni aclaraciones, "
    "y responde a partir de la foto. Nunca digas que no puedes ver: puedes, con "
    "tomar_foto."
)

INSTRUCCIONES_TELEFONO = (
    "Contexto de este dispositivo: el usuario te habla desde el telefono, sin "
    "lentes. tomar_foto usa la camara trasera del telefono: cuando se refiera a "
    "algo que tiene delante o pida que mires, llamala sin pedir permiso; si la "
    "foto no muestra lo que pregunta, pidele que apunte el telefono hacia eso. "
    "Nunca digas que no puedes ver: puedes, con tomar_foto."
)


# --- Piezas puras: se prueban sin red ---

def remuestrear_16_a_24(pcm16k: bytes) -> bytes:
    """PCM 16-bit little-endian de 16 kHz a 24 kHz, por interpolacion lineal.

    La relacion es 2:3 y el material es voz de banda estrecha: no hay nada
    arriba de 8 kHz que un filtro mejor pudiera conservar. Lo unico que importa
    es no meter saltos. La ultima muestra se repite en vez de interpolar contra
    el lote siguiente, igual que hacia el puente.
    """
    entrada = array("h")
    entrada.frombytes(pcm16k[: len(pcm16k) // 2 * 2])
    n = len(entrada)
    if n == 0:
        return b""
    salida = array("h", bytes(2 * (n * 3 // 2)))
    for i in range(len(salida)):
        izq, resto = divmod(i * 2, 3)
        a = entrada[izq]
        b = entrada[izq + 1] if izq + 1 < n else a
        salida[i] = round(a + (b - a) * resto / 3)
    return salida.tobytes()


def con_instrucciones_de_lentes(instrucciones: str, telefono: bool = False) -> str:
    base = (instrucciones or "").strip()
    contexto = INSTRUCCIONES_TELEFONO if telefono else INSTRUCCIONES_LENTES
    return f"{base}\n\n{contexto}" if base else contexto


def construir_sesion(cfg: dict, telefono: bool = False) -> dict:
    """La sesion de Jarvis, con lo que cambia por ir por WebSocket desde unos lentes.

    Formatos de audio explicitos (por WebRTC los negocia el transporte), el
    detector de turno mas agil, el filtro de ruido de microfono cercano, el
    contexto de los lentes y la herramienta tomar_foto.
    """
    audio = dict(cfg.get("audio") or {})
    entrada = dict(audio.get("input") or {})
    salida = dict(audio.get("output") or {})
    formato = {"type": "audio/pcm", "rate": TASA_OPENAI}

    deteccion = dict(entrada.get("turn_detection") or {"type": "server_vad"})
    if deteccion.get("type") == "server_vad":
        deteccion.update(silence_duration_ms=SILENCIO_MS, prefix_padding_ms=PREFIJO_MS, threshold=UMBRAL)

    entrada.update(format=formato, turn_detection=deteccion, noise_reduction={"type": MICROFONO})
    salida["format"] = formato

    tools = list(cfg.get("tools") or [])
    if not any(isinstance(h, dict) and h.get("name") == NOMBRE_HERRAMIENTA_FOTO for h in tools):
        tools.append(HERRAMIENTA_FOTO)

    return {
        **cfg,
        "type": "realtime",
        "instructions": con_instrucciones_de_lentes(cfg.get("instructions", ""), telefono),
        "tools": tools,
        "audio": {**audio, "input": entrada, "output": salida},
    }


def eventos_tras_herramienta(call_id: str, resultado, imagen: str | None = None,
                             id_imagen: str | None = None, borrar_id: str | None = None) -> list[dict]:
    """Lo que se le manda a Realtime cuando termina una herramienta.

    El resultado de una funcion solo admite texto; la foto entra justo despues
    como mensaje del usuario, y la anterior sale antes: con varias dentro el
    modelo contestaba sobre una vieja. La respuesta la pide quien llama, una
    sola vez cuando ya no quedan herramientas en curso.
    """
    eventos = [{
        "type": "conversation.item.create",
        "item": {
            "type": "function_call_output",
            "call_id": call_id,
            "output": resultado if isinstance(resultado, str) else json.dumps(resultado, ensure_ascii=False),
        },
    }]
    if imagen:
        if borrar_id:
            eventos.append({"type": "conversation.item.delete", "item_id": borrar_id})
        item = {"type": "message", "role": "user",
                "content": [{"type": "input_image", "image_url": imagen}]}
        if id_imagen:
            item["id"] = id_imagen
        eventos.append({"type": "conversation.item.create", "item": item})
    return eventos


class FotoMala(ValueError):
    """Una foto que la app mando y no sirve. El texto se le puede decir al modelo."""


_FIRMAS = {
    "image/jpeg": lambda b: len(b) > 3 and b[:3] == b"\xff\xd8\xff",
    "image/png": lambda b: len(b) > 8 and b[:4] == b"\x89PNG",
    "image/webp": lambda b: len(b) > 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP",
}


def leer_imagen(ctrl: dict, max_bytes: int = FOTO_MAX_BYTES) -> dict:
    """Valida la foto que llega de la app: formato, tamano y que el contenido sea lo que dice."""
    mime = str((ctrl or {}).get("mime") or "")
    firma = _FIRMAS.get(mime)
    if not firma:
        raise FotoMala(f"formato no admitido ({mime or 'sin mime'})")
    dato = ctrl.get("dato")
    if not isinstance(dato, str) or not dato:
        raise FotoMala("la foto llego vacia")
    if len(dato) * 3 / 4 > max_bytes + 3:
        raise FotoMala(f"la foto pesa mas de {max_bytes // 1024} KB")
    try:
        datos = base64.b64decode(dato, validate=False)
    except (ValueError, TypeError) as error:
        raise FotoMala("la foto no se pudo leer") from error
    if not datos:
        raise FotoMala("la foto llego vacia")
    if len(datos) > max_bytes:
        raise FotoMala(f"la foto pesa mas de {max_bytes // 1024} KB")
    if not firma(datos):
        raise FotoMala(f"el contenido no es {mime}")

    def entero(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None

    return {"bytes": datos, "mime": mime, "ancho": entero(ctrl.get("ancho")), "alto": entero(ctrl.get("alto"))}


def texto_con_imagen(foto: dict, numero: int) -> str:
    medidas = f" ({foto['ancho']}x{foto['alto']})" if foto.get("ancho") and foto.get("alto") else ""
    return (
        f"Foto #{numero} tomada ahora{medidas}. La imagen va en el siguiente mensaje y "
        "es lo que el usuario tiene delante en este momento: responde solo con lo "
        "que se ve en ella, no con fotos anteriores. Si algo no se distingue, "
        "dilo; no inventes."
    )


CAMPOS_DE_ADJUNTO = ("tipo", "titulo", "url", "enlace", "archivo", "codigo", "total")


def adjuntos_para_el_chat(adjuntos) -> list[dict]:
    """Los archivos de una herramienta tal como los pinta el chat de la web.

    Para la app de Jarvis (los lentes dentro de la APK) y para el historial: los
    mismos campos que la voz en vivo del navegador, con URLs https o /api/.
    """
    if not isinstance(adjuntos, list):
        return []
    limpios = []
    for adjunto in adjuntos[:MAX_ADJUNTOS]:
        if not isinstance(adjunto, dict):
            continue
        destino = str(adjunto.get("enlace") or adjunto.get("url") or "")
        if not (destino.startswith("https://") or destino.startswith("/api/")):
            continue
        limpios.append({k: adjunto[k] for k in CAMPOS_DE_ADJUNTO if adjunto.get(k) not in (None, "")})
    return limpios


def resumen_de_adjuntos(adjuntos: list[dict]) -> str:
    """Lo que queda como texto en el historial (igual que resumenDeAdjuntos de app.js)."""
    nombres = {"imagen": "imagen", "ficha": "ficha técnica", "cotizacion": "cotización"}
    partes = [f"{nombres.get(a.get('tipo'), a.get('tipo') or 'archivo')} de {a.get('titulo', '')}" for a in adjuntos]
    return f"[Enviado al chat: {', '.join(partes)}]"


def mensajes_de_adjuntos(adjuntos) -> list[dict]:
    """Los archivos que devuelve una herramienta, como mensajes para el chat de la app.

    Solo URLs https: la app las descarga por su cuenta. Lo demas se descarta.
    """
    if not isinstance(adjuntos, list):
        return []
    mensajes = []
    for adjunto in adjuntos[:MAX_ADJUNTOS]:
        if not isinstance(adjunto, dict):
            continue
        url = str(adjunto.get("url") or "").strip()
        if not url.lower().startswith("https://") or len(url) > 2000:
            continue
        titulo = str(adjunto.get("titulo") or "").strip()[:120]
        codigo = str(adjunto.get("codigo") or "").strip()[:60]
        tipo = str(adjunto.get("tipo") or "").lower()
        total = adjunto.get("total")
        if tipo == "cotizacion" and isinstance(total, (int, float)):
            detalle = f"Total RD$ {total:,.2f}"
        elif codigo and codigo != titulo:
            detalle = f"Codigo {codigo}"
        else:
            detalle = ""
        es_pdf = tipo in ("ficha", "cotizacion") or url.lower().split("?")[0].endswith(".pdf")
        if es_pdf:
            mensajes.append({
                "tipo": "documento_jarvis", "url": url, "titulo": titulo, "detalle": detalle,
                "tipo_documento": {"cotizacion": "cotizacion", "ficha": "ficha_tecnica"}.get(tipo, "otro"),
            })
        else:
            mensajes.append({"tipo": "imagen_jarvis", "url": url, "titulo": titulo, "detalle": detalle})
    return mensajes


# --- Quien entra ---

def mismo_origen(ws: WebSocket) -> bool:
    """Con la cookie, solo desde Jarvis mismo.

    Un navegador manda la cookie aunque el WebSocket lo abra otra pagina (de otro
    subdominio, por ejemplo), y la cabecera Origin dice quien fue. La app nativa no
    manda Origin: sin cabecera se acepta, porque ningun navegador la omite.
    """
    origen = ws.headers.get("origin")
    if not origen:
        return True
    return (urlsplit(origen).netloc or "").lower() == (ws.headers.get("host") or "").lower()


def quien_entra(ws: WebSocket):
    """(usuario, dispositivo) de quien abre el WebSocket, o None si no puede.

    El middleware de main.py no corre para WebSockets, asi que se repite aqui lo
    que importa: la llave de un aparato vinculado, o la sesion de la app (la
    misma cookie de siempre, para cuando los lentes vivan dentro de la APK).
    """
    if acceso.obligatorio():
        return None
    autorizacion = ws.headers.get("authorization", "")
    if autorizacion.lower().startswith("bearer "):
        hallado = dispositivos.aparato_de_token(autorizacion[7:].strip())
        if not hallado:
            return None
        usuario, aparato = hallado
        if claves_propias.bloqueo(usuario, "aparato"):
            return None   # cuenta desactivada en la pestana Cuentas
        return usuario, aparato["tipo"]
    if not mismo_origen(ws):
        return None
    if acceso.protegido():
        usuario = acceso.usuario_de_token(ws.cookies.get(acceso.COOKIE))
    else:
        usuario = acceso.por_defecto()
    if usuario is None:
        return None
    usuario = supabase_sesion.revalidar(usuario)
    if usuario is None or claves_propias.bloqueo(usuario, "navegador"):
        return None
    return usuario, "lentes"


# --- La sesion ---

def _modelo_por_defecto() -> str:
    return os.getenv("OPENAI_MODELO_VOZ", "gpt-realtime-2.1")


async def _abrir_openai(modelo: str):
    """La conexion con OpenAI Realtime. Aparte para que las pruebas la cambien."""
    from websockets.asyncio.client import connect

    return await connect(
        f"{URL_REALTIME}?model={modelo}",
        additional_headers={"Authorization": f"Bearer {cerebro.clave_openai()}"},
        max_size=16 * 1024 * 1024,
    )


_candado_historial = threading.Lock()


def al_historial(id_usuario: str, lote: list[dict]) -> None:
    """Lo hablado por los lentes queda en el chat de la persona, como la voz de la web.

    Asi lo ve despues en Jarvis y el texto sigue la conversacion donde quedo.
    """
    turnos = []
    for evento in lote:
        if evento["tipo"] == "dicho":
            turnos.append({"role": "user" if evento["quien"] == "tu" else "assistant", "content": evento["texto"]})
        elif evento["tipo"] == "adjuntos":
            turnos.append({"role": "assistant", "content": resumen_de_adjuntos(evento["lista"]),
                           "adjuntos": evento["lista"]})
    if not turnos or not id_usuario:
        return
    with _candado_historial:
        mensajes = memoria.cargar_conversacion(id_usuario)
        mensajes.extend(turnos)
        memoria.guardar_conversacion(id_usuario, mensajes)


class _Registro:
    """Lo que se dijo y lo que devolvio cada herramienta, por lotes a voz_registro.

    Lo mismo que el puente mandaba a /api/voz/registro, sin pasar por HTTP.
    Nunca frena el audio: se guarda en un hilo y un fallo solo va al log.
    """

    def __init__(self, usuario, dispositivo: str):
        self.usuario = usuario
        self.dispositivo = dispositivo
        self.sesion = f"{dispositivo}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
        self.eventos: list[dict] = []

    def _ahora(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

    def dicho(self, quien: str, texto: str) -> None:
        if texto and texto.strip():
            self.eventos.append({"ts": self._ahora(), "tipo": "dicho", "quien": quien, "texto": texto.strip()})

    def adjuntos(self, lista: list[dict]) -> None:
        if lista:
            self.eventos.append({"ts": self._ahora(), "tipo": "adjuntos", "lista": lista})

    def herramienta(self, nombre: str, argumentos: str, resultado, ms: int) -> None:
        self.eventos.append({"ts": self._ahora(), "tipo": "herramienta", "nombre": nombre,
                             "argumentos": argumentos, "resultado": resultado, "ms": ms})

    def _guardar(self, lote: list[dict]) -> None:
        try:
            voz_registro.guardar(self.sesion, self.dispositivo, [e for e in lote if e["tipo"] != "adjuntos"])
            for evento in lote:
                if evento["tipo"] == "dicho":
                    continuidad.anotar_turno(self.usuario.id, evento["quien"], evento["texto"], self.dispositivo)
        except Exception as error:  # noqa: BLE001 - perder el registro no corta la voz
            print(f"  Voz de lentes: no se guardo el registro ({type(error).__name__}: {error}).")
        try:
            al_historial(self.usuario.id, lote)
        except Exception as error:  # noqa: BLE001
            print(f"  Voz de lentes: no se guardo en el historial ({type(error).__name__}: {error}).")

    async def vaciar(self, minimo: int = 6) -> None:
        if len(self.eventos) < max(1, minimo):
            return
        lote, self.eventos = self.eventos, []
        await run_in_threadpool(self._guardar, lote)


async def atender(ws: WebSocket) -> None:
    """Una sesion de voz en vivo de unos lentes, de punta a punta."""
    entrada = quien_entra(ws)
    if entrada is None:
        # 4401 = como un 401, pero dentro del WebSocket: la app lo distingue
        # de una caida y vuelve a pedir el codigo.
        await ws.close(code=4401)
        return
    usuario, dispositivo = entrada
    telefono = ws.query_params.get("dispositivo") == "telefono"
    # Lo que dice el ticket de soporte sobre desde donde se reporto.
    canal = "voz en vivo (telefono)" if telefono else f"voz en vivo ({dispositivo})"
    await ws.accept()

    async def a_la_app(obj: dict) -> None:
        try:
            await ws.send_text(json.dumps(obj, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - la app ya se fue
            pass

    try:
        cfg = await run_in_threadpool(cerebro.configuracion_de_sesion, usuario)
        sesion = construir_sesion(cfg, telefono)
        modelo = sesion.get("model") or _modelo_por_defecto()
        modelo_transcripcion = ((sesion["audio"]["input"].get("transcription") or {}).get("model")
                                or consumo.MODELO_TRANSCRIPCION)
        openai = await _abrir_openai(modelo)
        await openai.send(json.dumps({"type": "session.update", "session": sesion}))
    except Exception as error:  # noqa: BLE001
        print(f"  Voz de lentes: no pude abrir la sesion ({type(error).__name__}: {error}).")
        await a_la_app({"tipo": "error", "dato": "No pude abrir la voz."})
        await ws.close()
        return

    def anotar(funcion, *args, **kwargs) -> None:
        try:
            funcion(*args, usuario=usuario, dispositivo=dispositivo, **kwargs)
        except Exception as error:  # noqa: BLE001 - contabilizar no corta la voz
            print(f"  Voz de lentes: no se anoto el consumo ({type(error).__name__}: {error}).")

    anotar(consumo.registrar_apertura, modelo)
    voz_registro.al_log(dispositivo, "sesion de voz en vivo", "abierta" + (" (telefono)" if telefono else ""))
    registro = _Registro(usuario, dispositivo)
    t_listo = time.monotonic()
    await a_la_app({"tipo": "listo"})

    # Herramientas en paralelo: el modelo puede pedir varias en una respuesta, y
    # Realtime rechaza un response.create mientras otra respuesta sigue en curso.
    # Los resultados se mandan segun llegan y la respuesta se pide una sola vez.
    estado = {"en_curso": 0, "respondiendo": False, "pendiente": False, "imagen_id": None, "fotos": 0}
    fotos_pedidas: dict[str, asyncio.Future] = {}
    marcas_de_fotos: list[float] = []
    tareas: set[asyncio.Task] = set()

    async def a_openai(evento: dict) -> None:
        try:
            await openai.send(json.dumps(evento))
        except Exception:  # noqa: BLE001 - si se cayo, lo dice el lector
            pass

    async def pedir_respuesta_si_toca() -> None:
        if estado["pendiente"] and estado["en_curso"] == 0 and not estado["respondiendo"]:
            estado["pendiente"] = False
            estado["respondiendo"] = True
            await a_openai({"type": "response.create"})

    async def tomar_foto(argumentos: str) -> tuple[str, str | None]:
        try:
            args = json.loads(argumentos or "{}")
        except ValueError:
            args = {}
        motivo = str(args.get("motivo") or "")[:200]
        origen = "telefono" if telefono or args.get("camara") == "telefono" else "lentes"

        ahora = time.monotonic()
        marcas_de_fotos[:] = [t for t in marcas_de_fotos if ahora - t < 60]
        if len(marcas_de_fotos) >= FOTOS_POR_MINUTO:
            return "Se tomaron demasiadas fotos seguidas. Se puede volver a intentar en un minuto.", None
        marcas_de_fotos.append(ahora)

        id_foto = f"f{len(marcas_de_fotos)}-{uuid.uuid4().hex[:6]}"
        espera = asyncio.get_running_loop().create_future()
        fotos_pedidas[id_foto] = espera
        await a_la_app({"tipo": "captura", "id": id_foto, "motivo": motivo, "origen": origen})
        try:
            ctrl = await asyncio.wait_for(espera, FOTO_ESPERA_S)
            if ctrl.get("error"):
                raise FotoMala(str(ctrl["error"])[:200])
            foto = leer_imagen(ctrl)
        except asyncio.TimeoutError:
            return f"No pude tomar la foto: la app no la mando en {int(FOTO_ESPERA_S)} s.", None
        except FotoMala as error:
            return f"No pude tomar la foto: {error}", None
        finally:
            fotos_pedidas.pop(id_foto, None)
        estado["fotos"] += 1
        voz_registro.al_log(dispositivo, "foto", f"#{estado['fotos']} {origen} {len(foto['bytes']) // 1024}KB {motivo}")
        url = f"data:{foto['mime']};base64,{base64.b64encode(foto['bytes']).decode()}"
        return texto_con_imagen(foto, estado["fotos"]), url

    async def herramienta(evento: dict) -> None:
        nombre = evento.get("name") or ""
        argumentos = evento.get("arguments") or "{}"
        inicio = time.perf_counter()
        imagen = None
        try:
            if nombre == NOMBRE_HERRAMIENTA_FOTO:
                resultado, imagen = await tomar_foto(argumentos)
            else:
                resultado, adjuntos = await run_in_threadpool(
                    herramientas.ejecutar_en_canal, canal, nombre, argumentos, usuario.id, usuario, dispositivo)
                for mensaje in mensajes_de_adjuntos(adjuntos):
                    await a_la_app(mensaje)
                # La app de Jarvis los pinta como la voz del navegador (las otras apps lo ignoran).
                para_el_chat = adjuntos_para_el_chat(adjuntos)
                if para_el_chat:
                    registro.adjuntos(para_el_chat)
                    await a_la_app({"tipo": "adjuntos", "lista": para_el_chat})
        except Exception as error:  # noqa: BLE001 - el modelo recibe el error y lo explica
            resultado = f"La herramienta fallo: {error}"
        ms = round((time.perf_counter() - inicio) * 1000)
        voz_registro.al_log(dispositivo, f"herramienta {nombre} {ms}ms", f"{argumentos} -> {resultado}")
        registro.herramienta(nombre, argumentos, resultado, ms)

        ids = {}
        if imagen:
            ids = {"id_imagen": f"foto_{uuid.uuid4().hex[:10]}", "borrar_id": estado["imagen_id"]}
            estado["imagen_id"] = ids["id_imagen"]
        for ev in eventos_tras_herramienta(evento.get("call_id", ""), resultado, imagen, **ids):
            await a_openai(ev)
        estado["pendiente"] = True

    async def correr_herramienta(evento: dict) -> None:
        try:
            await herramienta(evento)
        finally:
            estado["en_curso"] -= 1
            await pedir_respuesta_si_toca()

    def lanzar_herramienta(evento: dict) -> None:
        estado["en_curso"] += 1
        tarea = asyncio.create_task(correr_herramienta(evento))
        tareas.add(tarea)
        tarea.add_done_callback(tareas.discard)

    async def de_openai() -> str:
        """Lee a OpenAI hasta que se cierre. Devuelve el motivo."""
        async for crudo in openai:
            try:
                ev = json.loads(crudo)
            except (ValueError, TypeError):
                continue
            t = ev.get("type", "")
            if t in ("response.output_audio.delta", "response.audio.delta"):
                if ev.get("delta"):
                    try:
                        await ws.send_bytes(base64.b64decode(ev["delta"]))
                    except Exception:  # noqa: BLE001
                        return "la app se desconecto"
            elif t == "input_audio_buffer.speech_started":
                # Que la app tire el audio que tiene en vuelo, o se sigue oyendo.
                await a_la_app({"tipo": "interrumpir"})
            elif t == "conversation.item.input_audio_transcription.delta":
                if ev.get("delta"):
                    await a_la_app({"tipo": "transcripcion", "quien": "tu", "dato": ev["delta"], "final": False})
            elif t == "conversation.item.input_audio_transcription.completed":
                if ev.get("transcript"):
                    registro.dicho("tu", ev["transcript"])
                    voz_registro.al_log(dispositivo, "tu", ev["transcript"])
                    await a_la_app({"tipo": "transcripcion", "quien": "tu", "dato": ev["transcript"], "final": True})
                if ev.get("usage"):
                    anotar(consumo.registrar, "transcripcion", modelo_transcripcion, ev["usage"])
            elif t in ("response.output_audio_transcript.delta", "response.audio_transcript.delta"):
                if ev.get("delta"):
                    await a_la_app({"tipo": "transcripcion", "quien": "jarvis", "dato": ev["delta"], "final": False})
            elif t in ("response.output_audio_transcript.done", "response.audio_transcript.done"):
                if ev.get("transcript"):
                    registro.dicho("jarvis", ev["transcript"])
                    voz_registro.al_log(dispositivo, "jarvis", ev["transcript"])
                    await a_la_app({"tipo": "transcripcion", "quien": "jarvis", "dato": ev["transcript"], "final": True})
            elif t == "response.created":
                estado["respondiendo"] = True
            elif t == "response.function_call_arguments.done":
                lanzar_herramienta(ev)
            elif t == "response.done":
                uso = (ev.get("response") or {}).get("usage")
                if uso:
                    anotar(consumo.registrar, "voz", modelo, uso)
                estado["respondiendo"] = False
                await pedir_respuesta_si_toca()
                # Cada turno al historial en cuanto termina: el chat lo muestra al abrirse
                # y no se pierde si la conexion se corta antes del cierre ordenado.
                await registro.vaciar(minimo=1)
                await a_la_app({"tipo": "finTurno"})
            elif t == "error":
                error = ev.get("error") or {}
                mensaje = error.get("message") or "Realtime devolvio un error."
                print(f"  Voz de lentes: OpenAI dijo: {mensaje}")
                # Si lo rechazado no fue un response.create de mas, su
                # response.done no va a llegar: sin esto se queda esperando.
                if error.get("code") != "conversation_already_has_active_response":
                    estado["respondiendo"] = False
                # Como aviso y no como error: la app colgaba la voz con un error.
                await a_la_app({"tipo": "aviso", "dato": mensaje})
        return "OpenAI cerro la sesion"

    async def de_la_app() -> str:
        """Lee a la app hasta que se vaya. Devuelve el motivo."""
        while True:
            try:
                mensaje = await ws.receive()
            except (WebSocketDisconnect, RuntimeError):
                return "la app se desconecto"
            if mensaje.get("type") == "websocket.disconnect":
                return "la app se desconecto"
            if mensaje.get("bytes"):
                pcm = remuestrear_16_a_24(mensaje["bytes"])
                await a_openai({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()})
            elif mensaje.get("text"):
                try:
                    ctrl = json.loads(mensaje["text"])
                except ValueError:
                    continue
                if not isinstance(ctrl, dict):
                    continue
                if ctrl.get("tipo") == "fin":
                    await a_openai({"type": "input_audio_buffer.commit"})
                elif ctrl.get("tipo") == "imagen":
                    espera = fotos_pedidas.get(ctrl.get("id"))
                    if espera and not espera.done():
                        espera.set_result(ctrl)

    lectores = [asyncio.create_task(de_openai()), asyncio.create_task(de_la_app())]
    motivo = "se cerro"
    try:
        hecho, _ = await asyncio.wait(lectores, return_when=asyncio.FIRST_COMPLETED)
        tarea = next(iter(hecho))
        motivo = tarea.result() if not tarea.exception() else f"fallo: {tarea.exception()}"
    finally:
        for tarea in [*lectores, *tareas]:
            tarea.cancel()
        for espera in fotos_pedidas.values():
            if not espera.done():
                espera.cancel()
        try:
            await openai.close()
        except Exception:  # noqa: BLE001
            pass
        await a_la_app({"tipo": "fin", "dato": motivo})
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
        # La duracion es lo que da el costo por minuto en el tablero.
        anotar(consumo.registrar_sesion, modelo, time.monotonic() - t_listo)
        await registro.vaciar(minimo=1)
        voz_registro.al_log(dispositivo, "sesion de voz en vivo", f"cerrada: {motivo}")
