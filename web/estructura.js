/* La estructura comun de Jarvis (/). Cada vista vive en un marco que se crea la primera
   vez y queda vivo (cambiar de app es instantaneo y WhatsApp no se reconecta). Las apps
   le cuentan que tienen abierto (postMessage "contexto") y Jarvis lo recibe con cada
   pregunta. Ver docs/superpowers/specs/2026-11-23-estructura-unica-design.md. */

import { alTocarUnAviso } from "/notificaciones.js";
import { enElApk, explicar as explicarAgregarAInicio, ofrecer as ofrecerAgregarAInicio, sePuedeAgregar } from "/agregar-inicio.js";
import * as push from "/push.js";
import { elegir } from "/dialogo.js";
import { iniciar as iniciarUbicacion } from "/ubicacion.js";
import { reportarVersion } from "/app-movil.js";
import * as cajon from "/cajon.js";
import { iniciar as iniciarTeclado } from "/teclado.js";
import { cerrarDialogo } from "/atras.js";

const $ = (id) => document.getElementById(id);
const esCelular = () => matchMedia("(max-width: 900px)").matches;

const VISTAS = [
  { id: "jarvis", nombre: "Jarvis", src: () => `/asistente${location.search}`, icono: '<span class="mini-orbe"></span>' },
  { id: "whatsapp", nombre: "WhatsApp", src: () => "/apps/whatsapp" + (estado.chatPedido ? `?chat=${encodeURIComponent(estado.chatPedido)}` : ""),
    icono: '<svg viewBox="0 0 24 24"><path d="M12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm0 18.2a8.2 8.2 0 0 1-4.2-1.2l-.3-.2-3 .8.8-2.9-.2-.3A8.2 8.2 0 1 1 12 20.2zm4.5-6.1c-.2-.1-1.5-.7-1.7-.8-.2-.1-.4-.1-.6.1l-.8 1c-.1.2-.3.2-.5.1a6.7 6.7 0 0 1-3.3-2.9c-.3-.4.2-.4.7-1.4.1-.2 0-.3 0-.4l-.8-1.8c-.2-.5-.4-.4-.6-.4h-.5c-.2 0-.4.1-.6.3-.2.2-.8.8-.8 2s.8 2.3.9 2.5c.1.2 1.6 2.5 4 3.5 1.5.6 2.1.7 2.8.6.5-.1 1.5-.6 1.7-1.2.2-.6.2-1.1.2-1.2-.1-.1-.3-.2-.5-.3z"/></svg>' },
  { id: "correo", nombre: "Correo", src: () => "/apps/correo",
    icono: '<svg viewBox="0 0 24 24"><path d="M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z"/></svg>' },
  { id: "calendario", nombre: "Calendario", src: () => "/apps/calendario",
    icono: '<svg viewBox="0 0 24 24"><path d="M19 4h-1V2h-2v2H8V2H6v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2zm0 16H5V10h14v10zM7 12h5v5H7z"/></svg>' },
  // En el celular, que va en la barra de abajo y que en el menu «Más» lo elige cada persona
  // (cajon.js, backend/barra.py). En la computadora la barra de la izquierda las lleva todas.
  // Al día: el resumen que Jarvis arma solo cada mañana (Jarvis pasivo, al_dia.py).
  { id: "aldia", nombre: "Al día", src: () => "/apps/al-dia",
    icono: '<svg viewBox="0 0 24 24"><path d="M6.76 4.84 4.96 3.05 3.55 4.46l1.79 1.79 1.42-1.41zM4 10.5H1v2h3v-2zm9-9.95h-2V3.5h2V.55zm7.45 3.91-1.41-1.41-1.79 1.79 1.41 1.41 1.79-1.79zm-3.21 13.7 1.79 1.8 1.41-1.41-1.8-1.79-1.4 1.4zM20 10.5v2h3v-2h-3zm-8-5c-3.31 0-6 2.69-6 6s2.69 6 6 6 6-2.69 6-6-2.69-6-6-6zm-1 16.95h2V19.5h-2v2.95zm-7.45-3.91 1.41 1.41 1.79-1.8-1.41-1.41-1.79 1.8z"/></svg>' },
  { id: "meet", nombre: "Meet", src: () => "/apps/meet",
    icono: '<svg viewBox="0 0 24 24"><path d="M17 10.5V7a1 1 0 0 0-1-1H4a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-3.5l4 4v-11l-4 4zM14 13h-3v3H9v-3H6v-2h3V8h2v3h3v2z"/></svg>' },
  { id: "tareas", nombre: "Tareas", src: () => "/apps/tareas",
    icono: '<svg viewBox="0 0 24 24"><path d="M22 5.18 10.59 16.6l-4.24-4.24 1.41-1.41 2.83 2.83 10-10L22 5.18zM19.79 10.22A8 8 0 1 1 13.5 4.15l1.56-1.56A10 10 0 1 0 21.4 8.6l-1.61 1.62z"/></svg>' },
  { id: "drive", nombre: "Drive", src: () => "/apps/drive", icono: '<svg viewBox="0 0 24 24"><path d="M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8l-2-2z"/></svg>' },
  { id: "reuniones", nombre: "Reuniones", src: () => "/apps/reuniones",
    icono: '<svg viewBox="0 0 24 24"><path d="M17 10.5V7a1 1 0 0 0-1-1H4a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-3.5l4 4v-11l-4 4z"/></svg>' },
  // Jarvis pasivo, fase 2 (recordatorios.py): lo que pidio que le recuerden y los automaticos.
  { id: "recordatorios", nombre: "Recordatorios", src: () => "/apps/recordatorios",
    icono: '<svg viewBox="0 0 24 24"><path d="M12 22a2 2 0 0 0 2-2h-4a2 2 0 0 0 2 2zm6-6V11c0-3.07-1.64-5.64-4.5-6.32V4a1.5 1.5 0 0 0-3 0v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2zm-3-3.5h-2.25V15h-1.5v-2.5H9V11h2.25V8.5h1.5V11H15v1.5z"/></svg>' },
];

