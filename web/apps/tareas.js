/* Tareas dentro de Jarvis (/apps/tareas): las listas de Google Tasks de la persona.
   Todo pasa por /api/apps/tareas (Jarvis habla con Google con su token). Se ve la lista
   elegida: pendientes arriba, hechas plegadas abajo. Crear, marcar, editar y borrar. */

import { enEstructura } from "./comun.js";
import { confirmar } from "/dialogo.js";

const estructura = enEstructura("tareas", { refrescar: () => cargarTareas(true), abrir: (id) => abrirPorId(id) });

const $ = (id) => document.getElementById(id);
const API = "/api/apps/tareas";
const CLAVE_LISTA = "jarvis-tareas-lista";
const CLAVE_HECHAS = "jarvis-tareas-hechas-abiertas";

const estado = {
  listas: [], lista: null, tareas: [], cargando: false, abierta: null,
  hechasAbiertas: localStorage.getItem(CLAVE_HECHAS) === "1",
};

// ---------------------------------------------------------------- utilidades

const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function hoyYmd() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function deYmd(t) { const [a, m, d] = t.split("-").map(Number); return new Date(a, m - 1, d); }

/** "Hoy", "Mañana", "Ayer", "lun 22 dic"... y si ya paso. */
function cuando(ymd) {
  if (!ymd) return null;
  const dias = Math.round((deYmd(ymd) - deYmd(hoyYmd())) / 86400000);
  const texto = dias === 0 ? "Hoy" : dias === 1 ? "Mañana" : dias === -1 ? "Ayer"
    : deYmd(ymd).toLocaleDateString("es", { weekday: "short", day: "numeric", month: "short", ...(Math.abs(dias) > 300 ? { year: "numeric" } : {}) });
  return { texto, vencida: dias < 0, hoy: dias === 0 };
}

let reloj = null;
function avisar(texto) {
  $("aviso-texto").textContent = texto;
  $("aviso").hidden = false;
  clearTimeout(reloj);
  reloj = setTimeout(() => { $("aviso").hidden = true; }, 4000);
}

async function pedir(ruta, opciones = {}) {
  const r = await fetch(API + ruta, opciones);
  let datos = {};
  try { datos = await r.json(); } catch { /* sin cuerpo */ }
  if (r.status === 409 && datos.conectar) { mostrarConectar(datos.reconectar, datos.error); throw new Error(datos.error); }
  if (!r.ok) throw new Error(datos.error || `Error ${r.status}`);
  return datos;
}
const json = (metodo, cuerpo) => ({ method: metodo, headers: { "content-type": "application/json" }, body: JSON.stringify(cuerpo) });

function mostrarConectar(reconectar, mensaje) {
  $("conectar").hidden = false;
  if (reconectar) {
    $("conectar-texto").textContent = "Jarvis todavía no puede ver tus tareas. Toca Agregar permisos y, en Google, marca la casilla de las tareas.";
    $("conectar-boton").textContent = "Agregar permisos";
  } else if (mensaje) {
    $("conectar-texto").textContent = mensaje;
  }
}

// ---------------------------------------------------------------- listas

function pintarListas() {
  const ul = $("listas");
  ul.innerHTML = "";
  const elegir = $("elegir-lista");
  elegir.innerHTML = "";
  for (const l of estado.listas) {
    const li = document.createElement("li");
    const b = document.createElement("button");
    b.type = "button";
    b.className = "t-lista" + (l.id === estado.lista?.id ? " activa" : "");
    if (l.id === estado.lista?.id) b.setAttribute("aria-current", "true");
    b.textContent = l.titulo;
    b.addEventListener("click", () => elegirLista(l.id));
    li.appendChild(b);
    ul.appendChild(li);
    const op = document.createElement("option");
    op.value = l.id;
    op.textContent = l.titulo;
    elegir.appendChild(op);
  }
  if (estado.lista) elegir.value = estado.lista.id;
}

