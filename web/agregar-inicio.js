/* "Agregar a inicio" en iPhone y iPad: iOS no deja instalar una web con un boton
   (no existe beforeinstallprompt), asi que se explica el camino: Compartir >
   Agregar a inicio. Solo sale en iOS y fuera de la app ya agregada. La pastilla
   de abajo se puede cerrar (vuelve a los 14 dias); en Ajustes queda siempre. */

import { mostrar } from "/dialogo.js";

const CLAVE = "jarvis-inicio-oculto";
const PAUSA = 14 * 24 * 3600 * 1000;

const COMPARTIR = '<svg viewBox="0 0 24 24" aria-hidden="true" class="ai-icono"><path d="M12 3l4 4-1.4 1.4L13 6.8V15h-2V6.8L9.4 8.4 8 7z"/><path d="M6 10h3v2H6v8h12v-8h-3v-2h3a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2z"/></svg>';
const MAS = '<svg viewBox="0 0 24 24" aria-hidden="true" class="ai-icono"><path d="M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zm0 2v14h14V5zm6 3h2v3h3v2h-3v3h-2v-3H8v-2h3z"/></svg>';

export function esIOS() {
  const ua = navigator.userAgent || "";
  // El iPad con iPadOS se presenta como Mac: se le reconoce por la pantalla tactil.
  return /iPad|iPhone|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

export function yaEnInicio() {
  return navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
}

/** Si tiene sentido ofrecerlo aqui: iOS, en el navegador (no en la app ya agregada). */
export function sePuedeAgregar() {
  return esIOS() && !yaEnInicio();
}

export function explicar() {
  const enSafari = !/CriOS|FxiOS|EdgiOS/.test(navigator.userAgent || "");
  const donde = enSafari ? "abajo, en la barra de Safari" : "arriba a la derecha, junto a la dirección";
  const caja = document.createElement("div");
  caja.className = "ai";
  caja.innerHTML = `
    <img src="/iconos/jarvis-180.png" alt="" class="ai-logo" width="56" height="56">
    <p class="ai-titulo">Jarvis en tu pantalla de inicio</p>
    <p class="ai-sub">Se abre como una app: a pantalla completa y sin la barra del navegador.</p>
    <ol>
      <li>Toca <b>Compartir</b> ${COMPARTIR} (${donde}; si no lo ves, toca primero <b>···</b>).</li>
      <li>Baja y toca <b>Agregar a pantalla de inicio</b> ${MAS}.</li>
      <li>Toca <b>Agregar</b>, arriba a la derecha.</li>
    </ol>
    <p class="ai-sub">La primera vez que la abras desde el inicio, entra con tu correo de siempre.</p>`;
  return mostrar(caja, { boton: "Listo" });
}

/** La pastilla flotante (una vez cada 14 dias si la cierran). */
export function pastilla() {
  if (!sePuedeAgregar()) return;
  if (Date.now() - Number(localStorage.getItem(CLAVE) || 0) < PAUSA) return;
  const caja = document.createElement("div");
  caja.className = "ai-pastilla";
  caja.innerHTML = `<button type="button" class="ai-abrir"><img src="/iconos/jarvis-180.png" alt="" width="22" height="22">Agregar Jarvis a inicio</button><button type="button" class="ai-cerrar" aria-label="No mostrar">×</button>`;
  caja.querySelector(".ai-abrir").addEventListener("click", () => explicar());
  caja.querySelector(".ai-cerrar").addEventListener("click", () => {
    localStorage.setItem(CLAVE, String(Date.now()));
    caja.remove();
  });
  document.body.appendChild(caja);
}