// Lo que puede ir en la barra de abajo del celular o en el menu «Más», en el orden por defecto
// (el mismo de ELEMENTOS en backend/barra.py). Jarvis y «Más» son fijos.
const ORDEN_ELEMENTOS = ["whatsapp", "correo", "calendario", "reuniones", "aldia", "recordatorios", "tareas", "meet", "drive", "avisos", "ajustes"];
const BARRA_POR_DEFECTO = ["whatsapp", "correo", "calendario"];
const ICONO_AVISOS = '<svg viewBox="0 0 24 24"><path d="M12 22c1.1 0 2-.9 2-2h-4a2 2 0 0 0 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4a1.5 1.5 0 0 0-3 0v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z"/></svg>';
const ICONO_AJUSTES = '<svg viewBox="0 0 24 24"><path d="M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58a.49.49 0 0 0 .12-.61l-1.92-3.32a.49.49 0 0 0-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54a.484.484 0 0 0-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96a.49.49 0 0 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58a.49.49 0 0 0-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32c.12-.22.07-.47-.12-.61l-2.01-1.58zM12 15.6a3.6 3.6 0 1 1 0-7.2 3.6 3.6 0 0 1 0 7.2z"/></svg>';

const estado = {
  vista: null, marcos: new Map(), contextos: new Map(), ultimaApp: null, chatPedido: null,
  contextoQuitado: false, rol: "usuario", esAdminOrg: false, esSuperadmin: false, nombre: "Jarvis",
};

// ---------------------------------------------------------------- barra y vistas

function pintarRiel() {
  const caja = $("riel-apps");
  for (const v of VISTAS) {
    const b = botonDelRiel(v.id, v.nombre, v.icono);
    b.dataset.vista = v.id;
    if (v.id === "calendario") b.insertAdjacentHTML("beforeend", '<span class="proximo" hidden></span>');
    b.addEventListener("click", () => {
      if (cajon.clicBloqueado()) return;
      cerrarPanelesDeJarvis();
      ir(v.id);
    });
    caja.appendChild(b);
  }
  // Solo en el celular, si la persona los pone en la barra (en la computadora estan abajo a la izquierda).
  const avisos = botonDelRiel("avisos", "Avisos", ICONO_AVISOS);
  avisos.addEventListener("click", () => { if (!cajon.clicBloqueado()) abrirAvisos(avisos); });
  const ajustes = botonDelRiel("ajustes", "Ajustes", ICONO_AJUSTES);
  ajustes.addEventListener("click", () => { if (!cajon.clicBloqueado()) cajon.abrir({ pagina: "ajustes", soloAjustes: true, boton: ajustes }); });
  for (const b of [avisos, ajustes]) { b.classList.add("solo-celular"); caja.appendChild(b); }
}

function botonDelRiel(id, nombre, icono) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "riel-boton";
  b.dataset.elemento = id;
  b.setAttribute("aria-label", nombre);
  b.innerHTML = `<span class="riel-icono">${icono}<span class="globo" hidden></span></span><span class="riel-texto">${nombre}</span>`;
  return b;
}

/** Lo que va en el menu «Más» (cajon.js): las vistas, Avisos y Ajustes. */
function elementosDelMenu() {
  return ORDEN_ELEMENTOS.map((id) => {
    if (id === "avisos") return { id, nombre: "Avisos", icono: ICONO_AVISOS, abrir: () => { cajon.cerrar(); abrirAvisos($("btn-mas")); } };
    if (id === "ajustes") return { id, nombre: "Ajustes", icono: ICONO_AJUSTES, abrir: () => cajon.irAAjustes() };
    const v = VISTAS.find((x) => x.id === id);
    return { id, nombre: v.nombre, icono: v.icono, abrir: () => { if (estado.vista === id) cajon.cerrar(); else ir(id); } };
  });
}

/** Tocar la barra saca de los paneles de la vista de Jarvis (Integraciones, Avisos...):
    si no, tocar la bolita de Jarvis con un panel abierto no hacia nada. La mesa se queda. */
function cerrarPanelesDeJarvis() {
  estado.marcos.get("jarvis")?.contentWindow?.postMessage({ tipo: "cerrar-paneles" }, location.origin);
}

function vistaDeLaDireccion() {
  const pedido = location.hash.replace("#", "");
  return VISTAS.some((v) => v.id === pedido) ? pedido : "jarvis";
}

