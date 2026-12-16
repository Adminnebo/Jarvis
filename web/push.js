/* Notificaciones Web Push (backend/push_web.py, web/sw.js) fuera del APK:
   iPhone/iPad con iOS 16.4+ SOLO en la app agregada a inicio, y los navegadores que las
   soportan (Chrome, Edge, Firefox, Safari de Mac).

   En el APK no se registra nada: alli siguen las notificaciones nativas (notificaciones.js).
   El permiso se pide SOLO con un toque (iOS lo exige): activar() se llama desde un boton.

   Todo corre en la ventana de arriba (la estructura, "/"): Integraciones vive en un marco
   del mismo origen y llama a estas funciones; el service worker y el permiso son de la de arriba. */

import { enElApk, esIOS, explicar as explicarAgregarAInicio, sePuedeAgregar, yaEnInicio } from "/agregar-inicio.js";

const OCULTO = "jarvis-push-oculto";
const PAUSA = 30 * 24 * 3600 * 1000;

function arriba() {
  try {
    if (window.top !== window && window.top.location.origin === location.origin) return window.top;
  } catch { /* otro origen */ }
  return window;
}

function soportaPush() {
  const w = arriba();
  return "serviceWorker" in w.navigator && "PushManager" in w && "Notification" in w;
}

let config = null;
async function leerConfig() {
  if (!config) {
    const r = await fetch("/api/push/config");
    config = r.ok ? await r.json() : { disponible: false };
  }
  return config;
}

function claveBinaria(b64) {
  const relleno = "=".repeat((4 - (b64.length % 4)) % 4);
  const crudo = atob((b64 + relleno).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(crudo, (c) => c.charCodeAt(0));
}

/** Si el servidor tiene las claves (lo ultimo que se leyo). Para pintar al instante. */
export function disponible() {
  return Boolean(config?.disponible);
}

/** El service worker de la ventana de arriba. Solo fuera del APK. */
export async function registrar() {
  if (enElApk()) return null;
  await leerConfig().catch(() => null);   // de paso: disponible() ya sabe
  // Sin claves en el servidor no se registra nada: la app queda exactamente como antes.
  if (!disponible() || !soportaPush() || arriba() !== window) return null;
  try {
    return await navigator.serviceWorker.register("/sw.js", { scope: "/" });
  } catch {
    return null;
  }
}

async function suscripcionActual() {
  const sw = arriba().navigator.serviceWorker;
  const reg = await sw.getRegistration("/");
  return reg ? reg.pushManager.getSubscription() : null;
}

async function guardar(sub) {
  const r = await fetch("/api/push/suscribir", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ suscripcion: sub.toJSON() }),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se pudo guardar.");
}

/**
 * Donde esta esta persona, para saber que ofrecer:
 * "apk" | "agregar-a-inicio" (iPhone en Safari: primero a inicio) | "no-soportado" |
 * "sin-servidor" (faltan las claves VAPID) | "bloqueado" | "apagado" | "encendido"
 */
export async function situacion() {
  if (enElApk()) return "apk";
  let c;
  try { c = await leerConfig(); } catch { return "sin-servidor"; }
  if (!c.disponible) return "sin-servidor";
  if (esIOS() && !yaEnInicio()) return "agregar-a-inicio";
  if (!soportaPush()) return "no-soportado";
  const permiso = arriba().Notification.permission;
  if (permiso === "denied") return "bloqueado";
  const sub = permiso === "granted" ? await suscripcionActual().catch(() => null) : null;
  return sub ? "encendido" : "apagado";
}

/** Llamar DIRECTO desde el toque de un boton: el permiso se pide antes de cualquier await. */
export async function activar() {
  const w = arriba();
  const permiso = w.Notification.permission === "granted"
    ? Promise.resolve("granted")
    : w.Notification.requestPermission();
  if ((await permiso) !== "granted") throw Object.assign(new Error("Sin permiso"), { code: "SIN_PERMISO" });
  const c = await leerConfig();
  if (!c.disponible) throw new Error("Las notificaciones no están configuradas en el servidor.");
  let reg = await w.navigator.serviceWorker.getRegistration("/");
  if (!reg) reg = await w.navigator.serviceWorker.register("/sw.js", { scope: "/" });
  await w.navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: claveBinaria(c.clave_publica) });
  await guardar(sub);
}

export async function desactivar() {
  const sub = await suscripcionActual().catch(() => null);
  if (!sub) return;
  await fetch("/api/push/borrar", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ endpoint: sub.endpoint }),
  }).catch(() => {});
  await sub.unsubscribe().catch(() => {});
}

export async function probar() {
  const r = await fetch("/api/push/probar", { method: "POST" });
  return r.ok ? (await r.json()).enviados : 0;
}

/** Al abrir la app: si ya estaba encendido, se vuelve a guardar (el navegador pudo cambiar la
    suscripcion, o entro otra cuenta en el mismo telefono). Sin preguntar nada. */
export async function sincronizar() {
  try {
    if (enElApk() || !soportaPush() || arriba().Notification.permission !== "granted") return;
    if (!(await leerConfig()).disponible) return;
    const sub = await suscripcionActual();
    if (sub) await guardar(sub);
  } catch { /* sin conexion: la proxima vez */ }
}

