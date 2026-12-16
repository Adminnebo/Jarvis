/* "Agregar a inicio": Jarvis como app en la pantalla de inicio del telefono.

   - iPhone/iPad: Apple no deja instalar una web con un boton (no hay beforeinstallprompt),
     asi que se muestran los pasos con un dibujo: Compartir (abajo en el iPhone con Safari,
     arriba en el iPad y en Chrome) > Agregar a inicio. En iOS, ademas, las notificaciones
     solo funcionan desde la app de inicio (push.js).
   - Chrome/Edge en Android y en la computadora: el navegador avisa que se puede instalar
     (beforeinstallprompt) y el boton lo instala de una vez con prompt().
   - Otros navegadores de Android: los pasos del menu ⋮.

   Al abrir Jarvis en el telefono (no en la app ya agregada, nunca en el APK) sale una vez
   una ventanita; si la cierran, no vuelve sola en 30 dias. En Ajustes (menu de cuadritos)
   y en Integraciones queda siempre el boton «Agregar a inicio».

   Las vistas viven en marcos (estructura.js): todo se mira en la ventana de arriba, que es
   la que se instala y la que recibe beforeinstallprompt. */

import { elegir } from "/dialogo.js";

const CLAVE = "jarvis-inicio-cerrado";
const PAUSA = 30 * 24 * 3600 * 1000;
const ESPERA_MS = 2500;

const COMPARTIR = '<svg viewBox="0 0 24 24" aria-hidden="true" class="ai-icono"><path d="M12 3l4 4-1.4 1.4L13 6.8V15h-2V6.8L9.4 8.4 8 7z"/><path d="M6 10h3v2H6v8h12v-8h-3v-2h3a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2z"/></svg>';
const MAS = '<svg viewBox="0 0 24 24" aria-hidden="true" class="ai-icono"><path d="M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zm0 2v14h14V5zm6 3h2v3h3v2h-3v3h-2v-3H8v-2h3z"/></svg>';
const PUNTOS = '<svg viewBox="0 0 24 24" aria-hidden="true" class="ai-icono"><circle cx="12" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="19" r="2"/></svg>';

function arriba() {
  try {
    if (window.top !== window && window.top.location.origin === location.origin) return window.top;
  } catch { /* otro origen: la propia */ }
  return window;
}

// Chrome/Edge avisan una sola vez, al cargar: se guarda el evento en la ventana de arriba.
if (arriba() === window) {
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();               // sin la barrita del navegador: lo ofrecemos nosotros
    window.jarvisInstalar = e;
    window.dispatchEvent(new Event("jarvis-instalable"));
  });
  window.addEventListener("appinstalled", () => {
    window.jarvisInstalar = null;
    document.querySelector(".jd .ai")?.closest("dialog")?.close("no");
  });
}

export function esIOS() {
  const ua = navigator.userAgent || "";
  // El iPad con iPadOS se presenta como Mac: se le reconoce por la pantalla tactil.
  return /iPad|iPhone|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export function esIPad() {
  return esIOS() && !/iPhone|iPod/.test(navigator.userAgent || "");
}

export function esAndroid() {
  return /Android/i.test(navigator.userAgent || "");
}

/** Dentro del APK (Capacitor) o de un WebView de Android: alli no hay nada que agregar. */
export function enElApk() {
  const w = arriba();
  return Boolean(w.Capacitor?.isNativePlatform?.()) || /; wv\)/.test(navigator.userAgent || "");
}

export function yaEnInicio() {
  const w = arriba();
  return w.navigator.standalone === true || w.matchMedia("(display-mode: standalone)").matches
    || w.matchMedia("(display-mode: fullscreen)").matches;
}

/** El navegador la puede instalar con un boton (Chrome/Edge). */
export function instalable() {
  return Boolean(arriba().jarvisInstalar);
}

/** Si tiene sentido ofrecerlo: fuera del APK, fuera de la app ya agregada, en un telefono o
    tablet (siempre se puede a mano) o en una computadora que la deja instalar. */
export function sePuedeAgregar() {
  if (enElApk() || yaEnInicio()) return false;
  return esIOS() || esAndroid() || instalable();
}