function ir(id, { empujar = true } = {}) {
  const vista = VISTAS.find((v) => v.id === id) || VISTAS[0];
  if (estado.vista === vista.id) { if (empujar) cerrarMenus(); return; }
  estado.vista = vista.id;
  if (!estado.marcos.has(vista.id)) {
    const marco = document.createElement("iframe");
    marco.src = vista.src();
    marco.title = vista.nombre;
    marco.allow = "microphone; camera; autoplay; clipboard-read; clipboard-write; fullscreen; screen-wake-lock";
    $("vistas").appendChild(marco);
    estado.marcos.set(vista.id, marco);
    if (vista.id === "jarvis" && location.search) history.replaceState(null, "", "/" + location.hash);
  }
  // Escondidos con visibility y no con display: asi conservan su tamaño y las apps
  // precargadas no creen que estan en un celular.
  for (const [clave, marco] of estado.marcos) marco.classList.toggle("oculta", clave !== vista.id);
  document.querySelectorAll(".riel-boton[data-vista]").forEach((b) => {
    const activa = b.dataset.vista === vista.id;
    b.classList.toggle("activa", activa);
    if (activa) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  cajon.refrescarActivo();   // en el celular, «Más» se resalta si la vista esta dentro del menu
  document.title = vista.id === "jarvis" ? estado.nombre : `${vista.nombre} · ${estado.nombre}`;
  if (empujar) {
    const hash = vista.id === "jarvis" ? "" : `#${vista.id}`;
    // Desde el menu «Más»: su entrada del historial pasa a ser la de la vista (asi «atras»
    // vuelve a la vista anterior y no a un menu ya cerrado).
    if (history.state?.capa === "cajon") history.replaceState(null, "", "/" + hash);
    else if (location.hash !== hash) history.pushState(null, "", "/" + hash);
  }
  if (vista.id !== "jarvis") estado.ultimaApp = vista.id;
  else mandarContextoAlAsistente();
  pintarChip();
  cerrarMenus();
}
window.addEventListener("popstate", () => ir(vistaDeLaDireccion(), { empujar: false }));

/** Lo que Jarvis entrega por su cuenta (entrega.py: el resumen «Al día»...) se ve en Al día. */
function abrirDeJarvis() {
  ir("aldia");
  estado.marcos.get("aldia")?.contentWindow?.postMessage({ tipo: "refrescar" }, location.origin);
}

/** Una entrega de Jarvis con enlace a un panel (p. ej. «Hay una actualización para tu reloj» →
    «/#integraciones», reloj_version.py) abre ese panel; las demás, Al día. */
function abrirEntrega(enlace) {
  if (enlace === "/#integraciones") abrirPanel("integraciones");
  else abrirDeJarvis();
}

/** Tocada en el teléfono (APK): solo llega el id; el enlace está en su aviso de la campanita. */
async function abrirEntregaPorId(id) {
  try {
    const { avisos } = await (await fetch("/api/avisos")).json();
    abrirEntrega((avisos || []).find((a) => a.id === id)?.hilo);
  } catch {
    abrirDeJarvis();
  }
}

/** Manda un mensaje a la vista: si su marco recien se crea, espera a que cargue (si no, se pierde). */
function mandarALaVista(id, mensaje) {
  const marco = estado.marcos.get(id);
  const mandar = () => marco.contentWindow?.postMessage(mensaje, location.origin);
  if (marco.contentDocument?.readyState === "complete" && marco.contentWindow?.location.href !== "about:blank") setTimeout(mandar, 50);
  else marco.addEventListener("load", () => setTimeout(mandar, 400), { once: true });
}

/** Una notificacion tocada (APK o Web Push) que no es de las de Jarvis («jv…»). El servidor dice que
    hacer (avisos.al_tocar): Jarvis escuchando y sabiendo de que aviso se habla, o abrir la vista.
    `siFalla`: lo que se abre si no se pudo preguntar. `accion`: el botón de la notificación (APK v17):
    la clave de una de sus acciones, o "responder". */
async function tocarAviso(id, siFalla, accion = null) {
  let a;
  try {
    const r = await fetch(`/api/avisos/${encodeURIComponent(id)}/al-tocar`);
    if (!r.ok) throw new Error(`aviso ${r.status}`);
    a = await r.json();
  } catch { siFalla(); return; }
  if (accion && a.contexto) { atenderAviso(id, a, accion); return; }
  if (a.hacer === "lista") {   // una notificación que junta varios (avisos_juntos.py)
    if (!estado.vista) ir("jarvis");
    abrirAvisos($(esCelular() ? "btn-mas" : "btn-avisos"), a.avisos);
    return;
  }
  if (a.hacer === "voz") { hablarDelAviso(id, a); return; }
  if (a.tipo === "reunion") ir("calendario");
  else if (a.tipo === "sistema" && a.app !== "reuniones") abrirPanel("integraciones");   // «Reconecta tu…»
  else if (a.tipo === "sala" && a.asunto.startsWith(`${location.origin}/`)) location.assign(a.asunto);
  else if (a.app === "reuniones") {
    try { sessionStorage.setItem("jarvis-reunion-abrir", a.hilo); } catch { /* sin storage */ }
    ir("reuniones");
    mandarALaVista("reuniones", { tipo: "abrir", id: a.hilo });
  } else if (a.app === "whatsapp") abrirChatDeWhatsApp(a.hilo);
  else { ir("correo"); if (a.hilo) mandarALaVista("correo", { tipo: "abrir", id: a.hilo }); }
}

/** Un botón de un aviso (en la notificación o en la campanita); `a` es lo que dice avisos.al_tocar.
    «Responder» le habla a Jarvis: su chat, sabiendo de qué aviso, listo para escribirle. Una acción es una
    orden para él, y «preparar» abre el correo o el chat con la respuesta escrita: la persona la revisa y
    toca Enviar. Aquí no se le manda nada a nadie. */
function atenderAviso(id, a, accion) {
  if (accion === "preparar" && a.borrador && a.hilo) {
    const vista = a.app === "whatsapp" ? "whatsapp" : "correo";
    ir(vista);
    mandarALaVista(vista, { tipo: "abrir", id: a.hilo, borrador: a.borrador });
    return;
  }
  const orden = a.acciones?.find((x) => x.clave === accion)?.orden
    || (accion === "detalle" ? "Cuéntame más de esto: lo que falta por saber y en qué va." : "");   // el botón de antes del 2026-12-31
  estado.contextos.set("aviso", { texto: a.contexto, corto: a.corto });
  estado.ultimaApp = "aviso";
  estado.contextoQuitado = false;
  ir("jarvis");
  pintarChip();
  mandarALaVista("jarvis", { tipo: "seguir-aviso", texto: a.contexto, corto: a.corto, orden, aviso: { id, texto: a.texto } });
}

/** Jarvis a la vista, con la etiqueta «Sobre: chat con Ana» y ya escuchando. El aviso queda como lo
    ultimo que la persona tenia abierto: al entrar a otra app se reemplaza solo. */
function hablarDelAviso(id, { contexto: texto, corto, texto: dicho }) {
  estado.contextos.set("aviso", { texto, corto });
  estado.ultimaApp = "aviso";
  estado.contextoQuitado = false;
  ir("jarvis");
  pintarChip();
  const ctx = estado.contextos.get("aviso");
  mandarALaVista("jarvis", { tipo: "hablar", texto: ctx.texto, corto: ctx.corto, aviso: { id, texto: dicho } });
}

/** Abre un chat de WhatsApp (o solo la vista, sin jid). Si el marco aun no existe, el chat
    va en su direccion (?chat=): un postMessage a un marco que recien carga se pierde. */
function abrirChatDeWhatsApp(jid) {
  const yaEstaba = estado.marcos.has("whatsapp");
  estado.chatPedido = jid || null;
  ir("whatsapp");
  estado.chatPedido = null;
  if (jid && yaEstaba) estado.marcos.get("whatsapp").contentWindow?.postMessage({ tipo: "abrir", id: jid }, location.origin);
}

// ---------------------------------------------------------------- mensajes de las apps

function contextoActual() {
  if (estado.contextoQuitado) return null;
  const app = estado.vista === "jarvis" ? estado.ultimaApp : estado.vista;
  return app ? estado.contextos.get(app) || null : null;
}

window.addEventListener("message", (e) => {
  if (e.origin !== location.origin || !e.data || typeof e.data !== "object") return;
  const origen = [...estado.marcos].find(([, marco]) => marco.contentWindow === e.source)?.[0];
  if (!origen) return;
  if (e.data.tipo === "contexto") {
    if (e.data.texto) estado.contextos.set(origen, { texto: String(e.data.texto).slice(0, 600), corto: String(e.data.corto || e.data.texto).slice(0, 80) });
    else estado.contextos.delete(origen);
    estado.contextoQuitado = false;
    pintarChip();
  } else if (e.data.tipo === "herramientas-usadas") {
    refrescarApps();
  } else if (e.data.tipo === "contadores") {   // p. ej. se leyo un correo: el globo cambia ya
    clearTimeout(estado.relojContadores);
    estado.relojContadores = setTimeout(cargarResumen, 300);
  } else if (e.data.tipo === "ir") {
    ir(String(e.data.vista));
    // Con id (p. ej. la campanita abre una reunión): si la vista ya estaba cargada le
    // llega "abrir"; si recién se crea, lo lee de sessionStorage al arrancar.
    if (e.data.id) estado.marcos.get(String(e.data.vista))?.contentWindow?.postMessage({ tipo: "abrir", id: String(e.data.id) }, location.origin);
  }
});

function refrescarApps() {
  for (const [clave, marco] of estado.marcos) {
    if (clave !== "jarvis") marco.contentWindow?.postMessage({ tipo: "refrescar" }, location.origin);
  }
  setTimeout(cargarResumen, 1500);
}

function mandarContextoAlAsistente() {
  const marco = estado.marcos.get("jarvis");
  const ctx = contextoActual();
  marco?.contentWindow?.postMessage({ tipo: "contexto", texto: ctx?.texto || "", corto: ctx?.corto || "" }, location.origin);
}

function pintarChip() {
  const ctx = contextoActual();
  $("chip").hidden = !ctx;
  if (ctx) $("chip-texto").textContent = `Sobre: ${ctx.corto}`;
}
$("chip-quitar").addEventListener("click", () => { estado.contextoQuitado = true; pintarChip(); mandarContextoAlAsistente(); });

// ---------------------------------------------------------------- contadores

async function cargarResumen() {
  try {
    const r = await (await fetch("/api/apps/resumen")).json();
    globo("whatsapp", r.whatsapp);
    globo("correo", r.correo);
    const proximo = document.querySelector('.riel-boton[data-vista="calendario"] .proximo');
    if (r.calendario) {
      const hora = new Date(r.calendario.inicio).toLocaleTimeString("es", { hour: "numeric", minute: "2-digit" });
      proximo.textContent = hora;
      proximo.title = `${r.calendario.titulo} · ${hora}`;
      proximo.hidden = false;
    } else proximo.hidden = true;
  } catch { /* sin red: en el proximo minuto */ }
}
// Reuniones: globo con cuántas está grabando el bot ahora (las agendadas no cuentan).
async function cargarReunionesEnCurso() {
  try {
    const r = await fetch("/api/reuniones/en-curso");
    if (!r.ok) return;
    const { reuniones = [] } = await r.json();
    globo("reuniones", reuniones.filter((x) => x.estado === "grabando").length);
    const b = document.querySelector('.riel-boton[data-vista="reuniones"]');
    if (b) b.title = reuniones.some((x) => x.estado === "grabando") ? "Reuniones · el bot está grabando" : "Reuniones";
  } catch { /* sin red: en la próxima vuelta */ }
}

/** En la barra, en su cuadrito del menu y, si esta en el menu, sumado en «Más» (cajon.js). */
function globo(vista, n) {
  cajon.contador(vista, n);
}

async function cargarAvisos() {
  try {
    const { no_vistos, ultimo } = await (await fetch("/api/avisos/contador")).json();
    if (ultimo !== estado.ultimoAviso && estado.marcos.has("jarvis")) {   // que aparezca en el chat aunque ya esté abierto
      estado.ultimoAviso = ultimo;
      mandarALaVista("jarvis", { tipo: "avisos-nuevos" });
    }
    $("globo-avisos").hidden = !no_vistos;   // la campanita de la computadora
    $("globo-avisos").textContent = no_vistos > 9 ? "9+" : String(no_vistos);
    cajon.contador("avisos", no_vistos);
  } catch { /* idem */ }
}

// ---------------------------------------------------------------- menus

// El boton que abrio el menu: al cerrarlo vuelve el foco ahi (si el foco estaba en el menu).
let abrioElMenu = null;

function cerrarMenus() {
  const habiaCajon = cajon.cerrar();
  const habiaMenu = !$("velo").hidden;
  const focoEnMenu = $("menu-avisos").contains(document.activeElement);
  $("menu-avisos").hidden = true;
  $("velo").hidden = true;
  if (habiaMenu) abrioElMenu?.setAttribute("aria-expanded", "false");
  $("btn-avisos").setAttribute("aria-expanded", "false");
  if (habiaMenu && focoEnMenu && abrioElMenu?.isConnected) abrioElMenu.focus({ preventScroll: true });
  abrioElMenu = null;
  return habiaMenu || habiaCajon;
}
$("velo").addEventListener("click", cerrarMenus);

function mostrarMenu(menu, boton) {
  boton.setAttribute("aria-expanded", "true");
  abrioElMenu = boton;
  menu.hidden = false;
  $("velo").hidden = false;
  ubicarMenu(menu, boton);
}

/** Flechas arriba/abajo recorren los botones del menu abierto; Inicio/Fin, al primero y al ultimo. */
function moverEnElMenu(e) {
  const menu = [$("menu-avisos")].find((m) => !m.hidden);
  if (!menu || !["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
  const botones = [...menu.querySelectorAll("button:not(:disabled)")];
  if (!botones.length) return;
  e.preventDefault();
  const i = botones.indexOf(document.activeElement);
  const siguiente = e.key === "Home" ? 0 : e.key === "End" ? botones.length - 1
    : e.key === "ArrowDown" ? (i + 1) % botones.length : (i - 1 + botones.length) % botones.length;
  botones[siguiente].focus();
}

function ubicarMenu(menu, boton) {
  if (esCelular()) return;
  const r = boton.getBoundingClientRect();
  menu.style.left = `${r.right + 10}px`;
  menu.style.top = "auto";
  menu.style.bottom = `${Math.max(12, innerHeight - r.bottom)}px`;
}

const ICONOS_AJUSTES = {
  notificaciones: '<path d="M12 22c1.1 0 2-.9 2-2h-4a2 2 0 0 0 2 2zm6-6v-5c0-3.07-1.64-5.64-4.5-6.32V4a1.5 1.5 0 0 0-3 0v.68C7.63 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2z"/>',
  inicio: '<path d="M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zm0 2v14h14V5zm6 3h2v3h3v2h-3v3h-2v-3H8v-2h3z"/>',
  integraciones: '<path d="M20.5 11H19V7c0-1.1-.9-2-2-2h-4V3.5a2.5 2.5 0 0 0-5 0V5H4c-1.1 0-1.99.9-1.99 2v3.8H3.5c1.49 0 2.7 1.21 2.7 2.7s-1.21 2.7-2.7 2.7H2V20c0 1.1.9 2 2 2h3.8v-1.5c0-1.49 1.21-2.7 2.7-2.7s2.7 1.21 2.7 2.7V22H17c1.1 0 2-.9 2-2v-4h1.5a2.5 2.5 0 0 0 0-5z"/>',
  consumo: '<path d="M5 9.2h3V19H5zM10.6 5h2.8v14h-2.8zm5.6 8H19v6h-2.8z"/>',
  fuentes: '<path d="M12 3C7.58 3 4 4.79 4 7v10c0 2.21 3.59 4 8 4s8-1.79 8-4V7c0-2.21-3.58-4-8-4zm0 2c3.87 0 6 1.5 6 2s-2.13 2-6 2-6-1.5-6-2 2.13-2 6-2zm6 12c0 .5-2.13 2-6 2s-6-1.5-6-2v-2.23c1.61.78 3.72 1.23 6 1.23s4.39-.45 6-1.23V17zm0-4.55c-1.3.95-3.58 1.55-6 1.55s-4.7-.6-6-1.55V9.64c1.47.83 3.61 1.36 6 1.36s4.53-.53 6-1.36v2.81z"/>',
  organizacion: '<path d="M12 7V3H2v18h20V7H12zM6 19H4v-2h2v2zm0-4H4v-2h2v2zm0-4H4V9h2v2zm0-4H4V5h2v2zm4 12H8v-2h2v2zm0-4H8v-2h2v2zm0-4H8V9h2v2zm0-4H8V5h2v2zm10 12h-8v-2h2v-2h-2v-2h2v-2h-2V9h8v10zm-2-8h-2v2h2v-2zm0 4h-2v2h2v-2z"/>',
  cuentas: '<path d="M12 1 3 5v6c0 5.55 3.84 10.74 9 12 5.16-1.26 9-6.45 9-12V5l-9-4zm0 6a3 3 0 1 1 0 6 3 3 0 0 1 0-6zm0 13.2c-2.2-.7-4.05-2.25-5.1-4.2.03-1.7 3.4-2.6 5.1-2.6s5.07.9 5.1 2.6c-1.05 1.95-2.9 3.5-5.1 4.2z"/>',
  asistente: '<path d="M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm0 2c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z"/>',
  dispositivos: '<path d="M20 12c0-2.54-1.19-4.81-3.04-6.27L16 0H8l-.95 5.73C5.19 7.19 4 9.45 4 12s1.19 4.81 3.05 6.27L8 24h8l.96-5.73C18.81 16.81 20 14.54 20 12zM6 12c0-3.31 2.69-6 6-6s6 2.69 6 6-2.69 6-6 6-6-2.69-6-6z"/>',
  memoria: '<path d="M15 9H9v6h6V9zm-2 4h-2v-2h2v2zm8-2V9h-2V7c0-1.1-.9-2-2-2h-2V3h-2v2h-2V3H9v2H7c-1.1 0-2 .9-2 2v2H3v2h2v2H3v2h2v2c0 1.1.9 2 2 2h2v2h2v-2h2v2h2v-2h2c1.1 0 2-.9 2-2v-2h2v-2h-2v-2h2zm-4 6H7V7h10v10z"/>',
  reiniciar: '<path d="M17.65 6.35A7.958 7.958 0 0 0 12 4c-4.42 0-7.99 3.58-7.99 8s3.57 8 7.99 8c3.73 0 6.84-2.55 7.73-6h-2.08A5.99 5.99 0 0 1 12 18c-3.31 0-6-2.69-6-6s2.69-6 6-6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z"/>',
};

/** La pagina «Ajustes» del menu de cuadritos: lo de cada persona y, para el admin, lo de
    administracion (los mismos permisos que antes tenia la lista). */
function cuadritosDeAjustes() {
  const icono = (clave) => `<svg viewBox="0 0 24 24">${ICONOS_AJUSTES[clave]}</svg>`;
  const item = (clave, nombre, extra = {}) => ({ id: clave, nombre, icono: icono(clave), abrir: () => abrirPanel(clave), ...extra });
  const admin = estado.rol === "admin";
  // Integraciones es de cada persona (ahi tambien se vinculan el reloj y los lentes);
  // lo de abajo, solo del super admin.
  const items = [item("integraciones", "Integraciones")];
  if (sePuedeAgregar()) {   // en el navegador del telefono (o una computadora que la deja instalar)
    items.push(item("inicio", "Agregar a inicio", { abrir: () => { cerrarMenus(); explicarAgregarAInicio(); } }));
  }
  if (!enElApk() && push.disponible()) {   // Web Push (push.js); en el APK van las nativas, en Integraciones
    items.push(item("notificaciones", "Notificaciones", { abrir: () => { cerrarMenus(); elegir(push.bloque(), { si: "Cerrar" }); } }));
  }
  // Cuentas: solo los superadmins de JARVIS_SUPERADMINS (el servidor igual da 403 a los demas).
  if (admin || estado.esSuperadmin) items.push("Administración");
  if (estado.esSuperadmin) items.push(item("cuentas", "Cuentas"));
  if (admin) {
    items.push(item("consumo", "Consumo"), item("fuentes", "Fuentes"));
    if (estado.esAdminOrg) items.push(item("organizacion", "Organización"));
    items.push(item("asistente", "Asistente"), item("memoria", "Memoria"), item("reiniciar", "Reiniciar conversación", { peligro: true }));
  }
  return items;
}

function abrirPanel(clave) {
  ir("jarvis");     // primero ir: reemplaza la entrada del menu en el historial (ver ir())
  cerrarMenus();
  const marco = estado.marcos.get("jarvis");
  const mandar = () => marco.contentWindow?.postMessage({ tipo: "abrir-panel", panel: clave }, location.origin);
  if (marco.contentDocument?.readyState === "complete") setTimeout(mandar, 50);
  else marco.addEventListener("load", () => setTimeout(mandar, 400), { once: true });
}

/** Debajo de un correo o un chat avisado: lo que Jarvis puede hacer con él (backend/avisos_texto.py),
    «Responder» (a Jarvis) y 👍/👎, que guía qué se avisa la próxima vez. */
function ponerAcciones(a, valorar) {
  const fila = document.createElement("div");
  fila.className = "aviso-respuestas";
  fila.setAttribute("role", "group");
  fila.setAttribute("aria-label", "Qué hacer con este aviso");
  if (a.acciones?.length) for (const accion of [...a.acciones, { clave: "responder", texto: "Responder" }]) fila.appendChild(botonDeAccion(a, accion));
  if (valorar) fila.appendChild(pulgares(a));
  return fila;
}

function botonDeAccion(a, { clave, texto }) {
  const boton = document.createElement("button");
  boton.type = "button";
  boton.dataset.clave = clave;
  boton.textContent = texto;
  boton.addEventListener("click", () => {
    cerrarMenus();
    fetch(`/api/avisos/${a.id}/visto`, { method: "POST" }).then(cargarAvisos, () => {});
    tocarAviso(a.id, () => (a.app === "whatsapp" ? abrirChatDeWhatsApp(a.hilo) : ir("correo")), clave);
  });
  return boton;
}

/** Lo que salió junto con otros se ve ya con su resumen de una línea; Jarvis escribe su texto completo ahora
    (la primera vez que se abre la lista) y entra en su sitio, con «Prepara la respuesta» si la hay. */
async function completarAviso(a, texto, fila) {
  texto.classList.add("aviso-escribiendo");
  try {
    const r = await fetch(`/api/avisos/${a.id}/completar`, { method: "POST" });
    if (!r.ok) return;
    const nuevo = await r.json();
    if (!nuevo.ayuda?.texto) return;
    Object.assign(a, nuevo);
    texto.textContent = nuevo.ayuda.texto;
    texto.classList.add("aviso-contado");
    for (const accion of nuevo.acciones.filter((x) => !fila.querySelector(`[data-clave="${x.clave}"]`))) fila.prepend(botonDeAccion(a, accion));
  } catch { /* sin red: se queda con el resumen de una línea */
  } finally { texto.classList.remove("aviso-escribiendo"); }
}

function pulgares(a) {
  const caja = document.createElement("span");
  caja.className = "aviso-pulgares";
  const pintar = () => caja.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.voto) === a.voto)));
  for (const [voto, dibujo, nombre] of [[1, "👍", "Me sirvió: avísame de cosas así"], [-1, "👎", "No me importaba: menos avisos así"]]) {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.dataset.voto = voto;
    boton.textContent = dibujo;
    boton.setAttribute("aria-label", nombre);
    boton.title = nombre;
    boton.addEventListener("click", async () => {
      const antes = a.voto;
      a.voto = antes === voto ? 0 : voto;   // tocarlo otra vez lo quita
      pintar();
      const r = await fetch(`/api/avisos/${a.id}/voto`, { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ voto: a.voto }) }).catch(() => null);
      if (!r?.ok) { a.voto = antes; pintar(); }
    });
    caja.appendChild(boton);
  }
  pintar();
  return caja;
}

