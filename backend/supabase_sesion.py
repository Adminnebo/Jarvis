"""El puente con los paneles.

Los tres paneles comparten un directorio de usuarios en Supabase. Aqui se
valida el token de sesion de una persona, se lee su perfil y se decide si
puede usar Jarvis y con que rol.

Este modulo no sabe de HTTP ni de cookies: solo traduce un token en un
usuario. Lo de arriba lo hace acceso.py.
"""

import os
import re
import threading
import time

import httpx

from . import puerta

# Quien es este asistente. Fijo en el codigo y no en una variable: que Jarvis atienda a otra
# empresa no puede depender de un .env mal copiado. Los usuarios de JH no llevan marca (su panel
# rechaza a quien lleve una), asi que la suya es la vacia.
ASISTENTE = puerta.Asistente(id="jarvis", instalacion="", admin_entra=True)

# Los ids de quienes vienen de los paneles llevan este prefijo, para no chocar
# con los que salen de los sufijos de las variables de entorno.
PREFIJO = "sb-"

# Cuanto vale un perfil ya leido. La cookie de Jarvis dura 30 dias; sin
# revalidar, quitarle el permiso a alguien no surtiria efecto hasta entonces.
VIGENCIA = 60

# Si la base no responde, cuanto se conserva el ultimo perfil conocido. Un
# corte breve no debe echar a nadie a mitad de una conversacion.
GRACIA = 300

UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def configurado() -> bool:
    """Si falta algo, el puente queda apagado y solo entran las contrasenas.

    La service role hace falta porque la revalidacion de cada minuto corre en
    el servidor, sin el token de la persona: sin ella no hay con que leer
    profiles.
    """
    return all(
        os.getenv(variable, "").strip()
        for variable in ("SUPABASE_ANON_KEY", "SUPABASE_PROJECT_REF",
                         "SUPABASE_SERVICE_ROLE_KEY")
    )


def url_proyecto() -> str:
    referencia = os.getenv("SUPABASE_PROJECT_REF", "").strip()
    return f"https://{referencia}.supabase.co"


def id_de_token(token: str) -> str | None:
    """Valida el token contra Supabase y devuelve el uuid de quien lo trajo.

    Se le pregunta a Supabase en vez de verificar la firma aqui: asi no hace
    falta guardar el secreto de firma del proyecto, y un token revocado deja
    de valer de inmediato.
    """
    if not token or not configurado():
        return None

    respuesta = httpx.get(
        f"{url_proyecto()}/auth/v1/user",
        headers={
            "Authorization": f"Bearer {token}",
            "apikey": os.getenv("SUPABASE_ANON_KEY", "").strip(),
        },
        timeout=10,
    )
    if respuesta.status_code != 200:
        return None
    return respuesta.json().get("id")


def token_con_password(email: str, password: str) -> str | None:
    """El token de sesion de Supabase con el correo y la contrasena de los paneles.

    Para entrar a Jarvis sin pasar por un panel. Supabase comprueba la
    contrasena (y limita los intentos); aqui solo se recibe el token, que
    despues pasa por el mismo camino que el del boton del panel. None si las
    credenciales no valen o Supabase no responde.
    """
    if not configurado() or not (email or "").strip() or not password:
        return None
    try:
        respuesta = httpx.post(
            f"{url_proyecto()}/auth/v1/token",
            params={"grant_type": "password"},
            json={"email": email.strip(), "password": password},
            headers={"apikey": os.getenv("SUPABASE_ANON_KEY", "").strip()},
            timeout=10,
        )
    except httpx.HTTPError:
        return None
    if respuesta.status_code != 200:
        return None
    return respuesta.json().get("access_token") or None


def perfil(uuid: str) -> dict | None:
    """El perfil de esa persona en la tabla que comparten los paneles.

    Por la API de Supabase, no por una conexion directa a Postgres: esa pedia
    la contrasena de la base -y una cadena mal puesta dejaba a todos afuera-
    solo para leer una fila.

    Lleva ademas la marca de empresa (puerta.CAMPO), que vive en Auth y no en
    profiles. Si no se puede leer, falla todo: sin saber de que empresa es
    alguien no se le deja entrar.
    """
    if not UUID.match(uuid or ""):
        # Va dentro del filtro de la API. Viene de Supabase, pero comprobarlo
        # aqui es lo que garantiza que nunca entre otra cosa.
        raise ValueError("El identificador no es un uuid.")

    llave = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    respuesta = httpx.get(
        f"{url_proyecto()}/rest/v1/profiles",
        params={
            "id": f"eq.{uuid}",
            "select": "id,email,full_name,role,permissions,platforms",
            "limit": "1",
        },
        headers={"apikey": llave, "Authorization": f"Bearer {llave}"},
        timeout=10,
    )
    respuesta.raise_for_status()
    filas = respuesta.json()
    if not filas:
        return None

    cuenta = httpx.get(
        f"{url_proyecto()}/auth/v1/admin/users/{uuid}",
        headers={"apikey": llave, "Authorization": f"Bearer {llave}"},
        timeout=10,
    )
    cuenta.raise_for_status()
    datos = cuenta.json()
    if datos.get("id") != uuid:
        raise RuntimeError("Supabase no devolvio la cuenta que se le pidio.")
    return {**filas[0], puerta.CAMPO: puerta.marca_de(datos)}


