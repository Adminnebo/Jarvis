/* Drive dentro de Jarvis (/apps/drive), SOLO LECTURA: Mi unidad, Compartidos conmigo,
   Recientes y buscar; el detalle de un archivo con su miniatura, abrir en Drive, una vista
   previa (imagen o PDF; Docs, Sheets y Slides pasados a PDF) y "Pregúntale a Jarvis", que
   le pasa el archivo como contexto para que lo lea con leer_de_drive. */

import { enEstructura } from "./comun.js";

const $ = (id) => document.getElementById(id);
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const estado = {
  vista: "mia", carpeta: "", q: "", ruta: null, archivos: [], siguiente: null,
  elegido: null, turno: 0, volverA: null,
};

const estructura = enEstructura("drive", { refrescar: () => cargar(), abrir: (id) => abrirArchivo(id), atras: () => cerrarPrevia() || cerrarDetalle() });

// ---------------------------------------------------------------- iconos

const RUTAS = {
  carpeta: "M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8l-2-2z",
  doc: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm2 16H8v-2h8zm0-4H8v-2h8zm-3-5V3.5L18.5 9z",
  hoja: "M19 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2zm0 8h-8v8H9v-8H5V9h4V5h2v4h8z",
  pres: "M19 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2zm0 13H5V8h14z",
  pdf: "M20 2H8a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2zm-8.5 7.5c0 .83-.67 1.5-1.5 1.5H9v2H7.5V7H10c.83 0 1.5.67 1.5 1.5zm5 2c0 .83-.67 1.5-1.5 1.5h-2.5V7H15c.83 0 1.5.67 1.5 1.5zm4-3H19v1h1.5V11H19v2h-1.5V7h3zM9 9.5h1v-1H9zM4 6H2v14a2 2 0 0 0 2 2h14v-2H4zm10 5.5h1v-3h-1z",
  foto: "M21 19V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2zM8.5 13.5l2.5 3 3.5-4.5 4.5 6H5z",
  otro: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm-1 7V3.5L18.5 9z",
};