/** `primero`: los ids de una notificación que juntó varios: van arriba, en el orden en que los contó. */
async function abrirAvisos(boton, primero = []) {
  const menu = $("menu-avisos");
  mostrarMenu(menu, boton);
  menu.focus({ preventScroll: true });
  const lista = $("lista-avisos");
  lista.innerHTML = '<div class="sin-avisos">Cargando…</div>';
  try {
    const { avisos, valorar } = await (await fetch("/api/avisos")).json();
    const lugar = (a) => (primero.includes(a.id) ? primero.indexOf(a.id) : primero.length);
    avisos.sort((a, b) => lugar(a) - lugar(b));   // el resto queda como venía
    lista.innerHTML = avisos.length ? "" : '<div class="sin-avisos">No hay avisos.</div>';
    for (const a of avisos) {
      const b = document.createElement("button");
      b.className = "aviso" + (a.visto ? "" : " nuevo");
      b.innerHTML = `<strong></strong><span></span><time></time>`;
      b.querySelector("strong").textContent = a.remitente || (a.app === "whatsapp" ? "WhatsApp" : "Correo");
      // Los avisos de reunión traen "Grabar: <enlace>" / "No grabar: <enlace>" en su
      // propia línea (para WhatsApp): aquí se quitan y se ofrece un botón.
      const lineas = (a.resumen || "").split("\n");
      b.querySelector("span").textContent = a.ayuda?.texto || lineas.filter((l) => !/^(No grabar|Grabar): /.test(l)).join(" ");
      b.querySelector("span").classList.toggle("aviso-contado", Boolean(a.ayuda?.texto));
      b.querySelector("time").textContent = new Date(a.creado).toLocaleString("es");
      b.addEventListener("click", async () => {
        cerrarMenus();
        // La ventana se abre en el mismo toque: despues de un await, iPhone (y Firefox) la bloquean.
        const sala = a.tipo === "sala" && /^https?:\/\//.test(a.asunto || "");
        if (sala) window.open(a.asunto, "_blank", "noopener");
        await fetch(`/api/avisos/${a.id}/visto`, { method: "POST" });
        cargarAvisos();
        if (sala) return;   // invitación a una sala presencial
        if (a.tipo === "reunion-lista" && a.hilo) {
          ir("reuniones");
          try { sessionStorage.setItem("jarvis-reunion-abrir", a.hilo); } catch { /* sin storage */ }
          estado.marcos.get("reuniones")?.contentWindow?.postMessage({ tipo: "abrir", id: a.hilo }, location.origin);
          return;
        }
        if (a.app === "jarvis") { abrirEntrega(a.hilo); return; }   // Jarvis pasivo (entrega.py)
        if (a.tipo !== "correo") return;
        if (a.app === "whatsapp") abrirChatDeWhatsApp(a.hilo);
        else if (a.app === "gmail" || (a.app === "outlook" && a.hilo)) { ir("correo"); estado.marcos.get("correo")?.contentWindow?.postMessage({ tipo: "abrir", id: a.hilo }, location.origin); }
        else preguntar(`Léeme el correo con id ${a.ref}`);
      });
      lista.appendChild(b);
      if (a.tipo === "correo" && (a.acciones?.length || valorar)) {
        const fila = ponerAcciones(a, valorar);
        lista.appendChild(fila);
        if (a.por_completar) completarAviso(a, b.querySelector("span"), fila);
      }
      const grabar = lineas.some((l) => l.startsWith("Grabar: "));
      if (a.tipo === "reunion" && a.hilo && (grabar || lineas.some((l) => l.startsWith("No grabar: ")))) {
        const accion = document.createElement("button");
        accion.type = "button";
        accion.className = "aviso-accion";
        accion.textContent = grabar ? "Grabar esta reunión" : "No grabar";
        accion.addEventListener("click", async () => {
          accion.disabled = true;
          const r = await fetch(`/api/reuniones/${a.hilo}/${grabar ? "grabar" : "no-grabar"}`, { method: "POST" });
          accion.textContent = r.ok ? (await r.json()).mensaje : "No se pudo, inténtalo otra vez.";
        });
        lista.appendChild(accion);
      }
    }
  } catch {
    lista.innerHTML = '<div class="sin-avisos">No se pudieron cargar.</div>';
  }
}

