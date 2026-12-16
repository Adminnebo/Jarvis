/* Recordatorios (/apps/recordatorios): los de la persona (los que pidió y los automáticos),
   crear/editar/posponer/listo/cancelar, los mensajes de WhatsApp programados (ver y cancelar)
   y los ajustes (margen, modo, ubicación, lugares, automáticos). Todo pasa por
   /api/recordatorios* y /api/mensajes-programados* (backend/rutas_recordatorios.py). */

import { enEstructura } from "./comun.js";
import { confirmar } from "/dialogo.js";
import * as ubicacion from "/ubicacion.js";

const $ = (id) => document.getElementById(id);
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const json = (metodo, cuerpo) => ({ method: metodo, headers: { "content-type": "application/json" }, body: JSON.stringify(cuerpo) });

const estado = { pestana: "proximos", lista: [], ajustes: null, lugares: [], editando: null, mensajes: [] };
const estructura = enEstructura("recordatorios", { refrescar: () => cargar() });

const ORIGEN = { manual: "Tuyo", calendario: "Calendario", tareas: "Google Tasks", correo: "Correo" };
const ESTADO = { avisado: "Avisado", listo: "Listo", cancelado: "Cancelado", vencido: "Se pasó", pendiente: "Pendiente" };

let relojAviso = null;
function avisar(texto) {
  $("aviso-texto").textContent = texto;
  $("aviso").hidden = false;
  clearTimeout(relojAviso);
  relojAviso = setTimeout(() => { $("aviso").hidden = true; }, 4500);
}

async function pedir(ruta, opciones = {}) {
  const r = await fetch(ruta, opciones);
  let datos = {};
  try { datos = await r.json(); } catch { /* sin cuerpo */ }
  if (!r.ok) throw Object.assign(new Error(datos.error || `Error ${r.status}`), { status: r.status });
  return datos;
}

// ---------------------------------------------------------------- lista

async function cargar() {
  if (estado.pestana === "ajustes") return cargarAjustes();
  if (estado.pestana === "mensajes") return cargarMensajes();
  try {
    const datos = await pedir(`/api/recordatorios?cuales=${estado.pestana}`);
    estado.lista = datos.recordatorios || [];
    pintar();
  } catch (e) {
    $("cuerpo").innerHTML = `<div class="r-vacio"><b>No se pudieron cargar</b><span>${esc(e.message)}</span></div>`;
  }
}

function linea(r) {
  const partes = [];
  if (r.lugar) {
    let viaje = "";
    if (r.estado === "pendiente" && r.salida_legible) {
      viaje = ` · sal ${esc(r.salida_legible)}`;
      if (r.viaje_fuente === "google") viaje += ` (~${r.minutos_viaje} min con tráfico desde ${esc(r.viaje_desde)})`;
      else if (r.viaje_fuente === "estimado") viaje += ` (~${r.minutos_viaje} min estimados desde ${esc(r.viaje_desde)})`;
      else viaje += ` (no sé ${r.ubicado ? "desde dónde sales" : "dónde queda"}: cuento ${r.minutos_viaje ?? "?"} min)`;
    }
    partes.push(`<span class="r-lugar">En ${esc(r.lugar_nombre || r.lugar)}${viaje}</span>`);
  }
  return partes.join("");
}

