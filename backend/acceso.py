"""Control de acceso.

Jarvis nacio para correr en localhost, donde no hacia falta pedir nada. En un
servidor la historia cambia: quien tenga la URL puede consultar tu base de
datos, leer tus recuerdos y gastar tus creditos de OpenAI.

Por eso, si esto corre hospedado y no hay JARVIS_PASSWORD, la aplicacion no se
sirve. Es preferible un despliegue que no arranca a uno abierto de par en par.
"""

import hashlib
import hmac
import html
import os
import re
import time
from dataclasses import dataclass

from . import rutas

COOKIE = "jarvis_acceso"
DURACION = 30 * 24 * 3600   # 30 dias


PREFIJO = "JARVIS_PASSWORD_"


@dataclass(frozen=True)
class Usuario:
    id: str
    nombre: str
    rol: str        # "admin" | "usuario"
    # Solo lo llevan las cuentas de organizacion (cuentas.py). None para las
    # de JARVIS_PASSWORD_<NOMBRE> y las de los paneles de Supabase.
    organizacion_id: str | None = None


def _catalogo() -> list[tuple[Usuario, str]]:
    """Cada persona con su contrasena, leidas del entorno.

    El admin es quien tiene JARVIS_PASSWORD; su nombre sigue saliendo de
    JARVIS_USUARIO, como cuando habia un solo usuario. Los demas salen del
    sufijo de la variable: JARVIS_PASSWORD_JORGE es jorge, y se llama Jorge.
    """
    entradas: list[tuple[Usuario, str]] = []

    nombre_admin = os.getenv("JARVIS_USUARIO", "").strip() or "Admin"
    principal = os.getenv("JARVIS_PASSWORD", "").strip()
    entradas.append((Usuario("admin", nombre_admin, "admin"), principal))

    for variable, valor in sorted(os.environ.items()):
        if not variable.startswith(PREFIJO):
            continue

        sufijo = variable[len(PREFIJO):].strip()
        contrasena = (valor or "").strip()

        # Una contrasena vacia dejaria entrar a cualquiera, y un sufijo vacio
        # no da un id con el que separar la memoria. El aviso no va aqui: esto
        # corre en cada peticion y llenaria el log. Lo hace avisar_de_*().
        if not sufijo or not contrasena:
            continue

        entradas.append(
            (Usuario(sufijo.lower(), sufijo.capitalize(), "usuario"), contrasena)
        )

    return entradas


def usuarios() -> list[Usuario]:
    return [usuario for usuario, _ in _catalogo()]


def clave() -> str:
    return os.getenv("JARVIS_PASSWORD", "").strip()


def protegido() -> bool:
    return bool(clave())


def obligatorio() -> bool:
    """Hospedado sin contrasena es el unico caso que bloqueamos por completo."""
    return rutas.hospedado() and not protegido()


def clave_de_sesion() -> bytes:
    """La clave con la que se firman las cookies.

    Antes se firmaba con la contrasena misma, pero con varias personas el token
    tiene que decir quien es y la firma no puede depender de una sola clave.

    Se deriva de JARVIS_CLAVE_SECRETA en vez de usarla tal cual, para no
    reutilizar la clave que cifra las credenciales. Sin esa variable se deriva
    de las contrasenas configuradas: estable entre despliegues mientras no
    cambien. Cambiar JARVIS_CLAVE_SECRETA cierra la sesion de todos, y esa es
    la forma de echar a alguien de inmediato.
    """
    secreta = os.getenv("JARVIS_CLAVE_SECRETA", "").strip()
    if not secreta:
        secreta = "|".join(sorted(c for _, c in _catalogo() if c))
    return hmac.new(secreta.encode("utf-8"), b"sesiones", hashlib.sha256).digest()


def _firma(id_usuario: str, caduca: int) -> str:
    # El sello de la cuenta (claves_propias.py) entra en la firma: cambiarlo cierra todas
    # sus sesiones. Vacio -lo normal- deja la firma exactamente como era.
    from . import claves_propias

    sello = claves_propias.sello(id_usuario)
    cuerpo = (f"{id_usuario}.{caduca}" + (f".{sello}" if sello else "")).encode("utf-8")
    return hmac.new(clave_de_sesion(), cuerpo, hashlib.sha256).hexdigest()


def crear_token(usuario: Usuario) -> str:
    caduca = int(time.time()) + DURACION
    return f"{usuario.id}.{caduca}.{_firma(usuario.id, caduca)}"