/** El dibujo de donde tocar: la barra con Compartir resaltado y la hoja con «Agregar a inicio». */
function dibujo(compartirAbajo) {
  const barra = `<div class="ai-barra ${compartirAbajo ? "abajo" : "arriba"}">
      <span class="ai-tecla">‹</span><span class="ai-tecla">›</span>
      ${compartirAbajo ? "" : '<span class="ai-direccion">asistente…</span>'}
      <span class="ai-tecla ai-ojo">${COMPARTIR}</span>
      ${compartirAbajo ? '<span class="ai-tecla">▢</span><span class="ai-tecla">⧉</span>' : ""}
    </div>`;
  return `<div class="ai-dibujo" aria-hidden="true">
    <div class="ai-pantalla ${esIPad() ? "tablet" : ""}">
      ${compartirAbajo ? "" : barra}
      <div class="ai-hoja-fondo"></div>
      ${compartirAbajo ? barra : ""}
    </div>
    <span class="ai-flecha">→</span>
    <div class="ai-hoja">
      <span>Copiar</span><span>Agregar a favoritos</span>
      <span class="ai-ojo">Agregar a inicio ${MAS}</span>
    </div>
  </div>`;
}

function pasosIOS() {
  const enSafari = !/CriOS|FxiOS|EdgiOS/.test(navigator.userAgent || "");
  const abajo = enSafari && !esIPad();
  const donde = abajo ? "abajo, en la barra de Safari"
    : enSafari ? "arriba a la derecha, junto a la dirección" : "arriba, en la barra de la dirección";
  return `
    ${dibujo(abajo)}
    <ol>
      <li>Toca <b>Compartir</b> ${COMPARTIR} (${donde}; si no lo ves, toca primero <b>···</b>).</li>
      <li>Baja y toca <b>Agregar a pantalla de inicio</b> ${MAS}.</li>
      <li>Toca <b>Agregar</b>, arriba a la derecha.</li>
    </ol>
    <p class="ai-sub">Ábrela desde el inicio y entra con tu correo de siempre. Ahí puedes activar las notificaciones (en iPhone solo llegan a la app de inicio).</p>`;
}

function pasosAndroid() {
  return `
    <ol>
      <li>Toca el menú ${PUNTOS} del navegador (arriba o abajo a la derecha).</li>
      <li>Toca <b>Agregar a pantalla de inicio</b> o <b>Instalar app</b> ${MAS}.</li>
      <li>Confirma con <b>Agregar</b> o <b>Instalar</b>.</li>
    </ol>
    <p class="ai-sub">¿Tienes la app de Jarvis para Android? Ábrela mejor desde ahí: trae notificaciones, agenda y el reloj.</p>`;
}

/** La ventanita con los pasos o con el boton de instalar. Resuelve true si instalo (o dijo «Listo»). */
export async function explicar() {
  const w = arriba();
  const evento = w.jarvisInstalar;
  const caja = document.createElement("div");
  caja.className = "ai";
  caja.innerHTML = `
    <img src="/iconos/jarvis-180.png" alt="" class="ai-logo" width="56" height="56">
    <p class="ai-titulo">Jarvis en tu pantalla de inicio</p>
    <p class="ai-sub">Se abre como una app: a pantalla completa, sin la barra del navegador.</p>
    ${evento ? '<p class="ai-sub">Tu navegador la instala con un toque.</p>' : esIOS() ? pasosIOS() : pasosAndroid()}`;
  if (!evento) {
    await elegir(caja, { si: "Listo" });
    return true;
  }
  if (!(await elegir(caja, { si: "Instalar", no: "Ahora no" }))) return false;
  try {
    await evento.prompt();
    const { outcome } = await evento.userChoice;
    if (outcome === "accepted") w.jarvisInstalar = null;
    return outcome === "accepted";
  } catch {
    return false;
  }
}

function cerradoHacePoco() {
  return Date.now() - Number(localStorage.getItem(CLAVE) || 0) < PAUSA;
}

const REINTENTOS = 20;   // si hay otra ventanita abierta, se espera (hasta ~1 minuto)

/** La ventanita sola: en el telefono o tablet, fuera del APK y de la app ya agregada.
    Sale solo con la sesion iniciada (esta pagina no carga sin entrar) y sale cada vez que se
    abre Jarvis en el navegador hasta que la persona la cierre: desde ahi no vuelve en 30 dias
    (el boton de Ajustes e Integraciones queda). La pastilla vieja de #70 ya no la esconde. */
export function ofrecer() {
  if (!(esIOS() || esAndroid()) || !sePuedeAgregar()) return;
  try {
    if (cerradoHacePoco()) return;
  } catch { return; }   // sin localStorage (modo privado viejo): mejor no insistir
  let intentos = 0;
  const intentar = async () => {
    if (!sePuedeAgregar()) return;
    if (document.querySelector("dialog[open]") || arriba().document.querySelector("dialog[open]")) {
      if (++intentos < REINTENTOS) setTimeout(intentar, 3000);
      return;
    }
    await explicar();
    // Cerrada por la persona: recien ahi se cuenta (si la pagina se cierra antes, vuelve a salir).
    try { localStorage.setItem(CLAVE, String(Date.now())); } catch { /* sin storage */ }
  };
  setTimeout(intentar, ESPERA_MS);
}
