/* La app de Jarvis para Android se actualiza desde ella misma (APK v14 o más nuevo).

   Jarvis publica la última versión (/api/movil/version y /api/movil/apk,
   backend/movil_version.py). El plugin nativo «Actualizacion» (movil/, actualizacion/) la
   baja, comprueba que sea la misma app con la misma firma y una versión más alta, y abre el
   instalador de Android: la persona solo toca «Actualizar» (eso Android no deja saltarlo).

   Un APK de antes de la v14 no trae el plugin: ahí se ofrece bajar la nueva UNA vez con
   Chrome (el enlace público de este servidor, /descargar/jarvis.apk); desde esa, ya se
   actualiza sola.

   La app le dice a Jarvis qué versión tiene (cabecera X-Jarvis-Movil-Version; 0 = antes de la
   v14) al abrirse, y así a quien tenga una vieja le llega «Hay una versión nueva de Jarvis». */
import { avisar } from "/dialogo.js";

// Como en agenda.js: Capacitor solo atiende los plugins que pide el marco principal.
function capacitor() {
  let C = window.Capacitor;
  try {
    if (window.top !== window && window.top.Capacitor) C = window.top.Capacitor;
  } catch { /* otro origen: el propio */ }
  return C;
}

function enLaApp() {
  return !!capacitor()?.isNativePlatform?.();
}

export function actualizacionNativa() {
  const C = capacitor();
  return C?.isNativePlatform?.() ? C.Plugins?.Actualizacion || null : null;
}

/** La versión de esta app (0 = un APK de antes de la v14), o null fuera del APK. */
async function versionDeLaApp() {
  if (!enLaApp()) return null;
  const plugin = actualizacionNativa();
  if (!plugin) return 0;
  try {
    return (await plugin.estado()).versionCode || 0;
  } catch {
    return 0;
  }
}