def usuario_de_token(valor: str | None) -> Usuario | None:
    """El usuario que hay dentro de un token valido, o None."""
    if not valor:
        return None

    partes = valor.split(".", 2)
    if len(partes) != 3:
        return None

    id_usuario, caduca_texto, firma = partes

    try:
        caduca = int(caduca_texto)
    except ValueError:
        return None

    if caduca < time.time():
        return None

    if not hmac.compare_digest(firma, _firma(id_usuario, caduca)):
        return None

    from . import supabase_sesion

    if id_usuario.startswith(supabase_sesion.PREFIJO):
        # Quien viene de un panel no vive en el catalogo de variables: su
        # nombre y su permiso los confirma supabase_sesion.revalidar() contra
        # profiles, en el middleware. Aqui solo consta que la firma es buena.
        #
        # El rol es "sin-confirmar" a proposito, y no "usuario": asi, si algun
        # dia alguien llama a esta funcion sin revalidar despues, lo que
        # reciba no le sirve para pasar por ningun control.
        return Usuario(id_usuario, id_usuario, "sin-confirmar")

    from . import cuentas

    if id_usuario.startswith(cuentas.PREFIJO):
        # Vive en jarvis.db, no en el entorno: si borraron la cuenta, esto
        # devuelve None y el token deja de valer, igual que con una variable.
        return cuentas.usuario_de_id(id_usuario[len(cuentas.PREFIJO):])

    # Que la firma sea buena no basta: si le quitaron su variable, ese token
    # ya no vale.
    return usuario_de_id(id_usuario)


def usuario_de_id(id_usuario: str) -> Usuario | None:
    """Busca en el catalogo de variables de entorno. No sirve para 'sb-' ni 'u-'."""
    return next((u for u in usuarios() if u.id == id_usuario), None)


def quien_entra(intento: str) -> Usuario | None:
    """Devuelve la persona cuya contrasena es la escrita, o None.

    Recorre todas las contrasenas sin cortar en la primera coincidencia: si
    saliera antes, el tiempo de respuesta revelaria cuantos usuarios hay y en
    que orden estan.
    """
    escrita = (intento or "").strip()
    encontrado: Usuario | None = None

    for usuario, contrasena in _catalogo():
        if not contrasena:
            continue
        if hmac.compare_digest(escrita, contrasena) and encontrado is None:
            encontrado = usuario

    return encontrado


def por_defecto() -> Usuario:
    """Quien es el usuario cuando no hay login: en local, y solo ahi."""
    return _catalogo()[0][0]


def _variables_ignoradas() -> list[str]:
    """Variables con el prefijo que no llegan a ser un usuario."""
    return [
        variable
        for variable, valor in sorted(os.environ.items())
        if variable.startswith(PREFIJO)
        and (not variable[len(PREFIJO):].strip() or not (valor or "").strip())
    ]


def avisar_de_contrasenas_repetidas() -> None:
    """Revisa la configuracion de usuarios y avisa de lo que quedo mal.

    Se llama una sola vez, al arrancar. Dos personas con la misma contrasena
    son indistinguibles al entrar, y callarlo mezclaria sus memorias sin que
    nadie se entere; gana el primero del catalogo. Una variable ignorada suele
    ser un despiste que deja a alguien afuera sin explicacion.
    """
    for variable in _variables_ignoradas():
        print(f"  AVISO: se ignora {variable}: sufijo o contrasena vacios.")

    vistas: dict[str, str] = {}
    repetidas: list[str] = []

    for usuario, contrasena in _catalogo():
        if not contrasena:
            continue
        if contrasena in vistas:
            repetidas.append(f"{usuario.id} y {vistas[contrasena]}")
        else:
            vistas[contrasena] = usuario.id

    for par in repetidas:
        print(
            f"  AVISO: {par} se repiten la contrasena. No se pueden distinguir "
            "al entrar y comparten memoria. Ponles contrasenas distintas."
        )

    # Un puente con la clave del admin entra como admin: lo que gasta no se
    # anota a su organizacion y no se cobra. Paso con el reloj sin que nadie
    # lo notara, asi que se dice con todas las letras.
    admin = clave()
    for puente in ("reloj", "lentes"):
        propia = os.getenv(f"{PREFIJO}{puente.upper()}", "").strip()
        if admin and propia == admin:
            print(
                f"  AVISO: {PREFIJO}{puente.upper()} es igual a JARVIS_PASSWORD, "
                f"asi que el puente de {puente} entra como admin. Su gasto solo "
                "llega a su organizacion si el puente manda X-Jarvis-Puente; "
                "si no, no se cobra. Para que entre como el mismo, dale una "
                "clave distinta, aqui y en el puente."
            )