function pintar() {
  const caja = $("cuerpo");
  if (!estado.lista.length) {
    caja.innerHTML = estado.pestana === "proximos"
      ? `<div class="r-vacio"><b>Nada pendiente</b><span>Escribe uno arriba o dile a Jarvis «recuérdame…».</span></div>`
      : `<div class="r-vacio"><b>Todavía no hay recordatorios pasados</b></div>`;
    estructura.contexto("", "");
    return;
  }
  const pendientes = estado.pestana === "proximos";
  caja.innerHTML = `<ul class="r-lista">${estado.lista.map((r) => `
    <li class="r-item ${r.origen === "manual" ? "manual" : "auto"}" data-id="${esc(r.id)}">
      <div class="r-cuando">${esc(r.cuando_legible)}</div>
      <div class="r-que">
        <div class="r-texto">${esc(r.texto)}</div>
        ${linea(r)}
        <div class="r-etiquetas"><span class="r-etiqueta">${ORIGEN[r.origen] || esc(r.origen)}</span>${pendientes ? "" : `<span class="r-etiqueta estado-${esc(r.estado)}">${ESTADO[r.estado] || esc(r.estado)}</span>`}</div>
      </div>
      <div class="r-acciones">
        ${pendientes || r.estado === "avisado" ? `<button type="button" class="boton chico" data-accion="listo">Listo</button>
        <button type="button" class="boton chico" data-accion="posponer" title="Avisar otra vez en ${estado.ajustes?.posponer_min ?? 10} min">Posponer</button>` : ""}
        ${pendientes ? `<button type="button" class="boton chico" data-accion="editar">Editar</button>
        <button type="button" class="boton chico boton-peligro-texto" data-accion="cancelar">Cancelar</button>`
        : `<button type="button" class="boton chico boton-peligro-texto" data-accion="borrar">Borrar</button>`}
      </div>
    </li>`).join("")}</ul>`;
  const texto = estado.lista.slice(0, 15).map((r) => `- ${r.cuando_legible}: ${r.texto}${r.lugar ? ` (en ${r.lugar})` : ""} [id ${r.id}]`).join("\n");
  estructura.contexto(`Recordatorios ${pendientes ? "próximos" : "pasados"} en pantalla:\n${texto}`, "Recordatorios");
}

$("cuerpo").addEventListener("click", async (e) => {
  const boton = e.target.closest("button[data-accion]");
  if (!boton) return;
  const id = boton.closest(".r-item").dataset.id;
  const r = estado.lista.find((x) => x.id === id);
  const accion = boton.dataset.accion;
  try {
    if (accion === "listo") await pedir(`/api/recordatorios/${id}/listo`, { method: "POST" });
    else if (accion === "posponer") avisar((await pedir(`/api/recordatorios/${id}/posponer`, json("POST", {}))).resumen.replace(/\s*\[id \w+\]$/, ""));
    else if (accion === "cancelar") {
      if (!await confirmar(`¿Cancelar «${r.texto}»?`, { si: "Cancelarlo", no: "No", peligro: true })) return;
      await pedir(`/api/recordatorios/${id}/cancelar`, { method: "POST" });
    } else if (accion === "borrar") await pedir(`/api/recordatorios/${id}`, { method: "DELETE" });
    else if (accion === "editar") return abrirEditor(r);
    cargar();
  } catch (error) { avisar(error.message); }
});

// ---------------------------------------------------------------- mensajes programados

// Los WhatsApp que la persona pidió mandar más tarde (backend/mensajes_programados.py). Se
// programan hablándole a Jarvis; aquí se ven y se cancelan.
const ESTADO_MSG = { pendiente: "Esperando su hora", enviando: "Saliendo", enviado: "Enviado", fallido: "No salió",
  cancelado: "Cancelado", vencido: "Se pasó la hora" };

async function cargarMensajes() {
  try {
    const [p, h] = await Promise.all([pedir("/api/mensajes-programados"), pedir("/api/mensajes-programados?cuales=pasados")]);
    pintarMensajes(p.mensajes || [], h.mensajes || []);
  } catch (e) {
    $("mensajes").innerHTML = `<div class="r-vacio"><b>No se pudieron cargar</b><span>${esc(e.message)}</span></div>`;
  }
}

function itemMensaje(m) {
  const etiqueta = m.dudoso ? `<span class="r-etiqueta estado-dudoso">No sé si salió</span>`
    : `<span class="r-etiqueta estado-${esc(m.estado)}">${ESTADO_MSG[m.estado] || esc(m.estado)}</span>`;
  return `
    <li class="r-item ${m.estado === "pendiente" ? "manual" : "auto"}" data-id="${esc(m.id)}">
      <div class="r-cuando">${esc(m.cuando_legible)}</div>
      <div class="r-que">
        <div class="r-para">Para ${esc(m.destinatario)}</div>
        <div class="r-texto">${esc(m.texto)}</div>
        ${m.error ? `<div class="r-motivo">${esc(m.error)}</div>` : ""}
        <div class="r-etiquetas">${etiqueta}</div>
      </div>
      <div class="r-acciones">
        ${m.estado === "pendiente" ? `<button type="button" class="boton chico boton-peligro-texto" data-accion="cancelar-mensaje">Cancelar</button>` : ""}
      </div>
    </li>`;
}