function elegirLista(id) {
  const lista = estado.listas.find((l) => l.id === id);
  if (!lista || lista.id === estado.lista?.id) return;
  estado.lista = lista;
  localStorage.setItem(CLAVE_LISTA, lista.id);
  estado.tareas = [];
  pintarListas();
  $("titulo").textContent = lista.titulo;
  contarAJarvis();
  cargarTareas();
}

// ---------------------------------------------------------------- tareas

async function cargarTareas(callado = false) {
  if (!estado.lista) return;
  const lista = estado.lista;
  estado.cargando = true;
  if (!callado && !estado.tareas.length) $("cuerpo").innerHTML = '<div class="t-vacio">Cargando…</div>';
  try {
    const { tareas } = await pedir(`/listas/${encodeURIComponent(lista.id)}`);
    if (estado.lista !== lista) return;   // cambio de lista mientras cargaba
    estado.tareas = tareas;
    pintarTareas();
  } catch (error) {
    if ($("conectar").hidden && !callado) $("cuerpo").innerHTML = `<div class="t-vacio">${esc(error.message)}</div>`;
  } finally {
    estado.cargando = false;
  }
}

/** `sangrar`: es subtarea y su madre esta en la misma lista de abajo (si la madre ya
    esta hecha, la subtarea pendiente se ve suelta, sin sangria). */
function fila(t, sangrar = false) {
  const li = document.createElement("li");
  li.className = "t-tarea" + (t.hecha ? " hecha" : "") + (sangrar ? " hija" : "");
  li.dataset.id = t.id;
  const fecha = !t.hecha && cuando(t.vence);
  li.innerHTML = `
    <button type="button" class="t-check" role="checkbox" aria-checked="${t.hecha}" aria-label="${t.hecha ? "Marcar como pendiente" : "Marcar como hecha"}: ${esc(t.titulo)}">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z"/></svg>
    </button>
    <button type="button" class="t-texto" aria-label="Editar: ${esc(t.titulo)}">
      <span class="t-titulo">${esc(t.titulo)}</span>
      ${t.notas ? `<span class="t-notas">${esc(t.notas)}</span>` : ""}
      ${fecha ? `<span class="t-fecha${fecha.vencida ? " vencida" : ""}${fecha.hoy ? " hoy" : ""}">${esc(fecha.texto)}</span>` : ""}
      ${t.hecha && t.hecha_el ? `<span class="t-fecha">Hecha: ${esc(cuando(t.hecha_el)?.texto || "")}</span>` : ""}
    </button>
    <button type="button" class="icono t-borrar" aria-label="Borrar: ${esc(t.titulo)}" title="Borrar">
      <svg viewBox="0 0 24 24"><path d="M6 19a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg>
    </button>`;
  li.querySelector(".t-check").addEventListener("click", () => marcar(t, !t.hecha));
  li.querySelector(".t-texto").addEventListener("click", () => abrirEditor(t));
  li.querySelector(".t-borrar").addEventListener("click", () => borrar(t));
  return li;
}

function pintarTareas() {
  const cuerpo = $("cuerpo");
  const pendientes = estado.tareas.filter((t) => !t.hecha);
  const hechas = estado.tareas.filter((t) => t.hecha).sort((a, b) => (b.hecha_el || "").localeCompare(a.hecha_el || ""));
  cuerpo.innerHTML = "";
  if (!pendientes.length) {
    cuerpo.insertAdjacentHTML("beforeend", hechas.length
      ? '<div class="t-vacio"><b>Todo hecho</b>No te queda nada pendiente en esta lista.</div>'
      : '<div class="t-vacio"><b>Sin tareas</b>Escribe arriba lo que tienes que hacer.</div>');
  } else {
    const ul = document.createElement("ul");
    ul.className = "t-lista-tareas";
    const madres = new Set(pendientes.map((t) => t.id));
    pendientes.forEach((t) => ul.appendChild(fila(t, !!t.padre && madres.has(t.padre))));
    cuerpo.appendChild(ul);
  }
  if (hechas.length) {
    const det = document.createElement("details");
    det.className = "t-hechas";
    det.open = estado.hechasAbiertas;
    det.innerHTML = `<summary>Completadas (${hechas.length})</summary>`;
    det.addEventListener("toggle", () => {
      estado.hechasAbiertas = det.open;
      localStorage.setItem(CLAVE_HECHAS, det.open ? "1" : "0");
    });
    const ul = document.createElement("ul");
    ul.className = "t-lista-tareas";
    hechas.forEach((t) => ul.appendChild(fila(t)));
    det.appendChild(ul);
    cuerpo.appendChild(det);
  }
}