# --------------------------------------------------------------------------
# Paginas
# --------------------------------------------------------------------------

_ESTILO = """
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap');
  body { margin:0; min-height:100vh; min-height:100dvh; display:grid; place-items:center; background:#0a0a0b;
         color:#ececf0; font:14px/1.55 "Inter",system-ui,sans-serif; -webkit-font-smoothing:antialiased; }
  .caja { width:min(360px,92vw); box-sizing:border-box; padding:28px; border:1px solid #232327; border-radius:12px; background:#111113; }
  h1 { margin:0 0 4px; font-size:15px; font-weight:600; }
  p { color:#7d7d86; font-size:13px; }
  a { color:#4da3ff; text-decoration:none; } a:hover { text-decoration:underline; }
  input { width:100%; box-sizing:border-box; margin-top:12px; padding:9px 12px; border-radius:6px;
          border:1px solid #232327; background:#0a0a0b; color:#ececf0; font:inherit; outline:none; }
  input:focus { border-color:#4da3ff; box-shadow:0 0 0 3px rgba(77,163,255,.12); }
  @supports (-webkit-touch-callout: none) { input { font-size:16px; } }
  button { width:100%; margin-top:14px; padding:9px; border:none; border-radius:6px; background:#ededf0;
           color:#0a0a0b; font:inherit; font-weight:500; cursor:pointer; }
  button:hover { background:#fff; }
  code { background:#0a0a0b; padding:2px 6px; border:1px solid #232327; border-radius:4px; color:#ececf0;
         font:12.5px "JetBrains Mono",ui-monospace,monospace; }
  .mal { color:#ffc9c9; font-size:13px; margin-top:14px; }
  .bien { color:#9be9a8; font-size:13px; margin-top:14px; }
  ol { color:#7d7d86; font-size:13px; padding-left:20px; }
  li { margin-bottom:8px; }
"""


# Para que "Agregar a inicio" en iPhone/iPad (y el icono del navegador) salga con el
# icono y el nombre de Jarvis tambien desde la pantalla de entrada. Ver web/agregar-inicio.js.
CABEZA_APP = (
    '<link rel="manifest" href="/manifest.webmanifest">'
    '<link rel="icon" href="/iconos/jarvis-192.png">'
    '<link rel="apple-touch-icon" href="/iconos/jarvis-180.png">'
    '<meta name="apple-mobile-web-app-capable" content="yes">'
    '<meta name="mobile-web-app-capable" content="yes">'
    '<meta name="apple-mobile-web-app-title" content="Jarvis">'
    '<meta name="apple-mobile-web-app-status-bar-style" content="black">'
    '<meta name="theme-color" content="#0a0a0b">'
)


def pagina_login(error: str = "") -> str:
    """La primera pantalla: el correo y la contrasena de los paneles (o de una cuenta
    de Jarvis). La clave de Jarvis queda en un enlace aparte (/acceso/clave)."""
    aviso = f'<p class="mal">{error}</p>' if error else ""
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{CABEZA_APP}<title>Jarvis - Entrar</title><style>{_ESTILO}</style></head><body>
<div class="caja">
  <h1>Jarvis</h1>
  <p>Entra con el correo y la contrasena de los paneles.</p>
  <form method="post" action="/acceso/cuenta">
    <input type="email" name="email" placeholder="Correo" required
           autofocus autocomplete="email">
    <input type="password" name="password" placeholder="Contrasena" required
           autocomplete="current-password">
    <button type="submit">Entrar</button>
  </form>
  {aviso}
  <p style="margin-top:18px;"><a href="/acceso/clave">Entrar con una clave del servidor</a></p>
  <p><a href="/acerca">Que es el Asistente Virtual</a> · <a href="/privacidad">Politica de privacidad</a></p>
