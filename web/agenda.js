/* La agenda del teléfono para los chats de WhatsApp (solo dentro del APK de Android).

   WhatsApp vinculado solo trae el nombre que cada contacto se puso; el nombre con que la
   persona lo guardó está en su teléfono. Dentro de la app, al abrir Jarvis (como mucho
   una vez al día), se lee la agenda con el plugin nativo Agenda (movil/, AgendaPlugin) y
   se manda a /api/apps/whatsapp/agenda: solo nombre y número. La primera vez se pregunta;
   si dice que no, no se vuelve a preguntar (se puede hacer desde Integraciones). */
import { confirmar } from "/dialogo.js";

const PERMISO = "jarvis_agenda_permiso";     // "si" | "no"
const ULTIMA = "jarvis_agenda_ultima";       // ms de la última sincronización
const CADA_MS = 24 * 3600 * 1000;

// Jarvis corre en un iframe de estructura.js, y Capacitor en Android solo atiende los plugins
// que pide el marco principal ("Plugin execution is allowed in Main Frame only"): con el
// Capacitor del iframe la llamada ni llegaba al teléfono y Android nunca pedía el permiso.
// Mismo origen, así que se usa el de arriba (igual que NotaVoz en apps/whatsapp.js).
function capacitor() {
  let C = window.Capacitor;
  try {
    if (window.top !== window && window.top.Capacitor) C = window.top.Capacitor;
  } catch { /* otro origen: el propio */ }
  return C;
}

export function agendaNativa() {
  const C = capacitor();
  return C?.isNativePlatform?.() ? C.Plugins?.Agenda || null : null;
}

/** Dentro de la app de Android (traiga o no el plugin de la agenda: la v4 no lo trae). */
export function enLaApp() {
  return !!capacitor()?.isNativePlatform?.();
}

// Si algo se traba del lado nativo, que el botón no quede en «Leyendo…» para siempre
// (da tiempo a que la persona conteste el permiso de Android).
const ESPERA_MS = 3 * 60 * 1000;
function leerAgenda(agenda) {
  return Promise.race([
    agenda.leer(),
    new Promise((_, mal) => setTimeout(() => mal(Object.assign(new Error("sin respuesta"), { code: "SIN_RESPUESTA" })), ESPERA_MS)),
  ]);
}

const PREGUNTA = "¿Usar los nombres de tu agenda en WhatsApp?\n\n" +
  "Jarvis guardará solo el nombre y el número de tus contactos, para mostrar y buscar a cada uno " +
  "como lo tienes guardado. Puedes borrarlos cuando quieras en Integraciones.";

async function tieneWhatsApp() {
  try {
    return (await (await fetch("/api/apps/whatsapp/estado")).json()).conectado === true;
  } catch (_) {
    return false;
  }
}

// Cada intento deja una linea en el log del servidor (cuantos leyo o que error dio): en el
// APK no hay consola y, con un permiso de mas en algunos telefonos (Xiaomi), la agenda
// puede llegar vacia sin ningun error.
function anotar(mensaje) {
  try {
    fetch("/api/cliente/error", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ donde: "agenda " + navigator.userAgent, mensaje }) });
  } catch (_) { /* nada */ }
}

/** Sincroniza si toca. Con forzar (botón de Integraciones) no mira la fecha ni el "no". */
export async function sincronizarAgenda({ forzar = false } = {}) {
  try {
    return await sincronizar(forzar);
  } catch (error) {
    anotar(`fallo (${forzar ? "boton" : "al abrir"}): ${error?.code || ""} ${error?.message || error}`);
    throw error;
  }
}

async function sincronizar(forzar) {
  const agenda = agendaNativa();
  if (!agenda) return null;
  if (!forzar) {
    if (localStorage.getItem(PERMISO) === "no") return null;
    if (Date.now() - Number(localStorage.getItem(ULTIMA) || 0) < CADA_MS) return null;
    if (!(await tieneWhatsApp())) return null;
    if (localStorage.getItem(PERMISO) !== "si") {
      const si = await confirmar(PREGUNTA, { si: "Usar mis contactos", no: "Ahora no" });
      localStorage.setItem(PERMISO, si ? "si" : "no");
      if (!si) return null;
    }
  }
  const { contactos } = await leerAgenda(agenda);      // aquí Android pide el permiso de Contactos
  anotar(`leidos ${contactos?.length ?? "?"} contactos (${forzar ? "boton" : "al abrir"})`);
  if (!contactos?.length) {
    throw Object.assign(new Error("El teléfono devolvió la agenda vacía."), { code: "VACIA" });
  }
  const r = await fetch("/api/apps/whatsapp/agenda", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ contactos }),
  });
  if (!r.ok) {
    anotar(`el servidor respondio ${r.status}`);
    return null;
  }
  localStorage.setItem(PERMISO, "si");
  localStorage.setItem(ULTIMA, String(Date.now()));
  return r.json();
}

export function olvidarAgenda() {
  localStorage.removeItem(ULTIMA);
  localStorage.setItem(PERMISO, "no");
}