function pintarMensajes(pendientes, pasados) {
  estado.mensajes = [...pendientes, ...pasados];
  let html = pendientes.length ? `<ul class="r-lista">${pendientes.map(itemMensaje).join("")}</ul>`
    : `<div class="r-vacio"><b>No hay mensajes esperando</b><span>Dile a Jarvis «mándale a Lucas en 4 horas que…».</span></div>`;
  if (pasados.length) html += `<h2 class="r-subtitulo">Últimos</h2><ul class="r-lista">${pasados.map(itemMensaje).join("")}</ul>`;
  $("mensajes").innerHTML = html;
  const texto = pendientes.slice(0, 15).map((m) => `- ${m.cuando_legible} a ${m.destinatario}: «${m.texto.slice(0, 120)}» [id ${m.id}]`).join("\n");
  estructura.contexto(pendientes.length ? `Mensajes de WhatsApp programados en pantalla:\n${texto}` : "", "Recordatorios");
}

$("mensajes").addEventListener("click", async (e) => {
  const boton = e.target.closest("button[data-accion=cancelar-mensaje]");
  if (!boton) return;
  const id = boton.closest(".r-item").dataset.id;
  const m = (estado.mensajes || []).find((x) => x.id === id);
  if (!m || !await confirmar(`¿Cancelar el mensaje para ${m.destinatario}?`, { si: "Cancelarlo", no: "No", peligro: true })) return;
  try {
    await pedir(`/api/mensajes-programados/${encodeURIComponent(id)}/cancelar`, { method: "POST" });
    avisar("Cancelado: ese mensaje ya no sale.");
  } catch (error) { avisar(error.message); }
  cargarMensajes();
});

// ---------------------------------------------------------------- crear

let relojPrevia = null;
function previa() {
  const cuando = $("nuevo-cuando").value.trim();
  $("nuevo-crear").disabled = !($("nuevo-texto").value.trim() && cuando);
  clearTimeout(relojPrevia);
  if (!cuando) { $("nuevo-previa").textContent = ""; return; }
  relojPrevia = setTimeout(async () => {
    try {
      const d = await pedir(`/api/recordatorios-interpretar?cuando=${encodeURIComponent(cuando)}`);
      const p = $("nuevo-previa");
      p.classList.toggle("mal", !d.entendido || d.pasado);
      p.textContent = !d.entendido ? "No entiendo esa hora todavía (prueba «mañana a las 9» o «en 20 minutos»)."
        : d.pasado ? `Eso ya pasó (${d.legible}).` : `→ ${d.legible}${$("nuevo-lugar").value.trim() ? " (con lugar: te aviso cuando sea hora de salir)" : ""}`;
    } catch { /* la vista previa no es importante */ }
  }, 250);
}
for (const id of ["nuevo-texto", "nuevo-cuando", "nuevo-lugar"]) $(id).addEventListener("input", previa);

$("nuevo").addEventListener("submit", async (e) => {
  e.preventDefault();
  const datos = { texto: $("nuevo-texto").value.trim(), cuando: $("nuevo-cuando").value.trim(), lugar: $("nuevo-lugar").value.trim() };
  $("nuevo-crear").disabled = true;
  try {
    const r = await pedir("/api/recordatorios", json("POST", datos));
    avisar(r.resumen.replace(/\s*\[id \w+\]$/, ""));
    $("nuevo").reset();
    $("nuevo-previa").textContent = "";
    if (estado.pestana !== "proximos") return elegir("proximos");
    cargar();
  } catch (error) { avisar(error.message); previa(); }
});

// ---------------------------------------------------------------- editar

function abrirEditor(r) {
  estado.editando = r;
  const f = $("editor-form");
  f.texto.value = r.texto;
  f.cuando.value = "";
  f.cuando.placeholder = `Igual: ${r.cuando_legible}`;
  f.lugar.value = r.lugar || "";
  $("editor-error").textContent = "";
  $("editor").showModal();
}
const cerrarEditor = () => $("editor").close();
$("editor-cerrar").addEventListener("click", cerrarEditor);
$("editor-cancelar").addEventListener("click", cerrarEditor);
$("editor-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const r = estado.editando;
  const cambio = { texto: f.texto.value.trim() };
  if (f.cuando.value.trim()) cambio.cuando = f.cuando.value.trim();
  if (f.lugar.value.trim() !== (r.lugar || "")) cambio.lugar = f.lugar.value.trim();
  try {
    const d = await pedir(`/api/recordatorios/${r.id}`, json("PATCH", cambio));
    cerrarEditor();
    avisar(d.resumen.replace(/\s*\[id \w+\]$/, ""));
    cargar();
  } catch (error) { $("editor-error").textContent = error.message; }
});