function claseDe(a) {
  if (a.carpeta) return "carpeta";
  const m = a.mime || "";
  if (m.endsWith(".document") || /word|text\//.test(m)) return "doc";
  if (m.endsWith(".spreadsheet") || /sheet|excel|csv/.test(m)) return "hoja";
  if (m.endsWith(".presentation") || /presentation|powerpoint/.test(m)) return "pres";
  if (m === "application/pdf") return "pdf";
  if (m.startsWith("image/")) return "foto";
  return "otro";
}

const icono = (a) => `<svg viewBox="0 0 24 24" class="t-${claseDe(a)}" aria-hidden="true"><path d="${RUTAS[claseDe(a)]}"/></svg>`;

function fecha(iso) {
  if (!iso) return "";
  const [a, m, d] = iso.split("-").map(Number);
  const f = new Date(a, m - 1, d);
  const hoy = new Date();
  return f.toLocaleDateString("es", { day: "numeric", month: "short", ...(a !== hoy.getFullYear() ? { year: "numeric" } : {}) });
}

function tamano(bytes) {
  if (bytes == null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 / 1024).toFixed(1).replace(/\.0$/, "")} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

// ---------------------------------------------------------------- datos

async function api(url) {
  const r = await fetch(url);
  const datos = await r.json().catch(() => ({}));
  if (r.status === 409 && datos.conectar) { mostrarConectar(datos.reconectar); throw new Error(datos.error); }
  if (!r.ok) throw new Error(datos.error || `Error ${r.status}`);
  return datos;
}

function mostrarConectar(reconectar) {
  $("conectar").hidden = false;
  if (reconectar) {
    $("conectar-texto").textContent = "Jarvis todavía no puede ver tu Drive: vuelve a conectar tu Google y marca la casilla del Drive. Solo lectura: Jarvis no cambia nada.";
    $("conectar-boton").textContent = "Agregar permisos";
  }
}

let avisoTimer = null;
function aviso(texto) {
  $("aviso-texto").textContent = texto;
  $("aviso").hidden = false;
  clearTimeout(avisoTimer);
  avisoTimer = setTimeout(() => { $("aviso").hidden = true; }, 4500);
}

async function cargar(mas = false) {
  const turno = ++estado.turno;
  const p = new URLSearchParams({ vista: estado.vista });
  if (estado.carpeta) p.set("carpeta", estado.carpeta);
  if (estado.q) p.set("q", estado.q);
  if (mas && estado.siguiente) p.set("pagina", estado.siguiente);
  $("app").classList.add("cargando");
  try {
    const datos = await api(`/api/apps/drive/archivos?${p}`);
    if (turno !== estado.turno) return;   // llego una respuesta vieja
    estado.archivos = mas ? estado.archivos.concat(datos.archivos) : datos.archivos;
    estado.siguiente = datos.siguiente;
    if (!mas) estado.ruta = datos.ruta;
    pintar();
  } catch (error) {
    if (turno === estado.turno && $("conectar").hidden) aviso(error.message);
  } finally {
    if (turno === estado.turno) $("app").classList.remove("cargando");
  }
}

// ---------------------------------------------------------------- pintar

const NOMBRES = { mia: "Mi unidad", compartidos: "Compartidos conmigo", recientes: "Recientes" };

function pintarMigas() {
  const migas = $("migas");
  let pasos;
  if (estado.q) pasos = [{ texto: `Resultados de «${estado.q}»` }];
  else if (estado.carpeta && estado.ruta?.length) {
    pasos = estado.ruta.map((c) => ({ texto: c.nombre, id: c.id }));
    if (pasos[0].id !== "root") pasos.unshift({ texto: NOMBRES[estado.vista], raiz: true });
  } else pasos = [{ texto: NOMBRES[estado.vista] }];
  migas.innerHTML = "";
  pasos.forEach((paso, i) => {
    if (i) migas.insertAdjacentHTML("beforeend", '<span class="sep" aria-hidden="true">›</span>');
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = paso.texto;
    if (i === pasos.length - 1) b.setAttribute("aria-current", "page");
    else b.addEventListener("click", () => {
      if (paso.raiz || paso.id === "root") irA(estado.vista === "mia" || paso.id === "root" ? "mia" : estado.vista);
      else entrar(paso.id);
    });
    migas.appendChild(b);
  });
}

function pintar() {
  for (const b of document.querySelectorAll("#secciones button")) {
    b.setAttribute("aria-selected", String(!estado.q && b.dataset.vista === estado.vista));
  }
  pintarMigas();
  const lista = $("lista");
  lista.innerHTML = "";
  for (const a of estado.archivos) {
    const li = document.createElement("li");
    li.className = "fila";
    li.tabIndex = 0;
    li.dataset.id = a.id;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(estado.elegido?.id === a.id));
    const sub = [a.carpeta ? "Carpeta" : a.tipo, fecha(a.modificado)].filter(Boolean).join(" · ");
    li.innerHTML = `<div class="nombre">${icono(a)}<div class="textos"><span>${esc(a.nombre)}</span><span class="sub">${esc(sub)}</span></div></div>
      <span class="col-dueno">${esc(a.dueno || "—")}</span><span class="col-fecha">${esc(fecha(a.modificado))}</span>
      <span class="col-tamano">${a.carpeta ? "—" : tamano(a.tamano)}</span>`;
    li.addEventListener("click", () => tocar(a));
    li.addEventListener("dblclick", () => { if (!a.carpeta) abrirEnDrive(a); });
    li.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); tocar(a, true); }
      else if (e.key === "ArrowDown") { e.preventDefault(); li.nextElementSibling?.focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); li.previousElementSibling?.focus(); }
    });
    lista.appendChild(li);
  }
  lista.setAttribute("role", "listbox");
  $("btn-mas").hidden = !estado.siguiente;
  const vacio = $("vacio");
  vacio.hidden = estado.archivos.length > 0;
  vacio.textContent = estado.q ? `No hay archivos con «${estado.q}».`
    : estado.carpeta ? "Esta carpeta está vacía."
      : { mia: "Tu Drive está vacío.", compartidos: "Nadie te ha compartido archivos.", recientes: "No hay archivos recientes." }[estado.vista];
  contar();
}