$("btn-ajustes").addEventListener("click", (e) => cajon.abrir({ pagina: "ajustes", soloAjustes: true, boton: e.currentTarget }));
$("btn-avisos").addEventListener("click", (e) => abrirAvisos(e.currentTarget));
$("btn-mas").addEventListener("click", (e) => cajon.abrir({ boton: e.currentTarget }));

/** Lo que la vista de ahora tenga abierto (un chat, un correo, un panel): lo cierra ella. */
function atrasEnLaVista() {
  try { return !!estado.marcos.get(estado.vista)?.contentWindow?.jarvisAtras?.(); } catch { return false; }
}

/** En la pantalla principal de Jarvis, el primer atras avisa y el segundo sale. */
const PARA_SALIR = 2500;
let avisoDeSalir = null;
function salirConDos() {
  if (avisoDeSalir) {
    clearTimeout(avisoDeSalir);
    avisoDeSalir = null;
    $("aviso-salir").hidden = true;
    return false;   // MainActivity sale
  }
  $("aviso-salir").hidden = false;
  avisoDeSalir = setTimeout(() => { avisoDeSalir = null; $("aviso-salir").hidden = true; }, PARA_SALIR);
  return true;
}

/** El boton atras de Android (MainActivity del APK lo pregunta antes de salir de la app):
    cierra lo que este encima; si no hay nada, vuelve a la pantalla principal de Jarvis; y
    ahi pide otro atras para salir. Devuelve si hizo algo. */