// ---------------------------------------------------------------- ajustes

function hace(iso) {
  const min = Math.round((Date.now() - new Date(iso)) / 60000);
  if (min < 1) return "hace un momento";
  if (min < 60) return `hace ${min} min`;
  const h = Math.round(min / 60);
  return h < 48 ? `hace ${h} h` : `hace ${Math.round(h / 24)} días`;
}

async function cargarAjustes() {
  try {
    const d = await pedir("/api/recordatorios-ajustes");
    estado.ajustes = d.ajustes;
    estado.lugares = d.lugares || [];
    pintarAjustes(d);
  } catch (e) { $("ajustes-error").textContent = e.message; }
}

function pintarLugares() {
  $("lugares").innerHTML = estado.lugares.length ? estado.lugares.map((l) => `
    <li data-id="${esc(l.id)}"><b>${esc(l.nombre)}</b><span>${esc(l.direccion || `${l.lat.toFixed(4)}, ${l.lon.toFixed(4)}`)}</span>
      <button type="button" class="boton chico boton-peligro-texto" data-borrar-lugar>Borrar</button></li>`).join("")
    : `<li class="r-nota">Todavía no guardaste ningún lugar.</li>`;
  $("lista-lugares").innerHTML = estado.lugares.map((l) => `<option value="${esc(l.nombre)}">`).join("");
  const sel = $("salida-defecto");
  const actual = estado.ajustes?.salida_defecto || "";
  sel.innerHTML = `<option value="">(ninguno: cuento el viaje si no sé)</option>`
    + estado.lugares.map((l) => `<option value="${esc(l.nombre)}">${esc(l.nombre)}</option>`).join("")
    + (actual && !estado.lugares.some((l) => l.nombre === actual) ? `<option value="${esc(actual)}">${esc(actual)} (todavía no guardado)</option>` : "");
  sel.value = actual;
}

async function pintarAjustes(d) {
  const f = $("ajustes");
  const a = d.ajustes;
  for (const [clave, valor] of Object.entries(a)) {
    const campo = f.elements[clave];
    if (!campo) continue;
    if (campo.type === "checkbox") campo.checked = !!valor;
    else campo.value = valor;
  }
  pintarLugares();
  $("mapas-nota").textContent = d.mapas?.con_trafico
    ? "Los tiempos de viaje salen de Google Maps con el tráfico del momento (se calculan cuando se acerca la hora de salir)."
    : "Los tiempos de viaje son un estimado conservador (sin tráfico ni buscador de direcciones): para los destinos usa tus lugares guardados, un enlace de Maps o coordenadas.";
  const u = d.ubicacion;
  let texto = a.compartir_ubicacion ? (u ? `Última ubicación: ${hace(u.cuando)} (${u.fuente === "telefono" ? "teléfono" : "navegador"}).` : "Todavía no llegó ninguna ubicación.") : "Apagado: Jarvis no guarda dónde estás.";
  const nativa = ubicacion.nativa();
  if (nativa && a.compartir_ubicacion) {
    try {
      const e = await nativa.estado();
      if (!e.permiso) texto += " Falta el permiso de ubicación del teléfono.";
      else if (!e.siempre) texto += " Con la app cerrada no se manda (falta «Permitir siempre»).";
      $("ubicacion-siempre").hidden = !e.permiso || e.siempre;
    } catch { /* APK sin el plugin */ }
  } else {
    $("ubicacion-siempre").hidden = true;
    // Fuera del APK (navegador, iPhone) no hay segundo plano: solo con Jarvis abierto.
    if (a.compartir_ubicacion) texto += " Desde el navegador (y en iPhone) solo se manda mientras Jarvis está abierto.";
  }
  $("ubicacion-estado").textContent = texto;
  $("ubicacion-enviar").disabled = !a.compartir_ubicacion;
}

async function guardarAjuste(clave, valor) {
  $("ajustes-error").textContent = "";
  try {
    const d = await pedir("/api/recordatorios-ajustes", json("PUT", { [clave]: valor }));
    estado.ajustes = d.ajustes;
    return true;
  } catch (e) { $("ajustes-error").textContent = e.message; return false; }
}