/** Lo que publica Jarvis ({versionCode, versionName, notas, descarga, actualizar}), o null. */
async function publicada(version) {
  try {
    const headers = version == null ? {} : { "X-Jarvis-Movil-Version": String(version) };
    const r = await fetch("/api/movil/version", { headers });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

/** Al abrir Jarvis en el APK (estructura.js): decirle a Jarvis qué versión hay aquí. */
export async function reportarVersion() {
  const version = await versionDeLaApp();
  if (version != null) await publicada(version);
}

const PASOS_PRIMERA_VEZ = `
  <ol class="vinculo-pasos fuente-destino">
    <li>Toca <b>Bajar la app nueva</b>: se abre Chrome y baja el archivo. Si Chrome pregunta,
      toca <b>Descargar de todos modos</b>.</li>
    <li>Al terminar, toca <b>Abrir</b> (o búscalo en <b>Descargas</b>: <b>jarvis.apk</b>).</li>
    <li>Si Android lo pide, deja que Chrome instale apps y toca <b>Actualizar</b>. Tu sesión y
      tus datos se quedan como están.</li>
  </ol>`;

/**
 * El bloque «App de Jarvis» de Integraciones (solo en el APK). Devuelve {caja, hayNueva}: con
 * una versión nueva, Integraciones lo pone arriba (ahí lleva la notificación).
 */
export async function bloqueDeLaApp() {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono";
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const cuerpo = document.createElement("div");
  caja.append(texto, cuerpo);

  const plugin = actualizacionNativa();
  let estado = null;
  try { estado = plugin ? await plugin.estado() : null; } catch { /* como sin plugin */ }
  const version = estado?.versionCode || 0;
  const nueva = await publicada(version);
  const hayNueva = !!nueva && nueva.versionCode > version;

  function acciones(...botones) {
    const fila = document.createElement("div");
    fila.className = "fuente-acciones";
    fila.append(...botones);
    cuerpo.appendChild(fila);
  }

  function boton(nombre, alTocar) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "boton-mini primario";
    b.textContent = nombre;
    b.addEventListener("click", alTocar);
    return b;
  }

  const novedades = nueva?.notas ? ` ${nueva.notas}` : "";

  // APK de antes de la v14: bajar la nueva una sola vez, con Chrome.
  if (!plugin) {
    if (!hayNueva) {
      texto.textContent = "Versión de la app: anterior a la 14.";
      return { caja, hayNueva };
    }
    texto.textContent = `Versión de la app: anterior a la 14. Ya está la versión ${nueva.versionName}.${novedades} `
      + "Esta vez hay que bajarla a mano, una sola vez: desde esa, Jarvis se actualiza desde aquí.";
    cuerpo.insertAdjacentHTML("beforeend", PASOS_PRIMERA_VEZ);
    const bajar = document.createElement("a");
    bajar.className = "boton-mini primario";
    bajar.textContent = "Bajar la app nueva";
    // En el APK, Capacitor abre DENTRO de la app los enlaces de Jarvis (mismo dominio y https),
    // y el WebView no baja APKs. Con http:// lo manda a Chrome (Bridge.launchIntent compara
    // dominio y esquema) y el servidor lo pasa a https: se baja de Jarvis, no de GitHub.
    const enlace = new URL(nueva.descarga, location.href);
    enlace.protocol = "http:";
    bajar.href = enlace.href;
    bajar.target = "_top";
    bajar.rel = "noopener";
    acciones(bajar);
    return { caja, hayNueva };
  }

  const nombre = estado.versionName || String(version);
  function pintarAlDia() {
    texto.textContent = nueva
      ? `Versión de la app: ${nombre}. Es la última.`
      : `Versión de la app: ${nombre}.`;
  }
  if (!hayNueva) {
    pintarAlDia();
    return { caja, hayNueva };
  }

  const progreso = document.createElement("p");
  progreso.className = "integracion-mensaje";
  progreso.setAttribute("role", "status");
  let esperandoPermiso = false;

  function pintarNueva(extra = "") {
    cuerpo.innerHTML = "";
    texto.textContent = `Versión de la app: ${nombre}. Ya está la versión ${nueva.versionName}.${novedades}`;
    if (extra) {
      const p = document.createElement("p");
      p.className = "fuente-destino";
      p.textContent = extra;
      cuerpo.appendChild(p);
    }
    acciones(boton("Actualizar la app", actualizar));
  }

  async function actualizar() {
    cuerpo.innerHTML = "";
    progreso.textContent = "Preparando…";
    cuerpo.appendChild(progreso);
    let escucha = null;
    try {
      escucha = await plugin.addListener("progreso", (p) => { progreso.textContent = p.texto; });
      const r = await plugin.actualizar({ base: location.origin });
      if (r.estado === "permiso") {
        esperandoPermiso = true;
        pintarNueva("Android pide permiso una sola vez: en la pantalla que se abrió, activa "
          + "«Permitir de esta fuente» para Jarvis y vuelve. La actualización sigue sola. Si Jarvis "
          + "se cerró al darlo, ábrelo otra vez y toca «Actualizar la app».");
        return;
      }
      if (r.estado === "al-dia") {
        pintarAlDia();
        return;
      }
      pintarNueva(`Se abrió el instalador de Android con la versión ${nueva.versionName}: toca «Actualizar» `
        + "(Android siempre lo pregunta). Jarvis se cierra un momento; al terminar, toca «Abrir». "
        + "Si lo cancelaste, toca «Actualizar la app» otra vez (ya no vuelve a bajarla).");
    } catch (error) {
      pintarNueva();
      await avisar(error?.message || "No se pudo actualizar la app. Prueba otra vez.");
    } finally {
      escucha?.remove?.();
    }
  }

  // Al volver de los ajustes de Android con el permiso dado, seguir sin otro toque.
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState !== "visible" || !esperandoPermiso || !caja.isConnected) return;
    let e = null;
    try { e = await plugin.estado(); } catch { return; }
    if (e?.puedeInstalar) {
      esperandoPermiso = false;
      actualizar();
    }
  });

  pintarNueva();
  return { caja, hayNueva };
}