/** Lo que Jarvis ve: el archivo elegido o, si no, la carpeta abierta. */
function contar() {
  const a = estado.elegido;
  if (a) {
    estructura.contexto(`Drive (Google): ${a.carpeta ? "carpeta" : "archivo"} id ${a.id}, «${a.nombre}» (${a.carpeta ? "Carpeta" : a.tipo}`
      + `${a.modificado ? `, modificado ${a.modificado}` : ""}). ${a.carpeta ? "" : "Para leerlo usa leer_de_drive con ese id."}`,
    `Drive: ${a.nombre}`);
  } else if (estado.carpeta && estado.ruta?.length) {
    const c = estado.ruta[estado.ruta.length - 1];
    estructura.contexto(`Drive (Google): carpeta abierta «${c.nombre}» (id ${c.id}).`, `Drive: ${c.nombre}`);
  } else {
    estructura.contexto(null);
  }
}

// ---------------------------------------------------------------- navegar

function irA(vista) {
  cerrarDetalle(false);
  estado.vista = vista;
  estado.carpeta = "";
  estado.q = "";
  $("q").value = "";
  $("q-borrar").hidden = true;
  estado.archivos = [];
  cargar();
}

function entrar(carpeta) {
  cerrarDetalle(false);
  estado.carpeta = carpeta === "root" ? "" : carpeta;
  if (carpeta === "root") estado.vista = "mia";
  estado.q = "";
  $("q").value = "";
  $("q-borrar").hidden = true;
  cargar();
  $("migas").focus?.();
}

function tocar(a, conTeclado = false) {
  if (a.carpeta) { entrar(a.id); return; }
  abrirDetalle(a, conTeclado);
}

function abrirEnDrive(a) {
  if (a.link) window.open(a.link, "_blank", "noopener,noreferrer");
}

// ---------------------------------------------------------------- detalle

function abrirDetalle(a, conTeclado = false) {
  estado.volverA = document.activeElement;
  estado.elegido = a;
  for (const li of document.querySelectorAll(".fila")) li.setAttribute("aria-selected", String(li.dataset.id === a.id));
  $("detalle-nombre").textContent = a.nombre;
  const mini = $("detalle-miniatura");
  mini.innerHTML = icono(a);
  if (a.miniatura) {
    const img = new Image();
    img.alt = "";
    img.onload = () => { mini.innerHTML = ""; mini.appendChild(img); };
    img.src = `/api/apps/drive/archivos/${encodeURIComponent(a.id)}/miniatura`;
  }
  const filas = [["Tipo", a.tipo], ["Propietario", a.dueno], ["Modificado", fecha(a.modificado)], ["Tamaño", a.tamano == null ? "" : tamano(a.tamano)]];
  $("detalle-datos").innerHTML = filas.filter(([, v]) => v).map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
  $("btn-vista").hidden = !a.vista;
  $("btn-abrir").href = a.link || "#";
  $("btn-abrir").hidden = !a.link;
  $("detalle").hidden = false;
  contar();
  if (conTeclado || matchMedia("(max-width: 900px)").matches) $("detalle").focus({ preventScroll: true });
}

function cerrarDetalle(devolverFoco = true) {
  if ($("detalle").hidden) return false;
  $("detalle").hidden = true;
  estado.elegido = null;
  for (const li of document.querySelectorAll(".fila[aria-selected='true']")) li.setAttribute("aria-selected", "false");
  contar();
  if (devolverFoco && estado.volverA?.isConnected) estado.volverA.focus({ preventScroll: true });
  return true;
}

async function abrirArchivo(id) {
  try {
    const a = await api(`/api/apps/drive/archivos/${encodeURIComponent(id)}`);
    if (a.carpeta) entrar(a.id);
    else abrirDetalle(a);
  } catch (error) {
    if ($("conectar").hidden) aviso(error.message);
  }
}

// ---------------------------------------------------------------- vista previa