$("ajustes").addEventListener("change", async (e) => {
  const campo = e.target;
  if (!campo.name) return;
  const valor = campo.type === "checkbox" ? campo.checked : campo.type === "number" ? Number(campo.value) : campo.value;
  if (campo.name === "compartir_ubicacion") return cambiarCompartir(valor);
  if (await guardarAjuste(campo.name, valor)) avisar("Guardado.");
});

async function cambiarCompartir(encender) {
  if (encender) {
    if (!await guardarAjuste("compartir_ubicacion", true)) return;
    try {
      await ubicacion.sincronizarNativa(true);
      await ubicacion.enviar();
      avisar("Listo: Jarvis ya sabe más o menos dónde estás.");
    } catch (e) { avisar(e.message || "No se pudo leer la ubicación."); }
  } else {
    await guardarAjuste("compartir_ubicacion", false);
    await ubicacion.sincronizarNativa(false).catch(() => {});
    avisar("Apagado. Borré tu última ubicación.");
  }
  cargarAjustes();
}

$("ubicacion-enviar").addEventListener("click", async () => {
  try { avisar(await ubicacion.enviar() ? "Ubicación actualizada." : "Compartir ubicación está apagado."); cargarAjustes(); } catch (e) { avisar(e.message); }
});
$("ubicacion-siempre").addEventListener("click", async () => {
  try { await ubicacion.sincronizarNativa(true, { siempre: true }); } catch (e) { avisar(e.message || "Sin permiso."); }
  cargarAjustes();
});
$("ubicacion-borrar").addEventListener("click", async () => {
  if (!await confirmar("¿Borrar tu última ubicación y las direcciones buscadas? Los lugares guardados se quedan.", { si: "Borrar", peligro: true })) return;
  try { await pedir("/api/recordatorios-ubicacion", { method: "DELETE" }); avisar("Borrado."); cargarAjustes(); } catch (e) { avisar(e.message); }
});

// ---------------------------------------------------------------- lugares

let aqui = null;
$("lugar-aqui").addEventListener("click", async () => {
  try {
    aqui = await ubicacion.posicion();
    const f = $("lugar-nuevo");
    f.direccion.value = `${aqui.lat.toFixed(5)}, ${aqui.lon.toFixed(5)}`;
    if (!f.nombre.value) f.nombre.focus();
  } catch (e) { $("lugar-error").textContent = e.message; }
});

$("lugar-nuevo").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  $("lugar-error").textContent = "";
  try {
    await pedir("/api/recordatorios-lugares", json("POST", { nombre: f.nombre.value.trim(), direccion: f.direccion.value.trim() }));
    f.reset();
    aqui = null;
    avisar("Lugar guardado.");
    cargarAjustes();
  } catch (error) { $("lugar-error").textContent = error.message; }
});

$("lugares").addEventListener("click", async (e) => {
  if (!e.target.closest("[data-borrar-lugar]")) return;
  const li = e.target.closest("li");
  if (!await confirmar(`¿Borrar el lugar «${li.querySelector("b").textContent}»?`, { si: "Borrar", peligro: true })) return;
  try { await pedir(`/api/recordatorios-lugares/${li.dataset.id}`, { method: "DELETE" }); cargarAjustes(); } catch (error) { avisar(error.message); }
});

// ---------------------------------------------------------------- pestañas

function elegir(pestana) {
  estado.pestana = pestana;
  document.querySelectorAll(".r-pestana").forEach((b) => {
    const activa = b.dataset.pestana === pestana;
    b.classList.toggle("activa", activa);
    b.setAttribute("aria-selected", String(activa));
  });
  $("vista-lista").hidden = pestana === "ajustes" || pestana === "mensajes";
  $("vista-mensajes").hidden = pestana !== "mensajes";
  $("vista-ajustes").hidden = pestana !== "ajustes";
  cargar();
}
document.querySelectorAll(".r-pestana").forEach((b) => b.addEventListener("click", () => elegir(b.dataset.pestana)));

// Los lugares (para el autocompletado) y los minutos de posponer, una vez al abrir.
pedir("/api/recordatorios-ajustes").then((d) => { estado.ajustes = d.ajustes; estado.lugares = d.lugares || []; pintarLugares(); }).catch(() => {});
cargar();
setInterval(() => { if (document.visibilityState === "visible" && estado.pestana !== "ajustes") cargar(); }, 60000);
