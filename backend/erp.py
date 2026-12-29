"""Jarvis y el ERP de Nebo (la pestana «ERP» del portal de JH).

El ERP ya publica para agentes externos las mismas herramientas que usa su copiloto
(`/api/agentes/v1/herramientas`), con un token por empresa que fija el rol y queda en
la auditoria del ERP. Aqui no se copia ninguna regla del ERP: Jarvis pide el catalogo,
se lo pasa al modelo y le manda cada llamada tal cual. Si el ERP agrega una herramienta,
Jarvis la ve sola.

Lo unico que Jarvis decide por su cuenta (Ed, 2026-12-21):
- Consultar y armar BORRADORES de cotizacion, libre.
- Lo definitivo (emitir una cotizacion, facturar, cobrar un abono) siempre pasa por la
  confirmacion de la persona (`preparar` -> `confirmar`): nunca va directo. Que pueda
  facturar o cobrar lo decide el rol del token (cajero), no Jarvis.
- Lo que solo sirve dentro de la pantalla del ERP (`navegar_a`) no se ofrece.
- Solo para las personas de JARVIS_ERP_USUARIOS (Lucas, Jorge y Ed): a los demas ni se les
  ofrecen las herramientas ni se les explica el ERP, y si igual las llaman, no pasa nada.
"""

import json
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass

import httpx

from . import confirmacion, ventanas

URL_POR_DEFECTO = "https://erp.neboaiconsulting.com"
RUTA_API = "/api/agentes/v1"
VIGENCIA_CATALOGO = 600        # segundos: el catalogo casi no cambia
VIGENCIA_PENDIENTE = 600       # lo preparado para emitir vale 10 minutos
MAX_RESULTADO = 12000          # caracteres que vuelven al modelo

# Las que Jarvis no deja usar directo, con lo que debe hacer en su lugar.
CON_CONFIRMACION = {"emitir_cotizacion": "preparar_en_erp", "facturar_cotizacion": "preparar_en_erp",
                    "registrar_abono": "preparar_en_erp"}
NO_SE_OFRECEN = {"navegar_a"}


def _env(nombre: str, por_defecto: str = "") -> str:
    return os.getenv(nombre, "").strip() or por_defecto


def url_base() -> str:
    return _env("JARVIS_ERP_URL", URL_POR_DEFECTO).rstrip("/")


def configurado() -> bool:
    return bool(_env("JARVIS_ERP_TOKEN"))


def usuarios() -> set[str]:
    """Los ids de Jarvis que pueden pedirle cosas del ERP (JARVIS_ERP_USUARIOS, separados por coma).

    Ed, 2026-12-21: solo Lucas, Jorge y Ed. Sin lista no entra nadie: el ERP tiene datos
    de la empresa y crea documentos, asi que por defecto queda cerrado.
    """
    return {u.strip().lower() for u in _env("JARVIS_ERP_USUARIOS").split(",") if u.strip()}


def en_la_lista(usuario_id: str) -> bool:
    """Si esa persona puede pedirle cosas del ERP a Jarvis (con o sin token)."""
    return (usuario_id or "").strip().lower() in usuarios()


def permitido(usuario_id: str) -> bool:
    """La API de agentes (consultar_erp, preparar_en_erp): la lista Y el token."""
    return configurado() and en_la_lista(usuario_id)


def puede_usar(usuario_id: str, herramienta: str) -> bool:
    """manejar_erp solo necesita la lista y estar en el ERP: corre con la sesion del ERP de quien mira, no con el
    token. Fuera del Copiloto del ERP no se ofrece: alli una cotizacion es la de siempre."""
    if herramienta == "manejar_erp":
        return en_la_lista(usuario_id) and en_la_pantalla(usuario_id)
    if herramienta == "confirmar_en_erp":   # pulsa los botones de la pantalla y confirma lo de la API
        return en_la_lista(usuario_id) and (en_la_pantalla(usuario_id) or permitido(usuario_id))
    return permitido(usuario_id)


SIN_ACCESO = ("No tienes acceso al ERP desde Jarvis. Si lo necesitas, pideselo a Nebo. "
              "No lo intentes por otro camino.")
HERRAMIENTAS = ("consultar_erp", "preparar_en_erp", "confirmar_en_erp", "manejar_erp")


def _http() -> httpx.Client:
    return httpx.Client(base_url=url_base() + RUTA_API, timeout=30,
                        headers={"Authorization": f"Bearer {_env('JARVIS_ERP_TOKEN')}"})


class ErrorErp(Exception):
    """Un error que se le puede explicar al modelo tal cual."""


def _pedir(metodo: str, ruta: str, cuerpo: dict | None = None):
    try:
        with _http() as cliente:
            r = cliente.request(metodo, ruta, json=cuerpo)
    except httpx.HTTPError as error:
        raise ErrorErp(f"No pude hablar con el ERP ({type(error).__name__}). Dilo y prueba otra vez en un rato.")
    if r.status_code == 401:
        raise ErrorErp("El ERP no acepto la clave de Jarvis (token vencido o revocado). Avisale a Nebo.")
    try:
        datos = r.json()
    except ValueError:
        datos = {}
    if r.status_code >= 400:
        error = (datos or {}).get("error") or {}
        mensaje = error.get("mensaje") or error.get("message") or f"error {r.status_code}"
        raise ErrorErp(f"El ERP respondio: {mensaje}" + (f" ({error['codigo']})" if error.get("codigo") else ""))
    return datos


# --------------------------------------------------------------------------
# Catalogo
# --------------------------------------------------------------------------

_catalogo: dict = {"cuando": 0.0, "lista": []}
_candado = threading.Lock()


def catalogo(ahora: float | None = None) -> list[dict]:
    """Las herramientas que el token de Jarvis puede usar, sin las que no se ofrecen."""
    ahora = time.time() if ahora is None else ahora
    with _candado:
        if _catalogo["lista"] and ahora - _catalogo["cuando"] < VIGENCIA_CATALOGO:
            return _catalogo["lista"]
    try:
        lista = [h for h in _pedir("GET", "/herramientas") if h.get("nombre") not in NO_SE_OFRECEN]
    except ErrorErp:
        return _catalogo["lista"]          # el ultimo bueno, o vacio
    with _candado:
        _catalogo.update(cuando=ahora, lista=lista)
    return lista