let volverDePrevia = null;
function abrirPrevia() {
  const a = estado.elegido;
  if (!a?.vista) return;
  volverDePrevia = document.activeElement;
  $("previa-nombre").textContent = a.nombre;
  $("previa-abrir").href = a.link || "#";
  $("previa-abrir").hidden = !a.link;
  const cuerpo = $("previa-cuerpo");
  const url = `/api/apps/drive/archivos/${encodeURIComponent(a.id)}/vista`;
  cuerpo.innerHTML = '<p role="status">Cargando…</p>';
  if (claseDe(a) === "foto") {
    const img = new Image();
    img.alt = a.nombre;
    img.onload = () => { cuerpo.innerHTML = ""; cuerpo.appendChild(img); };
    img.onerror = () => { cuerpo.innerHTML = "<p>No se pudo mostrar. Ábrelo en Drive.</p>"; };
    img.src = url;
  } else if (/iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)) {
    // iPhone/iPad pintan solo la primera pagina de un PDF dentro de un iframe: se abre entero.
    cuerpo.innerHTML = "";
    const p = document.createElement("p");
    const enlace = document.createElement("a");
    enlace.href = url;
    enlace.target = "_blank";
    enlace.rel = "noopener";
    enlace.textContent = "Abrir el archivo completo";
    enlace.style.cssText = "pointer-events:auto;color:inherit;text-decoration:underline";
    p.appendChild(enlace);
    cuerpo.appendChild(p);
  } else {
    // El PDF lo pinta el visor del navegador; el "Cargando…" queda debajo y lo tapa el visor.
    const marco = document.createElement("iframe");
    marco.title = a.nombre;
    marco.src = url;
    cuerpo.appendChild(marco);
  }
  $("previa").hidden = false;
  $("previa-cerrar").focus();
}

function cerrarPrevia() {
  if ($("previa").hidden) return false;
  $("previa").hidden = true;
  $("previa-cuerpo").innerHTML = "";
  if (volverDePrevia?.isConnected) volverDePrevia.focus({ preventScroll: true });
  return true;
}

// ---------------------------------------------------------------- eventos

for (const b of document.querySelectorAll("#secciones button")) b.addEventListener("click", () => irA(b.dataset.vista));
$("btn-mas").addEventListener("click", () => cargar(true));
$("detalle-cerrar").addEventListener("click", () => cerrarDetalle());
$("btn-vista").addEventListener("click", abrirPrevia);
$("previa-cerrar").addEventListener("click", cerrarPrevia);
$("previa").addEventListener("click", (e) => { if (e.target === $("previa") || e.target === $("previa-cuerpo")) cerrarPrevia(); });
$("btn-jarvis").addEventListener("click", () => {
  contar();   // el archivo queda como contexto; Jarvis lo lee con leer_de_drive
  parent.postMessage({ tipo: "atajo-jarvis" }, location.origin);
});

let buscando = null;
function buscarYa() {
  clearTimeout(buscando);
  const q = $("q").value.trim();
  $("q-borrar").hidden = !$("q").value;
  if (q === estado.q) return;
  cerrarDetalle(false);
  estado.q = q;
  if (!q) estado.carpeta = "";
  cargar();
}
$("buscar").addEventListener("submit", (e) => { e.preventDefault(); buscarYa(); $("q").blur(); });
$("q").addEventListener("input", () => {
  $("q-borrar").hidden = !$("q").value;
  clearTimeout(buscando);
  buscando = setTimeout(buscarYa, 450);
});
$("q-borrar").addEventListener("click", () => { $("q").value = ""; buscarYa(); $("q").focus(); });

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (cerrarPrevia() || cerrarDetalle()) e.preventDefault();
    else if (document.activeElement === $("q") && $("q").value) { $("q").value = ""; buscarYa(); }
  } else if (e.key === "Tab" && !$("previa").hidden) {
    // La vista previa es modal: el foco no sale de ella.
    const enfocables = [...$("previa").querySelectorAll("button, a:not([hidden]), iframe")];
    const i = enfocables.indexOf(document.activeElement);
    if (e.shiftKey && i <= 0) { e.preventDefault(); enfocables[enfocables.length - 1].focus(); }
    else if (!e.shiftKey && i === enfocables.length - 1) { e.preventDefault(); enfocables[0].focus(); }
  } else if (e.key === "/" && document.activeElement?.tagName !== "INPUT") {
    e.preventDefault();
    $("q").focus();
  }
});

// Al arrancar: si la estructura pidio abrir un archivo (aviso, enlace), ese; si no, Mi unidad.
let pedido = null;
try { pedido = sessionStorage.getItem("jarvis-drive-abrir"); sessionStorage.removeItem("jarvis-drive-abrir"); } catch { /* sin storage */ }
cargar();
if (pedido) abrirArchivo(pedido);