window.jarvisAtras = () => {
  if (cerrarDialogo() || cajon.atras() || cerrarMenus() || atrasEnLaVista()) return true;
  if (estado.vista !== "jarvis") { ir("jarvis"); return true; }
  return salirConDos();
};

// ---------------------------------------------------------------- Jarvis rapido

function abrirRapido(abrir = $("rapido").hidden) {
  if (esCelular()) { ir("jarvis"); return; }
  const estaba = !$("rapido").hidden;
  $("rapido").hidden = !abrir;
  $("btn-orbe").classList.toggle("abierto", abrir);
  $("btn-orbe").setAttribute("aria-expanded", String(abrir));
  if (abrir) { cerrarMenus(); pintarChip(); $("rapido-texto").focus(); }
  else if (estaba && $("rapido").contains(document.activeElement)) $("btn-orbe").focus({ preventScroll: true });
}
$("btn-orbe").addEventListener("click", () => abrirRapido());
$("rapido-cerrar").addEventListener("click", () => abrirRapido(false));
$("rapido-completo").addEventListener("click", () => { abrirRapido(false); ir("jarvis"); });
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); abrirRapido(); }
  // Escape cierra lo que este encima: primero el menu de cuadritos (por capas) u otro menu;
  // si no hay, Jarvis rapido.
  if (e.key === "Escape" && !document.querySelector("dialog[open]")) {
    if (!cajon.atras() && !cerrarMenus() && !$("rapido").hidden) abrirRapido(false);
  }
  moverEnElMenu(e);
});
window.addEventListener("message", (e) => {   // Ctrl+J tambien funciona con el foco dentro de una app
  if (e.origin === location.origin && e.data?.tipo === "atajo-jarvis") abrirRapido();
});