def _marcas() -> dict[str, str]:
    """La marca de empresa de cada usuario del directorio, por su uuid."""
    llave = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    marcas: dict[str, str] = {}
    for pagina in range(1, 51):
        respuesta = httpx.get(
            f"{url_proyecto()}/auth/v1/admin/users",
            params={"page": str(pagina), "per_page": "500"},
            headers={"apikey": llave, "Authorization": f"Bearer {llave}"},
            timeout=10,
        )
        respuesta.raise_for_status()
        # Hasta la pagina vacia: Supabase puede dar menos por pagina de lo que se le pide.
        cuentas = respuesta.json().get("users") or []
        if not cuentas:
            break
        marcas.update({c["id"]: puerta.marca_de(c) for c in cuentas})
    return marcas


# --------------------------------------------------------------------------
# Cache de perfiles
# --------------------------------------------------------------------------

_cache: dict[str, tuple[float, dict | None]] = {}
_candado = threading.Lock()


def perfil_cacheado(uuid: str) -> dict | None:
    """El perfil, releido como mucho una vez por minuto.

    Devuelve el ultimo conocido si la base no responde, hasta GRACIA segundos.
    Pasado eso propaga el error: preferimos dejar a alguien fuera antes que
    mantener viva una sesion que ya no podemos comprobar.
    """
    ahora = time.monotonic()

    with _candado:
        guardado = _cache.get(uuid)
    if guardado and ahora - guardado[0] < VIGENCIA:
        return guardado[1]

    try:
        fresco = perfil(uuid)
    except Exception:  # noqa: BLE001 - la base puede no responder
        if guardado and ahora - guardado[0] < GRACIA:
            return guardado[1]
        raise

    with _candado:
        _cache[uuid] = (ahora, fresco)
    return fresco


def limpiar_cache() -> None:
    with _candado:
        _cache.clear()


# --------------------------------------------------------------------------
# De perfil a usuario de Jarvis
# --------------------------------------------------------------------------

def _nombre_de_perfil(datos: dict) -> str:
    correo = (datos.get("email") or "").strip()
    return (datos.get("full_name") or "").strip() or correo.split("@")[0] or "Alguien"


def nombres_de_perfiles(uuids: list[str]) -> dict[str, str]:
    """El nombre de cada perfil, de una sola vez. Para el tablero de consumo.

    Un pedido por persona haria esperar al tablero una vuelta a Supabase por
    cada una. Los uuids se comprueban igual que en perfil(): van dentro del
    filtro de la API.
    """
    validos = [uuid for uuid in uuids if UUID.match(uuid or "")]
    if not validos or not configurado():
        return {}

    llave = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    respuesta = httpx.get(
        f"{url_proyecto()}/rest/v1/profiles",
        params={"id": f"in.({','.join(validos)})", "select": "id,full_name,email"},
        headers={"apikey": llave, "Authorization": f"Bearer {llave}"},
        timeout=10,
    )
    respuesta.raise_for_status()
    return {fila["id"]: _nombre_de_perfil(fila) for fila in respuesta.json()}


def perfiles_de_jarvis() -> list[dict]:
    """Todos los perfiles del directorio, para la pestana Cuentas (claves_propias.py).

    Se traen todos y se filtran con usuario_de_perfil(), el mismo criterio del login,
    en vez de repetir la regla en un filtro de la API.
    """
    if not configurado():
        return []
    llave = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    respuesta = httpx.get(
        f"{url_proyecto()}/rest/v1/profiles",
        params={"select": "id,email,full_name,role,permissions", "limit": "2000"},
        headers={"apikey": llave, "Authorization": f"Bearer {llave}"},
        timeout=10,
    )
    respuesta.raise_for_status()
    filas = [fila for fila in respuesta.json() if UUID.match(str(fila.get("id") or ""))]
    marcas = _marcas()
    # Quien no salga en _marcas() va sin el campo, y sin el no entra.
    return [{**f, puerta.CAMPO: marcas[f["id"]]} if f["id"] in marcas else f for f in filas]


EXCLUIDOS = "JARVIS_PANELES_EXCLUIDOS"