</div></body></html>"""


def pagina_clave(error: str = "") -> str:
    """Entrar con la clave de Jarvis (JARVIS_PASSWORD y las de cada persona)."""
    aviso = f'<p class="mal">{error}</p>' if error else ""
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{CABEZA_APP}<title>Jarvis - Clave</title><style>{_ESTILO}</style></head><body>
<div class="caja">
  <h1>Jarvis</h1>
  <p>Entrar con una clave del servidor. Si creaste tu propia clave de Jarvis,
     entra con tu correo en la otra pantalla.</p>
  <form method="post" action="/acceso">
    <input type="password" name="clave" placeholder="Clave del servidor"
           autofocus autocomplete="current-password">
    <button type="submit">Entrar</button>
  </form>
  {aviso}
  <p style="margin-top:18px;"><a href="/acceso">Entrar con el correo de los paneles</a></p>
</div></body></html>"""


def pagina_registro(error: str = "", hecho: str = "") -> str:
    """Alta de organizaciones. Solo la ve quien administra Jarvis.

    Los dos mensajes se escapan: `hecho` lleva el nombre de la organizacion
    tal como se escribio, y esto se arma con un f-string.
    """
    aviso = (
        f'<p class="mal">{html.escape(error)}</p>' if error
        else f'<p class="bien">{html.escape(hecho)}</p>' if hecho
        else ""
    )
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{CABEZA_APP}<title>Jarvis - Nueva organizacion</title><style>{_ESTILO}</style></head><body>
<div class="caja">
  <h1>Nueva organizacion</h1>
  <p>Con la primera persona que la administra. Esa persona entra despues con
     su correo y puede sumar al resto de su gente.</p>
  <form method="post" action="/registro">
    <input type="text" name="organizacion" placeholder="Nombre de la organizacion"
           autofocus required>
    <input type="text" name="nombre" placeholder="Nombre de quien la administra" required>
    <input type="email" name="email" placeholder="Su correo" required
           autocomplete="off">
    <input type="password" name="password" placeholder="Su contrasena (minimo 8 caracteres)"
           required autocomplete="new-password">
    <button type="submit">Crear</button>
  </form>
  {aviso}
  <p style="margin-top:18px;"><a href="/">Volver a Jarvis</a></p>
</div></body></html>"""


def pagina_nueva_clave(nombre: str, error: str = "", minimo: int = 10) -> str:
    """«Crea tu clave de Jarvis»: lo unico que ve quien tiene la marca de cambiar la clave."""
    aviso = f'<p class="mal">{html.escape(error)}</p>' if error else ""
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{CABEZA_APP}<title>Jarvis - Crea tu clave</title><style>{_ESTILO}</style></head><body>
<div class="caja">
  <h1>Crea tu clave de Jarvis</h1>
  <p>Hola, {html.escape(nombre)}. Por seguridad, Jarvis ahora usa una clave solo tuya,
     distinta de la del panel. Se guarda cifrada sin vuelta atras: nadie, ni el equipo
     de Nebo, la puede ver.</p>
  <p>Desde ahora entras con tu correo y esta clave.</p>
  <form method="post" action="/acceso/nueva-clave">
    <input type="password" name="clave" placeholder="Clave nueva (minimo {minimo} caracteres)"
           required minlength="{minimo}" autofocus autocomplete="new-password">
    <input type="password" name="confirmacion" placeholder="Repitela" required
           minlength="{minimo}" autocomplete="new-password">
    <button type="submit">Guardar y entrar</button>
  </form>
  {aviso}
  <form method="post" action="/salir" style="margin-top:6px">
    <button type="submit" style="background:none;color:#7d7d86;padding:4px;margin-top:4px">Salir</button>
  </form>
</div></body></html>"""


def pagina_entrar_cuenta(error: str = "") -> str:
    """/acceso/cuenta: la misma pantalla que la primera (correo de los paneles)."""
    return pagina_login(error)


def pagina_sin_proteger() -> str:
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{CABEZA_APP}<title>Jarvis - falta configurar</title><style>{_ESTILO}</style></head><body>
<div class="caja">
  <h1>Falta una contrasena</h1>
  <p>Jarvis no se sirve en un servidor sin proteccion. Quien tenga esta URL
     podria consultar tus bases de datos, leer tus recuerdos y gastar tus
     creditos de OpenAI.</p>
  <ol>
    <li>En tu proveedor, abre las variables de entorno del servicio.</li>
    <li>Agrega <code>JARVIS_PASSWORD</code> con una contrasena larga.</li>
    <li>Vuelve a desplegar.</li>
  </ol>
  <p>En local no hace falta: sin variable, Jarvis funciona normal.</p>