/** Cambia la tarea en pantalla al instante y la manda a Google; si falla, vuelve atras. */
async function marcar(t, hecha) {
  const antes = { ...t };
  Object.assign(t, { hecha, hecha_el: hecha ? hoyYmd() : "" });
  pintarTareas();
  try {
    const nueva = await pedir(`/listas/${encodeURIComponent(t.lista_id)}/${encodeURIComponent(t.id)}`, json("PATCH", { hecha }));
    Object.assign(t, nueva);
    if (hecha) avisar(`Hecha: «${t.titulo}»`);
  } catch (error) {
    Object.assign(t, antes);
    avisar(error.message);
  }
  pintarTareas();
  // el foco no se pierde: vuelve a la casilla de la misma tarea, donde quedo ahora
  document.querySelector(`.t-tarea[data-id="${CSS.escape(t.id)}"] .t-check`)?.focus({ preventScroll: true });
}

async function borrar(t) {
  if (!(await confirmar(`¿Borrar la tarea «${t.titulo}»? Se borra también en Google Tasks.`, { si: "Borrar", peligro: true }))) return false;
  const i = estado.tareas.indexOf(t);
  estado.tareas = estado.tareas.filter((x) => x !== t && x.padre !== t.id);
  pintarTareas();
  try {
    await pedir(`/listas/${encodeURIComponent(t.lista_id)}/${encodeURIComponent(t.id)}`, { method: "DELETE" });
    avisar("Tarea borrada");
    return true;
  } catch (error) {
    estado.tareas.splice(i, 0, t);
    pintarTareas();
    avisar(error.message);
    return false;
  }
}

// ---------------------------------------------------------------- nueva

function revisarNueva() {
  const hay = !!$("nueva-titulo").value.trim();
  $("nueva-agregar").disabled = !hay;
  $("nueva").classList.toggle("con-texto", hay || !!$("nueva-vence").value);
}
$("nueva-titulo").addEventListener("input", revisarNueva);
$("nueva-vence").addEventListener("input", revisarNueva);

$("nueva").addEventListener("submit", async (e) => {
  e.preventDefault();
  const titulo = $("nueva-titulo").value.trim();
  if (!titulo || !estado.lista) return;
  const vence = $("nueva-vence").value;
  $("nueva-agregar").disabled = true;
  try {
    const t = await pedir(`/listas/${encodeURIComponent(estado.lista.id)}`, json("POST", { titulo, vence }));
    estado.tareas.unshift(t);   // Google la pone arriba de todo
    pintarTareas();
    $("nueva-titulo").value = "";
    $("nueva-vence").value = "";
    $("nueva-titulo").focus();
  } catch (error) {
    avisar(error.message);
  }
  revisarNueva();
});

// ---------------------------------------------------------------- editor

const editor = $("editor");
const formulario = $("editor-form");
let volverA = null;

function abrirEditor(t) {
  estado.abierta = t;
  volverA = document.activeElement;
  formulario.titulo.value = t.titulo;
  formulario.notas.value = t.notas;
  formulario.vence.value = t.vence;
  $("editor-error").textContent = "";
  editor.showModal();
  formulario.titulo.focus();
  contarAJarvis();
}

function cerrarEditor() {
  if (editor.open) editor.close();
}

editor.addEventListener("close", () => {
  estado.abierta = null;
  contarAJarvis();
  if (volverA?.isConnected) volverA.focus({ preventScroll: true });
});
// tocar fuera de la caja cierra (como los otros dialogos de Jarvis)
editor.addEventListener("click", (e) => { if (e.target === editor) cerrarEditor(); });
$("editor-cerrar").addEventListener("click", cerrarEditor);
$("editor-cancelar").addEventListener("click", cerrarEditor);