def excluido(correo: str | None) -> bool:
    """Si ese correo no entra a Jarvis aunque su rol o sus permisos lo dejen.

    A los de otras empresas ya los para su marca (puerta.py). Esta lista queda
    para dejar fuera a alguien en concreto. JARVIS_PANELES_EXCLUIDOS lleva correos o dominios separados
    por coma: "@jdlferreteria.com,alguien@gmail.com".
    """
    correo = (correo or "").strip().lower()
    if not correo:
        return False
    for entrada in os.getenv(EXCLUIDOS, "").split(","):
        entrada = entrada.strip().lower()
        if entrada and (correo == entrada or (entrada.startswith("@") and correo.endswith(entrada))):
            return True
    return False


def usuario_de_perfil(datos: dict | None):
    """El usuario de Jarvis que corresponde a ese perfil, o None si no entra.

    Aqui NO se replica todo permcatalog.js. Solo importan las claves de
    Jarvis, y ningun respaldo del catalogo las concede: un perfil sin permisos
    explicitos no llega nunca al asistente. La regla esta en puerta.py.
    """
    from . import acceso, cuentas

    if not datos or excluido(datos.get("email")):
        return None
    rol = puerta.rol_de(ASISTENTE, datos)
    if rol is None:
        return None

    nombre = _nombre_de_perfil(datos)

    # Por aqui pasan el login, la revalidacion de cada minuto y los relojes
    # vinculados, asi que la organizacion queda puesta en los tres.
    return acceso.Usuario(
        f"{PREFIJO}{datos['id']}", nombre, rol,
        organizacion_id=cuentas.organizacion_de_paneles(),
    )


def entrar(token: str):
    """El usuario que corresponde a un token de panel, o None.

    Cualquier fallo devuelve None. Un problema con Supabase deja a la gente
    fuera; nunca la deja pasar.
    """
    if not configurado():
        return None

    try:
        uuid = id_de_token(token)
        if not uuid:
            return None
        return usuario_de_perfil(perfil_cacheado(uuid))
    except Exception:  # noqa: BLE001 - no poder comprobar es no entrar
        return None


REFERENCIA = re.compile(r"^[a-z0-9]{20}$")


def diagnostico(token: str) -> str:
    """Por que no entro. Solo se llama cuando entrar() ya dijo que no.

    Existe porque un unico 403 para todos los casos hace imposible saber si
    falta una variable de entorno, si la sesion del panel caduco o si a la
    persona de verdad no le dieron permiso. Son arreglos distintos y los hace
    gente distinta.

    Cuando algo lanza, el motivo lleva el paso y la clase de la excepcion
    ("error-perfil:UndefinedTable"): sin eso, una red caida, una tabla que no
    existe y una cadena de conexion mala dan el mismo mensaje. El texto
    completo de la excepcion va solo al log del servidor, porque puede llevar
    el host de la base.
    """
    if not configurado():
        return "apagado"

    if not REFERENCIA.match(os.getenv("SUPABASE_PROJECT_REF", "").strip()):
        return "ref-invalida"

    paso = "token"
    try:
        uuid = id_de_token(token)
        if not uuid:
            return "token"

        paso = "perfil"
        datos = perfil_cacheado(uuid)
        if not datos:
            return "sin-perfil"

        if usuario_de_perfil(datos):
            return "ok"
        return "otra-empresa" if puerta.es_de_otra_empresa(ASISTENTE, datos) else "permiso"
    except Exception as fallo:  # noqa: BLE001 - el fallo es el resultado
        detalle = str(fallo)
        # La service role abre la base entera saltandose las reglas de
        # acceso. Si un error la repitiera, ni al log ni a la persona.
        llave = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if llave:
            detalle = detalle.replace(llave, "<SUPABASE_SERVICE_ROLE_KEY>")
        clase = type(fallo).__name__
        print(f"  Fallo al comprobar acceso ({paso}): {clase}: {detalle[:300]}")

        motivo = f"error-{paso}:{clase}"
        # Un ProgrammingError sin subclase lo lanza psycopg por un fallo del
        # lado del cliente, y la clase sola no dice cual. Su mensaje no lleva
        # secretos, asi que se muestra: sin el, diagnosticar exige entrar al
        # log del servidor, que no siempre tiene a mano quien pulsa el boton.
        if clase == "ProgrammingError" and detalle:
            motivo += f" | {detalle.splitlines()[0][:160]}"
        # Lo mismo con la API: 401 es la service role mal puesta y 404 que
        # no existe profiles. La clase sola no los distingue.
        respuesta = getattr(fallo, "response", None)
        if clase == "HTTPStatusError" and respuesta is not None:
            motivo += f" | {respuesta.status_code}"
        return motivo


def revalidar(usuario):
    """Comprueba que quien vino de un panel sigue teniendo permiso.

    Los usuarios de contrasena por variable pasan intactos: su permiso vive en
    el entorno, no en la base.
    """
    if not usuario or not usuario.id.startswith(PREFIJO):
        return usuario

    if not configurado():
        return None

    try:
        return usuario_de_perfil(perfil_cacheado(usuario.id[len(PREFIJO):]))
    except Exception:  # noqa: BLE001
        return None