</div></body></html>"""


def pagina_de_entrada() -> str:
    """Recibe el token del panel y lo convierte en una sesion de Jarvis.

    El token llega en el fragmento de la URL, no en la query: el fragmento no
    se manda al servidor, asi que no queda en los logs de acceso ni se filtra
    por la cabecera Referer. Se borra de la barra en cuanto se lee, para que
    tampoco quede en el historial.

    El POST es al mismo origen porque la cookie es SameSite=Lax y no se
    guardaria en un POST venido de otro sitio.
    """
    guion = """
// La pagina principal lee esto para mostrar el nombre y el boton de volver.
// Va en sessionStorage, que es de esta pestana: abrir Jarvis por su cuenta
// en otra no hereda la marca. Del panel se guarda solo el origen, que es lo
// que el navegador manda entre sitios, y solo si es http(s).
function marcarQueVieneDeUnPanel() {
  try {
    sessionStorage.setItem('jarvis_desde_panel', '1');
    const origen = document.referrer ? new URL(document.referrer) : null;
    if (origen && /^https?:$/.test(origen.protocol) && origen.origin !== location.origin) {
      sessionStorage.setItem('jarvis_panel_origen', origen.origin);
    }
  } catch (e) {
    // Sin sessionStorage (navegacion privada estricta) no hay boton; se entra igual.
  }
}

(async () => {
  const mensaje = document.getElementById('mensaje');
  const token = new URLSearchParams(location.hash.slice(1)).get('t');
  history.replaceState(null, '', location.pathname);

  if (!token) {
    mensaje.textContent = 'Falta el token. Vuelve a entrar desde el panel.';
    return;
  }

  try {
    const r = await fetch('/acceso/supabase', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: token }),
    });
    if (r.ok) { marcarQueVieneDeUnPanel(); location.replace('/'); return; }
    const datos = await r.json().catch(() => ({}));
    // La cuenta ya tiene su clave propia de Jarvis: el panel solo no basta.
    if (datos.codigo === 'usa_tu_clave') { location.replace('/acceso?m=clave'); return; }
    mensaje.textContent = datos.error || 'No se pudo entrar.';
  } catch (e) {
    mensaje.textContent = 'No se pudo contactar con Jarvis.';
  }
})();
"""
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{CABEZA_APP}<title>Jarvis</title><style>{_ESTILO}</style></head><body>
<div class="caja">
  <h1>Jarvis</h1>
  <p id="mensaje">Entrando...</p>
</div>
<script>{guion}</script>
</body></html>"""


# --------------------------------------------------------------------------
# Que se puede pedir sin haber entrado
# --------------------------------------------------------------------------

LIBRES = (
    "/acceso", "/api/salud", "/api/version", "/entrar", "/acceso/supabase",
    # Cerrar sesion tiene que funcionar aunque la cookie ya no valga.
    "/salir",
    "/acceso/cuenta", "/acceso/clave", "/api/dispositivos/vincular", "/privacidad", "/acerca",
    # Crear la clave propia: la ruta revisa la cookie por su cuenta (claves_propias.py).
    "/acceso/nueva-clave",
    # El manifiesto y los iconos de "Agregar a inicio": iOS los pide sin sesion.
    "/manifest.webmanifest",
    # El service worker de las notificaciones Web Push (web/sw.js): con la redireccion al
    # login el registro falla sin avisar. No lleva datos: solo muestra lo que llega.
    "/sw.js",
    # La app de Android para bajarla con Chrome, desde este servidor (rutas_movil.py). Es la
    # misma que se puede bajar de GitHub; sin cuenta y clave no abre nada.
    "/descargar/jarvis.apk",
    # Vuelve de Google sin cookie garantizada; la protege el state firmado (gmail.py).
    "/integraciones/gmail/callback",
    # Lo cargan los paneles de JH desde otro dominio (sin cookie de Jarvis).
    "/jarvis-widget.js", "/voz.js",
    # Vuelve de Zernio/Meta (state firmado) y el webhook de Zernio (firma HMAC). Ver whatsapp_chats.py.
    "/integraciones/whatsapp/callback", "/integraciones/whatsapp/webhook",
    # El webhook de Evolution: lo protege la clave de cada instancia (whatsapp_chats.py).
    "/integraciones/whatsapp/evolution",
    # Vuelve de Zernio/Microsoft (state firmado). Ver outlook.py.
    "/integraciones/outlook/callback",
    # Vuelve de la app propia de Microsoft (state firmado). Ver outlook.py y microsoft.py.
    "/integraciones/microsoft/callback",
    # Entra con su propia clave, no con una sesion: la revisa la ruta (costos.py).
    "/api/costos/resumen",
    # El panel de Reactivacion de JH, con su propia clave (puente_reactivacion.py).
    "/api/puente/reactivacion/ventas",
    # El cruce por productos de Cotizaciones de JH, con la misma clave (puente_cotizaciones.py).
    "/api/puente/cotizaciones/ventas-productos",
    "/api/puente/cotizaciones/factura",
    # Los bots de Camila (n8n de JH), con su propia clave (puente_camila.py).
    "/api/puente/camila/consulta", "/api/puente/camila/estado",
)