/** Al tocar una notificacion con la app abierta, el service worker avisa con la seccion. */
export function alTocar(abrir) {
  if (enElApk() || !soportaPush() || arriba() !== window) return;
  navigator.serviceWorker.addEventListener("message", (e) => {
    if (e.data?.tipo === "push-abrir" && typeof e.data.url === "string") abrir(e.data.url);
  });
  navigator.serviceWorker.startMessages?.();   // con addEventListener, algunos navegadores esperan esto
}

/** En la app de inicio (donde iOS deja), una vez: la pastilla «Activar notificaciones». */
export async function ofrecer() {
  if (!yaEnInicio() || enElApk()) return;
  try {
    if (Date.now() - Number(localStorage.getItem(OCULTO) || 0) < PAUSA) return;
  } catch { return; }
  if ((await situacion()) !== "apagado") return;
  const caja = document.createElement("div");
  caja.className = "ai-pastilla";
  caja.innerHTML = '<button type="button" class="ai-abrir"><img src="/iconos/jarvis-180.png" alt="" width="22" height="22">Activar notificaciones</button><button type="button" class="ai-cerrar" aria-label="No mostrar">×</button>';
  const cerrar = () => { try { localStorage.setItem(OCULTO, String(Date.now())); } catch { /* nada */ } caja.remove(); };
  caja.querySelector(".ai-abrir").addEventListener("click", () => {
    activar().then(cerrar, (error) => {
      caja.querySelector(".ai-abrir").textContent = error?.code === "SIN_PERMISO"
        ? "Sin permiso: actívalas en Ajustes del iPhone" : "No se pudieron activar";
      setTimeout(cerrar, 4000);
    });
  });
  caja.querySelector(".ai-cerrar").addEventListener("click", cerrar);
  document.body.appendChild(caja);
}

const TEXTOS = {
  "agregar-a-inicio": "En iPhone y iPad las notificaciones solo llegan a Jarvis agregado a la pantalla de inicio (iOS 16.4 o más nuevo). Agrégalo, ábrelo desde ahí y vuelve aquí para activarlas.",
  "no-soportado": esIOS()
    ? "Para recibir notificaciones, actualiza el iPhone o iPad a iOS 16.4 o más nuevo."
    : "Este navegador no puede recibir notificaciones de Jarvis. Prueba con Chrome, Edge, Firefox o Safari.",
  bloqueado: esIOS()
    ? "Bloqueaste las notificaciones de Jarvis. Actívalas en Ajustes del iPhone > Notificaciones > Jarvis."
    : "Bloqueaste las notificaciones de Jarvis en este navegador. Actívalas en el candado junto a la dirección y vuelve a abrir Jarvis.",
  apagado: "Notificaciones en este dispositivo: apagadas. Al encenderlas te llegan los chats de WhatsApp que cumplan tus reglas, tu resumen «Al día» y tus recordatorios. Al tocar una, se abre donde corresponde.",
  encendido: "Notificaciones en este dispositivo: encendidas.",
};

/** El bloque de Integraciones (y de Ajustes): que pasa aqui con las notificaciones y el boton
    para encenderlas, y «Agregar a inicio» si se puede. Vacio en el APK y sin claves en el servidor
    (salvo «Agregar a inicio»). */
export function bloque() {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono push-web";
  caja.hidden = true;   // hasta saber que hay algo que ofrecer
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  acciones.style.marginTop = "10px";
  caja.append(texto, acciones);

  function boton(nombre, alTocar, clase = "", volverAMirar = true) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `boton-mini ${clase}`.trim();
    b.textContent = nombre;
    // Sin await antes de alTocar: activar() pide el permiso en el mismo toque (iOS).
    b.addEventListener("click", () => {
      b.disabled = true;
      Promise.resolve().then(() => alTocar()).catch((error) => {
        texto.textContent = error?.code === "SIN_PERMISO" ? TEXTOS.bloqueado : (error?.message || "No se pudo.");
        texto.classList.add("mal");
      }).finally(() => { b.disabled = false; if (volverAMirar) setTimeout(refrescar, 50); });
    });
    acciones.appendChild(b);
    return b;
  }

  async function refrescar() {
    const s = await situacion().catch(() => "sin-servidor");
    acciones.innerHTML = "";
    texto.classList.remove("mal");
    const conAgregar = sePuedeAgregar();
    caja.hidden = (s === "apk" || s === "sin-servidor") && !conAgregar;
    texto.textContent = TEXTOS[s] || (conAgregar ? "Agrega Jarvis a tu pantalla de inicio: se abre como una app, a pantalla completa." : "");
    if (s === "apagado") {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "boton-mini";
      b.textContent = "Activar notificaciones";
      // El permiso se pide aqui mismo, dentro del toque (iOS no lo deja de otra forma).
      b.addEventListener("click", () => {
        b.disabled = true;
        activar().then(refrescar, (error) => {
          b.disabled = false;
          texto.textContent = error?.code === "SIN_PERMISO" ? TEXTOS.bloqueado : (error?.message || "No se pudieron activar.");
          texto.classList.add("mal");
        });
      });
      acciones.appendChild(b);
    }
    if (s === "encendido") {
      const probarlo = boton("Probar", async () => {
        const n = await probar();
        probarlo.textContent = n ? "Enviada: mira tus notificaciones" : "No salió: apaga y vuelve a activarlas";
      }, "", false);
      boton("Apagar notificaciones", desactivar, "peligro");
    }
    if (conAgregar) boton("Agregar a inicio", explicarAgregarAInicio);
  }
  refrescar();
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && caja.isConnected) refrescar(); });
  return caja;
}