formulario.addEventListener("submit", async (e) => {
  e.preventDefault();
  const t = estado.abierta;
  if (!t) return;
  const cambios = {};
  const titulo = formulario.titulo.value.trim();
  if (!titulo) { $("editor-error").textContent = "La tarea necesita un título."; return; }
  if (titulo !== t.titulo) cambios.titulo = titulo;
  if (formulario.notas.value.trim() !== t.notas) cambios.notas = formulario.notas.value;
  if (formulario.vence.value !== t.vence) cambios.vence = formulario.vence.value;
  if (!Object.keys(cambios).length) { cerrarEditor(); return; }
  $("editor-guardar").disabled = true;
  try {
    Object.assign(t, await pedir(`/listas/${encodeURIComponent(t.lista_id)}/${encodeURIComponent(t.id)}`, json("PATCH", cambios)));
    pintarTareas();
    cerrarEditor();
  } catch (error) {
    $("editor-error").textContent = error.message;
  } finally {
    $("editor-guardar").disabled = false;
  }
});

$("editor-borrar").addEventListener("click", async () => {
  const t = estado.abierta;
  if (t && (await borrar(t))) cerrarEditor();
});

// ---------------------------------------------------------------- contexto para Jarvis

function contarAJarvis() {
  if (!estado.lista) return estructura.contexto("", "");
  const t = estado.abierta;
  if (t) {
    estructura.contexto(`Tareas (Google Tasks): tarea id ${t.id} de la lista «${estado.lista.titulo}», «${t.titulo}»`
      + (t.vence ? `, para el ${t.vence}` : "") + (t.notas ? `. Notas: ${t.notas.slice(0, 300)}` : "")
      + (t.hecha ? ". Ya está hecha." : "."), t.titulo);
    return;
  }
  const pendientes = estado.tareas.filter((x) => !x.hecha).length;
  estructura.contexto(`Tareas (Google Tasks): mirando la lista «${estado.lista.titulo}»`
    + (estado.tareas.length ? ` (${pendientes} pendiente(s)).` : "."), estado.lista.titulo);
}

/** Desde Jarvis ("abre la tarea X"): la busca en la lista abierta. */
function abrirPorId(id) {
  const t = estado.tareas.find((x) => x.id === id);
  if (t) abrirEditor(t);
}

// ---------------------------------------------------------------- arranque

$("elegir-lista").addEventListener("change", (e) => elegirLista(e.target.value));
$("btn-recargar").addEventListener("click", async () => {
  $("btn-recargar").classList.add("girando");
  await cargarTareas(true);
  $("btn-recargar").classList.remove("girando");
});

async function arrancar() {
  try {
    const datos = await pedir("/estado");
    if (!datos.conectado) { mostrarConectar(datos.reconectar, datos.mensaje); return; }
    $("cuenta").textContent = datos.cuenta;
    const { listas } = await pedir("/listas");
    estado.listas = listas;
    if (!listas.length) { $("cuerpo").innerHTML = '<div class="t-vacio">No tienes listas en Google Tasks.</div>'; return; }
    const guardada = localStorage.getItem(CLAVE_LISTA);
    estado.lista = listas.find((l) => l.id === guardada) || listas[0];
    $("titulo").textContent = estado.lista.titulo;
    pintarListas();
    contarAJarvis();
    await cargarTareas();
    contarAJarvis();
    // al dia: cada 60 s, si no se esta editando y la vista se ve
    setInterval(() => {
      if (!editor.open && !estado.cargando && document.visibilityState === "visible") cargarTareas(true);
    }, 60000);
  } catch (error) {
    if ($("conectar").hidden) $("cuerpo").innerHTML = `<div class="t-vacio">${esc(error.message)}</div>`;
  }
}

/** Al volver a la vista (en la app, despues de conectar en el navegador) se revisa si ya hay
    conexion o permiso; si ya esta, se recarga entera. */
document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState !== "visible" || $("conectar").hidden) return;
  try {
    const datos = await (await fetch(API + "/estado")).json();
    if (datos.conectado) location.reload();
  } catch { /* sin red: se revisa la proxima vez */ }
});

arrancar();