function burbuja(clase, texto) {
  $("rapido-hola").hidden = true;
  const div = document.createElement("div");
  div.className = `msj ${clase}`;
  div.textContent = texto;
  $("rapido-mensajes").appendChild(div);
  $("rapido-mensajes").scrollTop = $("rapido-mensajes").scrollHeight;
  return div;
}

let ocupado = false;
async function preguntar(mensaje) {
  if (!mensaje.trim() || ocupado) return;
  if ($("rapido").hidden && !esCelular()) abrirRapido(true);
  ocupado = true;
  const ctx = contextoActual();
  const mio = burbuja("yo", mensaje);
  if (ctx) mio.insertAdjacentHTML("afterbegin", `<span class="sobre"></span>`), (mio.querySelector(".sobre").textContent = `Sobre: ${ctx.corto}`);
  const estadoNodo = document.createElement("div");
  estadoNodo.className = "estado";
  estadoNodo.textContent = "Pensando…";
  $("rapido-mensajes").appendChild(estadoNodo);
  let respuesta = null, texto = "", usoHerramientas = false;
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ mensaje, contexto: ctx?.texto || "" }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `Error ${r.status}`);
    const lector = r.body.getReader();
    const decodificador = new TextDecoder();
    let pendiente = "";
    while (true) {
      const { value, done } = await lector.read();
      if (done) break;
      pendiente += decodificador.decode(value, { stream: true });
      const bloques = pendiente.split("\n\n");
      pendiente = bloques.pop();
      for (const bloque of bloques) {
        const linea = bloque.split("\n").find((l) => l.startsWith("data: "));
        if (!linea) continue;
        const evento = JSON.parse(linea.slice(6));
        if (evento.tipo === "texto") {
          texto += evento.dato;
          if (!respuesta) respuesta = burbuja("jarvis", "");
          respuesta.textContent = texto;
          estadoNodo.remove();
          $("rapido-mensajes").scrollTop = $("rapido-mensajes").scrollHeight;
        } else if (evento.tipo === "herramienta") {
          usoHerramientas = true;
          estadoNodo.textContent = `Usando ${String(evento.dato).replaceAll("_", " ")}…`;
        } else if (evento.tipo === "error") {
          burbuja("error", evento.dato);
        }
      }
    }
  } catch (error) {
    burbuja("error", error.message);
  } finally {
    estadoNodo.remove();
    ocupado = false;
    if (usoHerramientas) refrescarApps();
  }
}
$("rapido-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const t = $("rapido-texto");
  const mensaje = t.value;
  t.value = "";
  t.style.height = "auto";
  preguntar(mensaje);
});
$("rapido-texto").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("rapido-form").requestSubmit(); }
});
$("rapido-texto").addEventListener("input", (e) => {
  e.target.style.height = "auto";
  e.target.style.height = Math.min(e.target.scrollHeight, 140) + "px";
});