# El bot de Meet entra con el token de subida de cada reunión y el enlace de
# WhatsApp con su firma: los revisa rutas_reuniones.py, no la sesión.
# La sala de una presencial: el participante entra con el código (invitados sin
# cuenta) y manda niveles con su token; lo revisa rutas_salas.py.
LIBRES_PATRON = re.compile(r"^/api/reuniones/[0-9a-f]{32}/(eventos|audio|hablantes|voces)$|^/reuniones/accion$"
                           r"|^/sala/[A-Za-z0-9_-]{12}$|^/api/salas/[A-Za-z0-9_-]{12}(/unirse|/niveles)?$"
                           r"|^/apps/(sala\.js|sala\.css|niveles\.js)$|^/iconos/jarvis-[0-9a-z-]+\.png$")


def es_libre(ruta: str) -> bool:
    return ruta in LIBRES or bool(LIBRES_PATRON.match(ruta))


# Lo unico que abre el token de un aparato vinculado (reloj, lentes): hablar con
# Jarvis por texto o por voz, sus herramientas y anotar su gasto. Un reloj
# perdido no lee el correo ni cambia integraciones desde fuera de la voz.
RUTAS_DE_APARATOS = (
    "/api/estado", "/api/chat", "/api/herramienta", "/api/consumo/voz", "/api/dispositivos/yo",
    "/api/voz/config", "/api/voz/sesion", "/api/voz/sdp", "/api/voz/traza", "/api/voz/hablar",
    "/api/fotos", "/api/reloj/version", "/api/reloj/apk",
)


def abre_un_aparato(ruta: str, metodo: str) -> bool:
    return ruta in RUTAS_DE_APARATOS or (ruta == "/api/voz/registro" and metodo == "POST")


def exige_superadmin(ruta: str) -> bool:
    """La pestana Cuentas: solo los ids de JARVIS_SUPERADMINS (claves_propias.py), no
    cualquier admin."""
    return ruta == "/api/cuentas" or ruta.startswith("/api/cuentas/")


def exige_admin(ruta: str, metodo: str) -> bool:
    """Que solo puede hacer quien administra Jarvis.

    Se decide aqui y lo aplica el middleware. Esconder el boton en la web es
    comodidad, no control de acceso.
    """
    if ruta.startswith("/api/fuentes"):
        return True
    if ruta == "/api/esquema/refrescar":
        return True
    # Solo el tablero de gasto. /api/consumo/voz no entra: lo escribe el
    # navegador de cualquiera durante la sesion de voz.
    if ruta == "/api/consumo" and metodo in ("GET", "DELETE"):
        return True
    # Organizaciones: lo que consumio cada una es del negocio, y administrar la
    # propia tambien quedo para el super admin. El prefijo cubre las dos:
    # /api/organizacion (la propia) y /api/organizaciones (todas).
    if ruta.startswith("/api/organizacion"):
        return True
    # El asistente de cada organizacion (nombre, foto, videos) lo configura
    # solo el super admin de Nebo.
    if ruta.startswith("/api/asistente"):
        return True
    # Accesos directos: los carga y edita solo el super admin (los de
    # /api/fuentes/*/accesos ya los cubre la regla de /api/fuentes).
    if ruta.startswith("/api/accesos"):
        return True
    # Las tablas de compras de JH (costos, proveedores): solo quien administra Jarvis.
    if ruta.startswith("/api/compras-jh"):
        return True
    # Leer lo que se dijo en voz es auditoria: ahi va literal lo que hablo
    # cualquiera con los lentes. Escribirlo no, que eso lo hace el puente con
    # la clave de siempre y no tiene por que ser admin.
    if ruta == "/api/voz/registro" and metodo == "GET":
        return True
    # Crear organizaciones. Estuvo abierto a cualquiera, y como las fuentes de
    # datos son comunes, cualquiera que tuviera la URL podia registrarse y
    # consultarlas.
    if ruta == "/registro":
        return True
    return False