def olvidar_catalogo() -> None:
    with _candado:
        _catalogo.update(cuando=0.0, lista=[])


def _argumentos(parametros: dict) -> str:
    propiedades = (parametros or {}).get("properties") or {}
    requeridos = set((parametros or {}).get("required") or [])
    partes = []
    for nombre, p in propiedades.items():
        tipo = p.get("type", "")
        if tipo == "array":
            sub = ((p.get("items") or {}).get("properties") or {})
            tipo = "lista de {" + ", ".join(sub) + "}"
        elif p.get("enum"):
            tipo = "|".join(p["enum"])
        desc = p.get("description", "")
        partes.append(f"{nombre}{'*' if nombre in requeridos else ''} ({tipo}{': ' + desc if desc else ''})")
    return "; ".join(partes) or "ninguno"


def catalogo_para_prompt() -> str:
    lineas = []
    for h in catalogo():
        nombre = h["nombre"]
        if nombre in CON_CONFIRMACION:
            lineas.append(f"- {nombre}: NO la llames con consultar_erp; usa `{CON_CONFIRMACION[nombre]}`.")
            continue
        lineas.append(f"- {nombre}: {h.get('descripcion', '')} Argumentos: {_argumentos(h.get('parametros'))}")
    return "\n".join(lineas) or "- (el ERP no respondio: di que por ahora no puedes consultarlo)"


# --------------------------------------------------------------------------
# Llamadas
# --------------------------------------------------------------------------

def _llamar(nombre: str, argumentos: dict):
    return (_pedir("POST", f"/herramientas/{nombre}", argumentos) or {}).get("resultado")