// dictar con el reconocimiento de voz del navegador
const Reconocer = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Reconocer) {
  const rec = new Reconocer();
  rec.lang = "es-ES";
  rec.interimResults = true;
  let dictando = false, base = "";
  $("rapido-dictar").hidden = false;
  $("rapido-dictar").addEventListener("click", () => {
    if (dictando) { rec.stop(); return; }
    base = $("rapido-texto").value ? $("rapido-texto").value + " " : "";
    rec.start();
  });
  rec.onstart = () => { dictando = true; $("rapido-dictar").classList.add("dictando"); };
  rec.onend = () => { dictando = false; $("rapido-dictar").classList.remove("dictando"); $("rapido-texto").focus(); };
  rec.onresult = (e) => {
    $("rapido-texto").value = base + Array.from(e.results, (r) => r[0].transcript).join("");
  };
}

// ---------------------------------------------------------------- arranque

/** La estructura nunca va dentro de un marco suyo. Pasaba al cerrar sesion o al volver
    a entrar desde una vista (la sesion vencida muestra el login dentro del marco, y el
    login lleva a "/"): quedaban dos barras de apps, una al lado de la otra. Si el de
    arriba es Jarvis (mismo origen), la estructura pasa a la ventana de arriba. Dentro
    de otro sitio (un panel que la muestra en un iframe) no se puede leer al de arriba
    y sigue normal. */
function dentroDeOtraEstructura() {
  try {
    return window.top !== window.self && window.top.location.origin === location.origin;
  } catch {
    return false;
  }
}

/** Una direccion de Jarvis («/#recordatorios», «/?aviso=<id>#whatsapp»): la de una notificacion
    Web Push tocada (sw.js). Abre esa vista; Al día se refresca y el chat se abre. */
function abrirDireccion(direccion) {
  let destino;
  try { destino = new URL(direccion, location.origin); } catch { return; }
  if (destino.origin !== location.origin) return;
  const vista = destino.hash.replace("#", "");
  const chat = destino.searchParams.get("chat");
  const aviso = destino.searchParams.get("aviso");
  if (aviso) tocarAviso(aviso, () => ir(vista || "jarvis"));
  else if (vista === "whatsapp") abrirChatDeWhatsApp(chat);
  else if (vista === "aldia") abrirDeJarvis();
  else if (vista === "integraciones") abrirPanel("integraciones");
  else if (VISTAS.some((v) => v.id === vista)) ir(vista);
  else ir("jarvis");
  cargarAvisos();
}

// Abierta desde una notificacion con la app cerrada (sw.js abre «/?aviso=…#whatsapp»): el aviso
// se saca de la direccion antes de crear los marcos (/asistente recibe location.search).
let pedidoDeInicio = null;
if (["chat", "aviso"].some((c) => new URLSearchParams(location.search).has(c))) {
  pedidoDeInicio = location.pathname + location.search + location.hash;
  history.replaceState(null, "", "/" + location.hash);
}

async function arrancar() {
  iniciarTeclado();   // en el celular, con el teclado abierto se esconde la barra de abajo
  pintarRiel();
  cajon.iniciar({
    elementos: elementosDelMenu(), porDefecto: BARRA_POR_DEFECTO, ajustes: cuadritosDeAjustes,
    riel: $("riel-apps"), botonMas: $("btn-mas"), esCelular, vistaActual: () => estado.vista,
  });
  if (pedidoDeInicio) abrirDireccion(pedidoDeInicio);   // vino de tocar una notificacion
  else ir(vistaDeLaDireccion(), { empujar: false });
  ofrecerAgregarAInicio();   // la ventanita, una vez: en el navegador del telefono, nunca en el APK
  reportarVersion();   // en el APK: Jarvis sabe que version tiene y avisa si hay una nueva (app-movil.js)
  // Notificaciones del APK: las de Jarvis (id «jv…», entrega.py) abren Al día; las demás, tocarAviso.
  alTocarUnAviso((jid, aviso, tipo, accion) => {
    if (String(aviso || "").startsWith("jv")) abrirEntregaPorId(aviso);
    else if (!aviso && tipo === "reunion") ir("calendario");      // salió por una alarma del teléfono (v15)
    else if (!aviso && tipo) abrirDeJarvis();                      // recordatorio o «Al día» por alarma
    else if (aviso) tocarAviso(aviso, () => (accion && !jid ? ir("correo") : abrirChatDeWhatsApp(jid || "")), accion);
    else abrirChatDeWhatsApp(jid || "");
    cargarAvisos();
  });
  // Web Push (fuera del APK): el service worker, abrir lo tocado y ofrecerlas en la app de inicio.
  push.registrar().then(() => push.sincronizar());
  push.alTocar(abrirDireccion);
  push.ofrecer();
  try {
    const datos = await (await fetch("/api/estado")).json();
    Object.assign(estado, { rol: datos.rol, esAdminOrg: Boolean(datos.es_admin_org),
                            esSuperadmin: Boolean(datos.es_superadmin), nombre: datos.nombre || "Jarvis" });
    $("rapido-nombre").textContent = estado.nombre;
    document.querySelector('.riel-boton[data-vista="jarvis"] .riel-texto').textContent = estado.nombre;
    if (estado.vista === "jarvis") document.title = estado.nombre;
  } catch { /* sin estado: se queda con lo de usuario */ }
  cargarResumen();
  cargarAvisos();
  cargarReunionesEnCurso();
  iniciarUbicacion();   // solo si la persona encendio «Compartir ubicacion» (Recordatorios › Ajustes)
  setInterval(cargarResumen, 60000);
  setInterval(() => { if (!document.hidden) cargarAvisos(); }, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) cargarAvisos(); });
  setInterval(cargarReunionesEnCurso, 30000);
  // Las demas apps se precargan en silencio despues de un rato: el primer cambio ya es instantaneo.
  setTimeout(() => {
    for (const v of VISTAS) {
      if (estado.marcos.has(v.id)) continue;
      const marco = document.createElement("iframe");
      marco.src = v.src();
      marco.title = v.nombre;
      marco.classList.add("oculta");
      marco.allow = "microphone; camera; autoplay; clipboard-read; clipboard-write; fullscreen; screen-wake-lock";
      $("vistas").appendChild(marco);
      estado.marcos.set(v.id, marco);
    }
  }, 4000);
}
if (dentroDeOtraEstructura()) window.top.location.replace(location.pathname + location.search + location.hash);
else arrancar();