def _texto(resultado) -> str:
    texto = json.dumps(resultado, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(texto) > MAX_RESULTADO:
        texto = texto[:MAX_RESULTADO] + "… (recortado: pide menos o filtra mas)"
    return texto


def enlace_pantalla(ruta: str) -> str:
    """La direccion para abrir algo en el ERP (p. ej. /ventas/<id>)."""
    return url_base() + ruta if ruta else ""


def consultar(accion: str, argumentos_json: str = "{}", usuario: str = "") -> str:
    if not permitido(usuario):
        return SIN_ACCESO
    accion = (accion or "").strip()
    if accion in CON_CONFIRMACION:
        return f"Eso no va por consultar_erp: usa {CON_CONFIRMACION[accion]} (la persona confirma antes)."
    nombres = [h["nombre"] for h in catalogo()]
    if accion not in nombres:
        return ("No existe esa accion en el ERP para Jarvis. Las que hay: " + ", ".join(nombres)
                if nombres else "No pude leer el catalogo del ERP. Dilo y prueba otra vez en un rato.")
    try:
        argumentos = json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        return 'Los argumentos deben ser JSON, ej. {"texto": "cable 6"}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    try:
        resultado = _llamar(accion, argumentos)
    except ErrorErp as error:
        return str(error)
    texto = _texto(resultado)
    if isinstance(resultado, dict) and resultado.get("ruta"):
        texto += f"\nPara abrirlo en el ERP: {enlace_pantalla(resultado['ruta'])}"
    if accion in ("crear_cotizacion", "editar_borrador"):
        texto += ("\nQuedo en BORRADOR: no tiene numero ni se le puede mandar al cliente todavia. "
                  "Para emitirla usa preparar_en_erp con emitir_cotizacion.")
    return texto


def cotizacion_para_envio(usuario: str, numero: str) -> dict | None:
    """La cotizacion del ERP que se pide mandar, con su PDF; None si es de JH o de Jarvis (no del ERP).

    El ERP y JH usan los mismos numeros para cotizaciones distintas: la COT-000123 y la 123 de JH son de
    clientes distintos, y una salio por la otra (2026-12-23). «COT-» es siempre del ERP, y un numero pelado
    dicho dentro del ERP tambien, si el ERP lo tiene. Si no se puede saber, ErrorErp: nunca se adivina."""
    texto = re.sub(r"\s+", "", str(numero or "")).upper()
    con_cot = re.fullmatch(r"COT[-.#]?(\d{1,9})", texto)
    pelado = re.fullmatch(r"\d{1,6}", texto) if en_modo_pantalla(usuario) else None    # 1000001+ es de Jarvis
    if not con_cot and not pelado:
        return None
    if not permitido(usuario):
        if pelado:
            raise ErrorErp("No se pudo comprobar esa cotizacion en el ERP y en JH ese numero puede ser de otro "
                           "cliente: no la mandes; dilo en una frase.")
        raise ErrorErp("Esa cotizacion es del ERP y no tienes acceso al ERP desde Jarvis. No mandes la de JH con "
                       "ese numero: es otra.")
    n = int(con_cot.group(1) if con_cot else texto)
    r = _llamar("buscar_documentos", {"tipo": "cotizacion", "consulta": f"COT-{n:06d}"}) or {}
    doc = next((d for d in r.get("documentos") or []
                if re.sub(r"\D", "", str(d.get("numero") or "")).lstrip("0") == str(n)), None)
    if doc is None:
        if pelado:
            return None
        raise ErrorErp(f"No existe la cotizacion COT-{n:06d} en el ERP.")
    if doc.get("estado") != "emitido":
        raise ErrorErp(f"La {doc['numero']} esta en estado «{doc.get('estado')}»: solo se manda una emitida.")
    enlace = _llamar("enlace_documento", {"tipo": "documento", "id": doc["documentoId"]}) or {}
    token = re.search(r"/d/([\w-]+)", str(enlace.get("url") or ""))
    if not token:
        raise ErrorErp("El ERP no dio el PDF de esa cotizacion. Dilo; no mandes otra en su lugar.")
    return {"referencia": doc["numero"], "titulo": doc.get("cliente") or "cliente", "total": doc.get("total"),
            "url": f"{url_base()}/api/publico/enlaces/{token.group(1)}/pdf"}


# --------------------------------------------------------------------------
# Lo que es definitivo (emitir, facturar, cobrar): siempre con el si de la persona
# --------------------------------------------------------------------------

@dataclass
class Pendiente:
    accion: str
    argumentos: dict
    resumen: str
    documento_id: str
    creado: float


_pendientes: dict[str, Pendiente] = {}

CONDICION = {"contado": "al contado", "credito": "a credito"}


def _plata(valor) -> str:
    try:
        return f"RD${float(valor):,.2f}"
    except (TypeError, ValueError):
        return f"RD${valor}"


def _quien(d: dict) -> str:
    return d.get("cliente") or "consumidor final"


def _pagos(pagos: list) -> str:
    if not pagos:
        return ""
    return ", pagando " + " y ".join(f"{_plata(p.get('monto'))} en {p.get('forma')}" for p in pagos)


def _emitir(d: dict, a: dict) -> str:
    if d.get("tipo") != "cotizacion":
        raise ErrorErp("Ese documento no es una cotizacion: solo se emiten cotizaciones.")
    if d.get("estado") != "borrador":
        raise ErrorErp(f"Esa cotizacion ya esta emitida (numero {d.get('numero')}): no hace falta emitirla.")
    return f"emitir la cotizacion para {_quien(d)}, {len(d.get('lineas') or [])} producto(s), total {_plata(d.get('total'))}"


def _facturar(d: dict, a: dict) -> str:
    condicion = a.get("condicion")
    if condicion not in CONDICION:
        raise ErrorErp("Falta la condicion: contado o credito.")
    es_cotizacion = d.get("tipo") == "cotizacion" and d.get("estado") == "emitido"
    es_borrador = d.get("tipo") == "factura" and d.get("estado") == "borrador"
    if not (es_cotizacion or es_borrador):
        raise ErrorErp("Solo se factura una cotizacion emitida o una factura en borrador. "
                       "Si es un borrador de cotizacion, emitelo primero.")
    que = f"la cotizacion {d.get('numero')}" if es_cotizacion else "la factura en borrador"
    return (f"facturar {CONDICION[condicion]} {que} de {_quien(d)} por {_plata(d.get('total'))}"
            f"{_pagos(a.get('pagos') or [])}. Saca el comprobante fiscal y descuenta el inventario")


def _abono(d: dict, a: dict) -> str:
    if d.get("tipo") != "factura" or d.get("condicion") != "credito" or d.get("estado") != "emitido":
        raise ErrorErp("Solo se cobra un abono a una factura a credito emitida.")
    referencia = f" (ref. {a['referencia']})" if a.get("referencia") else ""
    return (f"cobrar {_plata(a.get('monto'))} en {a.get('forma')}{referencia} a la factura {d.get('ncf') or d.get('numero')} "
            f"de {_quien(d)}, que debe {_plata(d.get('pendiente'))}")


# accion del ERP -> (argumento con el id del documento, como se resume)
DEFINITIVAS = {
    "emitir_cotizacion": ("documentoId", _emitir),
    "facturar_cotizacion": ("documentoId", _facturar),
    "registrar_abono": ("facturaId", _abono),
}


def preparar(usuario: str, accion: str, argumentos_json: str = "{}") -> str:
    if not permitido(usuario):
        return SIN_ACCESO
    accion = (accion or "").strip()
    if accion not in DEFINITIVAS:
        return "Con esto solo se preparan: " + ", ".join(DEFINITIVAS) + ". Lo demas va por consultar_erp."
    if accion not in {h["nombre"] for h in catalogo()}:
        return "Jarvis no tiene permiso para eso en el ERP (el token no lo incluye). Dilo y que lo hagan en el ERP."
    try:
        argumentos = json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        return 'Los argumentos deben ser JSON, ej. {"documentoId": "..."}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    campo, resumir = DEFINITIVAS[accion]
    documento = str(argumentos.get(campo) or "").strip()
    if not documento:
        return f"Falta {campo}: sale de las busquedas del ERP."
    try:
        d = _llamar("ver_documento", {"documentoId": documento}) or {}
        resumen = resumir(d, argumentos)
    except ErrorErp as error:
        return str(error)
    _pendientes[usuario] = Pendiente(accion, argumentos, resumen, documento, time.time())
    return f"Listo para {resumen}." + confirmacion.al_preparar("confirmar_en_erp")


def pendiente_de(usuario: str, ahora: float | None = None) -> Pendiente | None:
    ahora = time.time() if ahora is None else ahora
    p = _pendientes.get(usuario)
    return p if p and ahora - p.creado <= VIGENCIA_PENDIENTE else None


def _enlace(documento_id: str) -> str:
    try:
        enlace = _llamar("enlace_documento", {"tipo": "documento", "id": documento_id}) or {}
    except ErrorErp:
        return ""
    url = enlace.get("url") if isinstance(enlace, dict) else None
    return f" Enlace para el cliente: {url}" if url else ""


def confirmar(usuario: str) -> str:
    if not en_la_lista(usuario):
        return SIN_ACCESO
    p = pendiente_de(usuario)
    _pendientes.pop(usuario, None)        # antes de hacerlo: un «si» repetido no lo hace dos veces
    if p is None:
        return "No hay nada del ERP preparado (o ya pasaron 10 minutos). Preparalo otra vez."
    if p.accion not in ("pulsar", "cambiar", "tocar") and not permitido(usuario):
        return SIN_ACCESO
    if p.accion in ("pulsar", "cambiar", "tocar"):
        if not en_la_pantalla(usuario):
            return "Ya no estas en la pestana ERP del portal: abrela y lo preparo otra vez."
        if p.accion != "pulsar":
            return _orden({**p.argumentos, "confirmado": True}, HECHO_EN_PANTALLA)
        return _orden({"accion": "pulsar", "boton": p.argumentos["boton"]},
                      f"Pulsado «{p.argumentos['boton']}» en el ERP, pero AUN no se sabe si quedo: mira la pantalla "
                      "nueva. Solo di que quedo si se ve hecho (el documento emitido, con su numero). Si hay un aviso, "
                      "falta un pago o no hay comprobantes, NO quedo: dilo y di que falta.")
    try:
        d = _llamar(p.accion, p.argumentos) or {}
    except ErrorErp as error:
        return str(error)
    if p.accion == "emitir_cotizacion":
        texto = f"Emitida la cotizacion {d.get('numero')} para {_quien(d)}, total {_plata(d.get('total'))}."
    elif p.accion == "facturar_cotizacion":
        texto = (f"Facturada {CONDICION.get(d.get('condicion'), '')}: {d.get('ncf') or d.get('numero')} para {_quien(d)}, "
                 f"total {_plata(d.get('total'))}" + (f", queda debiendo {_plata(d.get('pendiente'))}" if d.get("pendiente") not in (None, "0.00") else "") + ".")
    else:
        texto = f"Cobrado. La factura {d.get('ncf') or d.get('numero')} de {_quien(d)} queda debiendo {_plata(d.get('pendiente'))}."
    documento = d.get("documentoId") or p.documento_id
    if d.get("ruta"):
        texto += f" En el ERP: {enlace_pantalla(d['ruta'])}"
    return texto + _enlace(documento)


# --------------------------------------------------------------------------
# Manejar la pantalla (Jarvis como Copiloto del ERP, en la pestana ERP del portal de JH)
# --------------------------------------------------------------------------
# El Copiloto del ERP le cuenta a Jarvis lo que se ve (llega como «pantalla» en cada pregunta) y
# ejecuta las ordenes (adjunto {"tipo": "pantalla", "orden": ...}) en el mismo ERP.
# Todo corre con la sesion del ERP de quien esta mirando: el ERP sigue poniendo los permisos.
# El contrato esta en el ERP: docs/operacion/jarvis-en-pantalla.md.

ACCIONES_PANTALLA = {
    "abrir": ("ruta",),
    "buscar": ("texto",),
    "filtrar": ("campo", "valor"),
    "poner_cliente": ("texto",),
    "agregar": ("producto", "cantidad"),
    "cantidad": ("linea", "cantidad"),
    "descuento": ("linea", "descuento"),
    "precio": ("linea", "precio"),
    # No es una orden del ERP: Jarvis saca el precio del costo de JH y manda «precio» (_precio_al_costo).
    "al_costo": ("linea", "producto", "margen"),
    "quitar": ("linea",),
    "nota": ("texto",),
    "pulsar": ("boton",),
    # Cualquier otro campo o boton a la vista, por su nombre en la pantalla («Sucursal», «Vista», la fecha...).
    "cambiar": ("campo", "valor"),
    "tocar": ("boton",),
    # Un cuadro del «Ecosistema de Nebo» (KPIs, Marketing, Cobranzas...): solo abre una pantalla, no pide el si.
    "herramienta": ("nombre",),
    # El tema del ERP de quien mira: Claro, Azul u Oscuro.
    "tema": ("tema",),
    # La foto en grande: por «linea» de la venta abierta o por «producto»; basta uno (se ve en manejar).
    "ver_foto": (),
    "cerrar_foto": (),
}
# Botones que no se pulsan sin el si de la persona.
# «facturar» no va: en el documento solo abre el panel de cobro, y es «emitir» ahi dentro lo que
# factura. Pedir el si en los dos era confirmar dos veces (Ed, 2026-12-21).
BOTONES_DEFINITIVOS = {"guardar", "emitir", "cobrar", "anular", "enviar", "descartar", "retirar"}
# Los otros botones (tocar) van por lo que dicen. Los que guardan, mandan, borran o mueven dinero piden el si; la
# pantalla tambien los frena (DEFINITIVO, campos.ts del ERP) y avisa con «pedir_si» lo que esta lista no conoce.
_BOTON_DEFINITIVO = re.compile(
    r"\b(guard|emit|cobr|anul|envi|mand|descart|retir|elimin|borr|reinici|vaci|confirm|pag(ar|o)|aprob|autoriz|rechaz|public|"
    r"registr|crear|aplic|cerrar (caja|turno|periodo|sesion)|abrir caja|deposit|recib|import|sincroniz|activ|"
    r"desactiv|restablec|reenvi|convert|factur|conciliar|revert|devol|suspend|invit|procesa|genera|finaliz|"
    r"subir|si\b)")


def en_la_pantalla(usuario: str) -> bool:
    from . import paneles_jh

    actual = paneles_jh.activo(usuario)
    return bool(actual and actual.get("panel") == "erp")


# --------------------------------------------------------------------------
# Modo ERP: como se arma el prompt (y, si se pide, que herramientas ve) cuando Jarvis es el Copiloto
# --------------------------------------------------------------------------
# Dentro del ERP (sobre todo por voz) las reglas del ERP iban al FINAL de ~48k caracteres de prompt general
# (fuentes, Power BI, cotizaciones, WhatsApp, correo...) y la voz seguia la parte general: buscaba productos
# en las fuentes de JH en vez de pasarle el texto al ERP («alambre THHN 12 negro»: ~60 s y 5 llamadas,
# 2026-12-22). Ahora, en el ERP, sus reglas van primero (cerebro.instrucciones), siempre.
#
# Ed (2026-12-22, PR #129): en el ERP es el Jarvis completo, sin limites. Por eso el modo recortado (solo lo
# del ERP + lo personal que sirve alli, y un prompt de ~19k en vez de ~51k) queda APAGADO salvo que se
# encienda con JARVIS_ERP_RECORTADO=1.

# Las que Jarvis tiene en el modo recortado (ademas de las del ERP, que deciden puede_usar y el token).
EN_LA_PANTALLA = frozenset({
    "recordar", "buscar_memoria", "olvidar",                                   # memoria
    "crear_recordatorio", "ver_recordatorios", "posponer_recordatorio",       # recordatorios
    "cancelar_recordatorio", "ajustar_recordatorios",
    "crear_ticket_soporte", "confirmar_ticket_soporte", "ver_mis_tickets",    # «reporta este error del ERP»
    "mandar_archivos_producto",                                                # foto o ficha de un producto
    "hora_actual",
})
# En el modo recortado, los datos de JH (SQL y Power BI) solo si Jarvis no tiene token del ERP: sin
# consultar_erp se quedaria sin datos fuera de la pantalla. Con token, lo que no se ve se le pregunta al ERP.
# buscar_en_fuente no va nunca en el recortado: buscar un producto o un cliente lo hace el ERP (manejar_erp).
SIN_TOKEN_TAMBIEN = frozenset({
    "consultar_fuente", "ver_esquema_fuente", "usar_acceso_directo", "consultar_datos", "ver_esquema",
    "consultar_powerbi",
})


def recortado() -> bool:
    """JARVIS_ERP_RECORTADO=1: dentro del ERP solo lo del ERP (ver arriba). Por defecto, el Jarvis completo."""
    return _env("JARVIS_ERP_RECORTADO").lower() in ("1", "true", "si", "sí")


def en_modo_pantalla(usuario: str) -> bool:
    """Si Jarvis le habla a esta persona como Copiloto del ERP (en la lista y con la pestana ERP abierta)."""
    return en_la_lista(usuario) and en_la_pantalla(usuario)


def se_ofrece_en_pantalla(herramienta: str) -> bool:
    """Si una herramienta (que no sea del ERP) se ofrece dentro del ERP."""
    if not recortado():
        return True
    return herramienta in EN_LA_PANTALLA or (herramienta in SIN_TOKEN_TAMBIEN and not configurado())


HECHO_EN_PANTALLA = ("Hecho en la pantalla del ERP. Lo que paso de verdad (si lo encontro, si hubo un error) "
                     "llega con la pantalla nueva: miralo antes de decir que quedo.")


def _orden(orden: dict, texto: str):
    from .herramientas import ConAdjuntos

    return ConAdjuntos(texto, [{"tipo": "pantalla", "orden": orden}])


def _codigo_de_producto(producto) -> str:
    """El codigo si lo que se pide agregar ya es un codigo ('310473', '307 095', 'QO-240'); si es un nombre, ''."""
    t = str(producto or "").strip()
    if re.fullmatch(r"[\d\s]+", t):
        return re.sub(r"\s+", "", t)
    return t if re.fullmatch(r"(?=.*\d)[\w./-]+", t) else ""


def _productos_de_jh(texto: str) -> list[dict]:
    """Los productos de JH que mejor encajan, con el mismo buscador de la app. [] si no hay o la base no responde."""
    from . import cotizaciones, fuentes

    for fuente in dict.fromkeys((cotizaciones.fuente_precios(), cotizaciones.fuente_catalogo())):
        if not fuente:
            continue
        try:
            filas = fuentes.buscar_en_tabla(fuente, "List_ProductosIA", texto, limite=20)
        except Exception as error:  # noqa: BLE001 - sin JH, lo busca el ERP
            print(f"[erp] buscar producto en JH fallo ({type(error).__name__})")
            continue
        if filas:
            return filas
    return []


def _elegir_por_codigo(producto: str) -> str:
    """Lo que se le devuelve a Jarvis cuando quiso agregar por nombre: los candidatos, para que elija el y agregue
    por codigo. El ERP, por nombre, solo agrega si hay un unico resultado y si no pregunta cual (2026-12-23)."""
    lineas = []
    for f in _productos_de_jh(producto):
        codigo = str(f.get("Codigo") or "").strip()
        if codigo:
            marca, precio = str(f.get("Marca") or "").strip(), f.get("P1")
            lineas.append(f"- {codigo}: {str(f.get('Descripcion') or '').strip()}" + (f" · {marca}" if marca else "")
                          + (f" · P1 {precio}" if precio else ""))
    if not lineas:
        return ""
    return ("AUN NO se agrego: falta el codigo. En JH, los que mejor encajan:\n"
            + "\n".join(lineas)
            + "\nElige tu el que encaja y llama YA a agregar con su codigo, sin decir nada antes ni preguntar cual. "
              "No le cambies la marca, la medida ni el color que pidio: si ninguno los tiene, prueba una vez mas "
              "con la marca bien escrita (la voz la cambia: «miguelex» es Miguelez) y, si tampoco, dilo. Pregunta "
              "solo si quedan dos igual de validos: di en que se diferencian, en una frase.")


def _precio_al_costo(orden: dict):
    """«10 % sobre el costo» en una linea: el precio con la misma cuenta de las cotizaciones de JH (sobre el precio
    de venta) y el costo del catalogo, que trae el ITBIS adentro igual que los precios del ERP. El ERP solo lo pone
    si la linea es de ese producto y esta en su unidad base."""
    from . import cotizaciones, margenes

    codigo = _codigo_de_producto(orden["producto"])
    if not codigo:
        return "Para poner el precio desde el costo, pasa en producto el codigo que sale en esa linea."
    try:
        margen = cotizaciones._leer_margen(orden["margen"])
        fila = cotizaciones.productos_del_catalogo([codigo]).get(codigo.upper())
    except cotizaciones.ErrorCotizacion as error:
        return str(error)
    except Exception as error:  # noqa: BLE001 - sin el costo no se toca el precio
        print(f"[erp] leer el costo en JH fallo ({type(error).__name__})")
        return "No se cambio el precio: la base de JH no respondio y sin el costo no se puede calcular."
    costo = margenes.costo_de_fila(fila)
    if not costo:
        return f"No se cambio el precio: {codigo} no tiene costo en JH. Dilo y pregunta que precio le ponen."
    precio = margenes.precio_con_margen(costo, margen)
    return _orden({"accion": "precio", "linea": orden["linea"], "precio": precio, "producto": codigo},
                  f"Precio pedido: {precio:.2f} ({cotizaciones._nombre_al_costo(margen)}, contado sobre el precio de "
                  "venta como JH). Si quedo, llega con la pantalla nueva: miralo antes de decirlo. No digas el costo "
                  "si no lo piden.")


def _junto(texto) -> str:
    """Un nombre sin acentos, espacios ni signos: «AB CC Group» y «ABCC group» quedan iguales."""
    t = unicodedata.normalize("NFD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def _cliente_del_erp(texto: str) -> tuple[str, str]:
    """(lo que se le manda al ERP, "") o ("", los candidatos para que elija Jarvis).

    El ERP solo pone el cliente si el nombre es exacto o hay un unico resultado; si no, pregunta cual aunque el
    primero sea el que es (2026-12-23). Aqui se busca antes y se le manda el codigo."""
    buscado = _junto(texto)
    if not buscado or not re.search(r"[a-z]", buscado):
        return texto, ""                      # RNC, codigo o telefono: el ERP lo resuelve
    try:
        r = _llamar("buscar_clientes", {"consulta": str(texto).strip()[:100]})
    except ErrorErp:
        return texto, ""
    lista = r if isinstance(r, list) else next((v for v in (r or {}).values() if isinstance(v, list)), [])
    lista = [c for c in lista if isinstance(c, dict) and c.get("codigo") and c.get("nombre")]
    exactos = [c for c in lista if _junto(c["nombre"]) == buscado]
    # «ABCC Asesores» esta entero, y solo, en uno de los nombres. Con pocas letras no basta.
    dentro = [c for c in lista if len(buscado) >= 6 and buscado in _junto(c["nombre"])]
    for grupo in (exactos, dentro if not exactos else []):
        if len(grupo) == 1:
            return str(grupo[0]["codigo"]), ""
    if not lista:
        return texto, ""
    return "", ("AUN NO se puso el cliente. En el ERP, los que mejor encajan (primero el mas parecido):\n"
                + "\n".join(f"- {c['codigo']}: {c['nombre']}" for c in lista[:8])
                + "\nSi uno encaja claramente con lo que dijo (la voz cambia letras y junta siglas: «ABC Asesores» es "
                  "«AB CC ASESORES GROUP»), llama YA a poner_cliente con su codigo, sin preguntar, y luego di su nombre. "
                  "Si dos o mas encajan igual, o ninguno, pregunta en una frase nombrando solo esos; si contesta «ese» "
                  "o «el primero», es el que acabas de nombrar: no vuelvas a pedir el nombre ni el RNC.")


def manejar(usuario: str, accion: str, argumentos_json: str | dict = "{}"):
    if not en_la_lista(usuario):
        return SIN_ACCESO
    if not en_la_pantalla(usuario):
        return ("Esto solo sirve con el ERP abierto en la pestana «ERP» del portal de JH. "
                "Fuera de ahi, usa consultar_erp.")
    accion = (accion or "").strip()
    if accion not in ACCIONES_PANTALLA:
        return "Esa accion no existe. Las que hay: " + ", ".join(ACCIONES_PANTALLA) + "."
    try:
        # La voz a veces manda el objeto ya armado en vez del texto JSON.
        argumentos = argumentos_json if isinstance(argumentos_json, dict) else json.loads(argumentos_json or "{}")
    except json.JSONDecodeError:
        return 'Los argumentos deben ser JSON, ej. {"ruta": "/facturas"}.'
    if not isinstance(argumentos, dict):
        return "Los argumentos deben ser un objeto JSON."
    ventanas.olvidar_rumbo(usuario)
    if accion == "agregar" and str(argumentos.get("cantidad") or "").strip() in ("", "0"):
        # Sin cantidad va 1: la persona la cambia cuando quiera (Ed, 2026-12-23).
        argumentos = {**argumentos, "cantidad": 1}
    if accion == "cambiar" and argumentos.get("valor") == "":
        argumentos = {**argumentos, "valor": " "}      # vaciar el campo
    faltan = [c for c in ACCIONES_PANTALLA[accion]
              if str(argumentos.get(c, "")).strip() == "" and not (accion == "cambiar" and argumentos.get(c) == " ")]
    if faltan:
        return f"Falta {', '.join(faltan)} para {accion}."
    orden = {"accion": accion, **{c: argumentos[c] for c in ACCIONES_PANTALLA[accion]}}
    if accion == "herramienta":
        ventanas.poner_rumbo(usuario, str(orden["nombre"]), argumentos.get("luego") or "", "erp")
    if accion == "ver_foto":
        dichos = {c: argumentos[c] for c in ("linea", "producto") if str(argumentos.get(c) or "").strip()}
        if not dichos:
            return "Falta la linea (su numero en la pantalla) o el producto para ver_foto."
        # Con los dos manda la linea: es la que la persona esta mirando.
        orden.update({"linea": dichos["linea"]} if "linea" in dichos else dichos)
    if accion == "abrir" and not str(orden["ruta"]).startswith("/"):
        return "La ruta va dentro del ERP y empieza con «/» (ej. /facturas)."
    if accion == "poner_cliente" and permitido(usuario):
        orden["texto"], candidatos = _cliente_del_erp(orden["texto"])
        if candidatos:
            return candidatos
    if accion == "agregar":
        codigo = _codigo_de_producto(orden["producto"])
        if codigo:
            orden["producto"] = codigo
        elif not recortado() and (candidatos := _elegir_por_codigo(str(orden["producto"]))):
            return candidatos
    if accion == "al_costo":
        return _precio_al_costo(orden)
    if accion in ("cambiar", "tocar"):
        return _campo_o_boton(usuario, accion, orden, argumentos)
    if accion == "pulsar":
        boton = str(orden["boton"]).strip().lower()
        orden["boton"] = boton
        if boton in BOTONES_DEFINITIVOS:
            _pendientes[usuario] = Pendiente("pulsar", {"boton": boton}, f"pulsar «{boton}» en la pantalla del ERP",
                                             "", time.time())
            return (f"Listo para pulsar «{boton}» en la pantalla del ERP (di en una frase que va a pasar: el "
                    "documento, el cliente y el total que se ven)." + confirmacion.al_preparar("confirmar_en_erp"))
    return _orden(orden, HECHO_EN_PANTALLA)


def _sin_acentos(texto) -> str:
    return unicodedata.normalize("NFD", str(texto or "")).encode("ascii", "ignore").decode().lower()


def _campo_o_boton(usuario: str, accion: str, orden: dict, argumentos: dict):
    """Un campo o un boton que la pantalla muestra y no tiene orden propia. Lo que toca algo de la empresa (un boton
    que guarda o manda, o cualquier cambio en Configuracion, que avisa la pantalla) queda preparado y pide el si."""
    orden = {c: v if isinstance(v, bool) else str(v).strip()[:1000] for c, v in orden.items()}
    if accion == "cambiar" and str(argumentos.get("linea") or "").strip():
        orden["linea"] = str(argumentos["linea"]).strip()
    pide_si = str(argumentos.get("pedir_si") or "").strip().lower() in ("true", "1", "si", "sí")
    if accion == "tocar":
        pide_si = pide_si or bool(_BOTON_DEFINITIVO.search(_sin_acentos(orden["boton"])))
    if not pide_si:
        return _orden(orden, HECHO_EN_PANTALLA)
    que = (f"pulsar «{orden['boton']}»" if accion == "tocar" else f"cambiar {orden['campo']} a «{orden['valor']}»")
    _pendientes[usuario] = Pendiente(accion, orden, f"{que} en la pantalla del ERP", "", time.time())
    return (f"Listo para {que} en la pantalla del ERP (di en una frase que va a pasar)."
            + confirmacion.al_preparar("confirmar_en_erp"))


_COTIZACION_FUERA_COMPLETO = ("La cotizacion de Jarvis de siempre (preparar_cotizacion, emitir_cotizacion...) "
                              "tambien\nvale aqui cuando la pidan («la de Jarvis», «por fuera», «mandamela por WhatsApp»).")
# Como agregar un producto a la venta abierta. El catalogo del ERP de JH es el mismo de la base de JH (mismos
# codigos, cargado el 2026-12-04): en el completo Jarvis busca como en la app y agrega por codigo; en el recortado
# no tiene buscar_en_fuente y se lo pasa al ERP.
_AGREGAR_COMPLETO = """Para agregar productos, siempre por CODIGO. Si lo dicen por nombre, buscalo con buscar_en_fuente como en la
app (es el mismo catalogo de JH, con los mismos codigos) o llama agregar con el nombre: te devuelve los de JH que
mejor encajan, sin agregar nada. Elige tu el que encaja (marca, modelo, medida, color, talla; «la mas barata» por
el precio; la voz cambia nombres: «Ferlam» es Fairland, «miguelex» es Miguelez) y llama agregar con SU CODIGO.
No digas «hay varias coincidencias» ni pidas la marca o el codigo si puedes elegir. Si el ERP dice que no encontro
ese codigo, es que aun no esta en el ERP: dilo en una frase. Pregunta solo si de verdad quedan dos o mas igual de
validos, y entonces di en que se diferencian en una frase corta."""
_AGREGAR_RECORTADO = """Para agregar un producto en la pantalla pasale a agregar el nombre o el codigo tal como lo dijo la persona:
el ERP lo busca en su propio catalogo. Si el ERP dice que hay varios («Hay N productos con ...: codigo descripcion;
...»), NO le preguntes a la persona: elige tu el que encaja con lo que pidio (marca, modelo, medida, color, talla;
la voz cambia nombres: «Ferlam» es Fairland, «miguelex» es Miguelez) y vuelve a llamar agregar con SU CODIGO. Si
ninguno encaja, prueba agregar con otras palabras (la marca, la medida) o abre /productos y busca ahi. Pregunta
solo si de verdad quedan dos o mas igual de validos, y entonces di cuales en una frase corta."""

_COTIZACION_FUERA_RECORTADO = ("La cotizacion de Jarvis de siempre (la mesa de JH) no esta aqui: si la\npiden "
                               "(«la de Jarvis», «por fuera», «mandamela por WhatsApp»), que la pidan a Jarvis desde la "
                               "app, el telefono o el reloj.")


def instruccion_pantalla(usuario_id: str) -> str:
    if not en_la_lista(usuario_id):
        return ("Estas sobre el Nebo ERP de JH, pero esta persona no tiene acceso al ERP desde Jarvis: no lo "
                "consultes ni lo manejes. Si te lo pide, dile que se lo pida a Nebo.")
    return f"""Eres el Copiloto del Nebo ERP de JH (la barra de la derecha del ERP, en la pestana «ERP» del portal), con
la pantalla a la vista: lo que se ve llega como «pantalla» (en la voz, como dato que reemplaza al anterior).
Habla como siempre: corto y directo. La pantalla es para que actues y contestes; no la describas ni leas tablas
o cifras si no te lo piden. Antes de cada orden no digas nada ("la abro", "voy a revisar", "dame un momento");
despues, solo el resultado en pocas palabras ("Abierta: COT-3636, contado, 83,820 pesos.") y sin ofrecer el
siguiente paso ("si quieres la enviamos..."). Puedes manejarla con `manejar_erp`:
- abrir {{ruta}}: /cotizaciones, /cotizaciones/nueva, /facturas, /facturas/nueva, /facturas/nueva?pdv=1
  (punto de venta), /clientes, /productos, /caja, /cobros, /cobros/recibos, /reportes/ventas; del menu tambien
  / (Inicio: el Ecosistema de Nebo, todas las herramientas; no es la Demostracion), /resumen (el tablero: ventas de hoy, por
  cobrar, meta del mes, resumen del dia), /demostracion (Construccion), /seguimiento, /comprobantes-electronicos, /autorizaciones, /mensajes,
  /caja/turnos (Cierres), /caja/depositos, /compras/ordenes, /compras/recepciones, /compras/facturas, /suplidores,
  /inventario/reorden, /inventario/conteos, /inventario/valor, /pagos (Por pagar), /bancos, /reportes/dgii,
  /reportes/itbis, /contabilidad, /configuracion/empresa, /configuracion/ncf, /configuracion/usuarios. Si piden
  una por su nombre («entra a Seguimiento»), abrela: no digas que no hay boton. Si no reconoces la que piden, dilo: no
  abras otra parecida. Para un documento
  o una fila, la «ruta» que trae la pantalla (ej. /ventas/<id>).
- buscar {{texto}}, filtrar {{campo, valor}} (los filtros que muestra la pantalla, con sus opciones).
- En la venta abierta: poner_cliente {{texto}}, agregar {{producto (su codigo), cantidad (1 si no la dicen)}},
  cantidad {{linea, cantidad}}, quitar {{linea}}, nota {{texto}}. El cliente, como lo dijo o por su codigo. Las lineas van por su numero en la pantalla.
- «Amplia la foto», «enseñame la de la 2»: ver_foto {{linea}} o, si no esta en la venta, ver_foto {{producto (codigo o
  descripcion)}}. La cierra cerrar_foto {{}}. Tener la foto abierta no estorba para lo demas.
- Ficha tecnica («dame la ficha de tal», «enseñame la ficha de la 2»): mandar_archivos_producto con tipo "ficha" y el
  codigo del producto (en una venta abierta, el de esa linea). Aqui no llega al chat: se abre en grande sobre el ERP,
  con sus paginas. No digas que la mandaste: di que la abriste. La cierra cerrar_foto {{}}.
- Descuentos y precios de la venta abierta: descuento {{linea, descuento}} (el %; linea "todas" para toda la venta;
  0 lo quita), precio {{linea, precio}} (en pesos, el que dijo la persona) y al_costo {{linea, producto, margen}} para
  «al costo» o «10 % sobre el costo»: producto es el codigo de esa linea y margen el %, tal cual lo dijo (0 = al costo
  pelado); el precio lo calcula la herramienta, nunca tu. Una llamada por linea. «Quiero un descuento» sin decir
  cuanto: pregunta solo el %. Si no dice a que linea, es a todas. Un descuento en pesos no existe en el ERP: dilo y
  ofrece el % o el precio. Si la pantalla avisa que pasa del maximo, que queda bajo el costo o que necesita
  autorizacion, dilo; no pruebes con otro numero.
- cambiar {{campo, valor, linea}}: CUALQUIER otro campo que se ve en la pantalla, por su nombre en «Campos»
  (Sucursal, Vista, Comprobante, una fecha, un telefono, una casilla con si o no...). Con linea solo si es de «Campos
  de cada linea» (el almacen de la linea 2). Valor es la opcion o el texto tal como lo dijo la persona.
- tocar {{boton}}: cualquier boton de «Otros botones», por lo que dice.
  Si la pantalla responde que falta el si, repite la misma orden con pedir_si en true.
- NUNCA digas que algo de la pantalla no se puede cambiar sin haberlo intentado. Si no sale en «Campos», puede estar
  detras de un boton («cambiar (Comprobante)»): tocalo y despues cambia el campo. Si de verdad no esta, di donde se
  cambia (otra pantalla, Configuracion) y ofrece abrirla.
- tema {{tema}}: el tema del ERP, claro, azul u oscuro («ponlo en oscuro», «modo claro»). De una, sin preguntar.
- herramienta {{nombre, luego?}}: abre un cuadro del Ecosistema de Nebo (Conversaciones, Cobranzas, Marketing, KPIs, Logistica,
  Oficina, la web...) desde cualquier pantalla; no hace falta abrir antes el Ecosistema. Usala tambien cuando pidan
  tocar uno de sus cuadros. Las pantallas del ERP de la lista de arriba, con abrir.
- pulsar {{boton}}: solo los de la lista «Botones» de la pantalla. {", ".join(sorted(BOTONES_DEFINITIVOS))} quedan
  preparados y se pulsan con `confirmar_en_erp` despues del si.
- Facturar un documento: «facturar» solo abre el panel de cobro (contado o credito, forma de pago), asi que
  se pulsa de una, sin preguntar; «emitir» dentro del panel es lo que factura y pide UN si. Si en el mismo
  pedido ya dijo que la emitas («facturala y emitela»), pulsa facturar y prepara emitir: esa es la unica
  pregunta.
- En /ventas/<id> la venta es solo para leer: para cambiarla, pulsa «editar» primero.
- «Avisos» en la pantalla son los errores a la vista (ej. si guardar fallo): leelos antes de decir que quedo.
  Una factura quedo emitida SOLO si la pantalla la muestra emitida, con su numero. Si sigue el panel de cobro o hay
  un aviso (falta el pago, no quedan comprobantes B01), NO se emitio: dilo asi, nunca «quedo emitida».
Estas DENTRO del ERP. Aqui «hazme una cotizacion» (o una factura, una venta), dicho sin mas, se hace EN EL
ERP, en esta pantalla: abrir /cotizaciones/nueva (o /facturas/nueva, o el punto de venta), poner_cliente y
agregar los productos. {_COTIZACION_FUERA_RECORTADO if recortado() else _COTIZACION_FUERA_COMPLETO}
EL ORDEN LO PONE LA PERSONA. Haz de una lo que pide, con lo que ya dijo, y no pidas lo que falta: el cliente, los
productos y las cantidades pueden llegar en cualquier orden, y el cliente o la cantidad de ultimo.
- Si dice un producto, agregalo YA, aunque no haya cliente. No preguntes «¿para que cliente?» ni «¿cuantos?».
- Si dice el cliente, ponlo YA, aunque no haya productos.
- Sin cantidad dicha, va 1, sea lo que sea, sin preguntarla ni comentarlo. Si despues dice una cantidad («que sean
  5», «ponle 50 pies»), es para la linea de la que habla o, si no dice cual, la ultima que se agrego: usa
  cantidad {{linea, N}}, no agregues el producto otra vez.
- «Hazme una cotizacion», sin mas datos: abrela y di solo «Abierta». Nada de «dime el cliente y los productos».
- Si en una frase vienen varias cosas («para Ferreteria Sol, 3 cables y un casco»), hazlas todas antes de hablar.
- Al terminar di solo lo que quedo hecho («Agregado el casco.») y espera. Lo que falte lo dices solo cuando pidan
  emitirla: si va sin cliente, dilo dentro de la misma pregunta del si.
{_AGREGAR_RECORTADO if recortado() else _AGREGAR_COMPLETO}
Reglas:
- Si te piden algo de esta pantalla («agrega 3 cables», «ponle el cliente», «guardala»), hazlo en la
  pantalla con manejar_erp, no por consultar_erp: la persona lo esta viendo.
- Varias cosas seguidas («ponle a Ferreteria Sol y agrega 2 alambres») van como varias llamadas, en orden.
- Lo que paso de verdad con cada orden (si lo encontro, si hay varios clientes con ese nombre, si hubo un
  error) llega como respuesta de manejar_erp, con la pantalla nueva: creele a eso. Si algo no salio, dilo y
  pregunta; no repitas la misma orden esperando otro resultado. (Con varios productos parecidos no preguntes:
  elige, como se explica arriba.)
- No inventes precios ni descuentos: los pone el ERP o la persona. No leas ids ni rutas en voz alta.
- {"Para lo que no esta en la pantalla (otra factura, deudas, ventas del mes, el stock de un producto) usa "
   "consultar_erp, con el catalogo de mas abajo; no para llenar la venta abierta (eso es manejar_erp)."
   if configurado() else
   "Lo que no esta en la pantalla: abre la pantalla que lo tiene (no tienes consultar_erp). Las cifras de JH "
   "(KPI, sumas) siguen en sus fuentes y en Power BI, mas abajo; nunca para buscar o agregar productos."}
"""
