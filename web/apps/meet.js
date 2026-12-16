/* Meet dentro de Jarvis (/apps/meet): las próximas videollamadas de la persona (Google
   Calendar y Outlook: Meet, Teams o Zoom), entrar con un toque, copiar el enlace y crear
   un Google Meet o un Teams (Outlook) ahora o para luego. Google no deja meter Meet en un marco, así que en la
   computadora se abre en una ventanita aparte y en el teléfono en la app de Meet o el
   navegador. Lo grabado por el bot sigue en la pestaña Reuniones. */

import { enEstructura } from "./comun.js";
import { confirmar } from "/dialogo.js";

const estructura = enEstructura("meet", { refrescar: () => cargar(true), abrir: (id) => elegir(id, true) });

const $ = (id) => document.getElementById(id);
const API = "/api/apps/meet";
const PLATAFORMAS = { meet: "Google Meet", teams: "Microsoft Teams", zoom: "Zoom", video: "Videollamada" };
const RESPUESTAS = { si: "Va", no: "No va", quizas: "Quizás", pendiente: "Sin responder" };

const estado = { reuniones: [], elegida: null, google: false, outlook: false, grabar: false, cargando: false, cargada: false,
  plataformas: [] };   // con que puede crear: "meet" (Google) y/o "teams" (Outlook)
const CLAVE_CON = "jarvis-meet-con";   // la ultima que eligio, si tiene las dos
const NOMBRE_CON = { meet: "Google Meet", teams: "Microsoft Teams" };

/** Con que se crea por defecto: la ultima que eligio, si todavia la tiene; si no, la primera. */
function conPorDefecto() {
  const guardada = localStorage.getItem(CLAVE_CON);
  return estado.plataformas.includes(guardada) ? guardada : estado.plataformas[0] || "meet";
}
const abiertas = new Map();   // enlace -> ventana: volver a tocar «Unirme» la trae al frente, no la recarga

// ---------------------------------------------------------------- utilidades

const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function enLaApp() {
  try { return !!window.top.Capacitor?.isNativePlatform?.(); } catch { return false; }
}
const enCelular = () => enLaApp() || matchMedia("(max-width: 900px), (pointer: coarse)").matches;
// En el APK, Capacitor manda a Chrome (o a la app de Meet) lo que sale del marco de arriba.
const destino = () => (enLaApp() ? "_top" : "_blank");

const hora = (d) => d.toLocaleTimeString("es", { hour: "numeric", minute: "2-digit" });
const mismoDia = (a, b) => a.toDateString() === b.toDateString();

function nombreDelDia(d) {
  const hoy = new Date();
  const manana = new Date(hoy.getFullYear(), hoy.getMonth(), hoy.getDate() + 1);
  if (mismoDia(d, hoy)) return "Hoy";
  if (mismoDia(d, manana)) return "Mañana";
  const texto = d.toLocaleDateString("es", { weekday: "long", day: "numeric", month: "long" });
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}

/** {texto, clase}: «En curso», «Empieza en 5 min», «Hoy a las 3:00 p. m.»... */
function cuando(r) {
  const ahora = Date.now();
  const ini = new Date(r.inicio), fin = new Date(r.fin);
  if (ahora >= ini && ahora < fin) return { texto: `En curso · termina ${hora(fin)}`, clase: "en-curso" };
  const minutos = Math.round((ini - ahora) / 60000);
  if (minutos <= 1) return { texto: "Empieza ya", clase: "pronto" };
  if (minutos < 60) return { texto: `Empieza en ${minutos} min`, clase: "pronto" };
  return { texto: `${nombreDelDia(ini)} a las ${hora(ini)}`, clase: "" };
}

const enCurso = (r) => Date.now() >= new Date(r.inicio) && Date.now() < new Date(r.fin);
const sinProtocolo = (url) => url.replace(/^https?:\/\//, "").replace(/\?.*$/, "");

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
  if (r.status === 409 && datos.conectar && !estado.outlook) { mostrarConectar(datos.reconectar, datos.error); throw new Error(datos.error); }
  if (!r.ok) throw new Error(datos.error || datos.mensaje || `Error ${r.status}`);
  return datos;
}
const json = (metodo, cuerpo) => ({ method: metodo, headers: { "content-type": "application/json" }, body: JSON.stringify(cuerpo) });

function mostrarConectar(reconectar, mensaje) {
  $("conectar").hidden = false;
  if (reconectar) {
    $("conectar-texto").textContent = "Jarvis todavía no puede ver tu calendario. Toca Agregar permisos y, en Google, marca la casilla del calendario.";
    $("conectar-boton").textContent = "Agregar permisos";
  } else if (mensaje) {
    $("conectar-texto").textContent = mensaje;
  }
}

// ---------------------------------------------------------------- la ventanita

function medidas() {
  const ancho = Math.min(1280, Math.max(720, Math.round(screen.availWidth * 0.6)));
  const alto = Math.min(880, Math.max(520, Math.round(screen.availHeight * 0.85)));
  const izquierda = (screen.availLeft || 0) + Math.max(0, screen.availWidth - ancho - 24);
  const arriba = (screen.availTop || 0) + Math.max(0, Math.round((screen.availHeight - alto) / 2));
  return `popup=yes,width=${ancho},height=${alto},left=${izquierda},top=${arriba}`;
}

/** Abre una ventanita vacía ya (en el toque, para que el navegador no la bloquee) y la
    devuelve para mandarla al enlace cuando exista. Null en el teléfono o si la bloquean. */
function ventanaNueva(texto = "") {
  if (enCelular()) return null;
  const w = window.open("about:blank", `jarvis-meet-${Date.now()}`, medidas());
  if (!w) return null;
  try {
    w.opener = null;
    w.document.title = texto || "Meet";
    w.document.body.style.cssText = "margin:0;height:100vh;display:grid;place-items:center;background:#0a0a0b;color:#8b8b94;font:15px Inter,system-ui,sans-serif";
    w.document.body.textContent = texto;
  } catch { /* nada: igual sirve */ }
  return w;
}

/** Entrar: en la computadora, la ventanita (si ya estaba abierta, solo al frente). */
function entrar(url, ventana = null) {
  const abierta = abiertas.get(url);
  if (abierta && !abierta.closed) { ventana?.close(); abierta.focus(); return; }
  const w = ventana || ventanaNueva();
  if (!w) { window.open(url, destino()); return; }
  w.location.replace(url);
  w.focus();
  abiertas.set(url, w);
}

function enlaceUnirme(r, clase) {
  return `<a class="${clase}" href="${esc(r.enlace)}" target="${destino()}" rel="noopener" data-unirme="${esc(r.enlace)}">Unirme</a>`;
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-unirme]");
  if (!a || enCelular()) return;   // en el teléfono el enlace hace lo suyo (abre la app de Meet)
  e.preventDefault();
  entrar(a.dataset.unirme);
});

async function copiar(texto) {
  try {
    await navigator.clipboard.writeText(texto);
  } catch {
    const t = document.createElement("textarea");
    t.value = texto;
    t.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(t);
    t.select();
    document.execCommand("copy");
    t.remove();
  }
  avisar("Enlace copiado");
}

// ---------------------------------------------------------------- lista

function filaDeReunion(r) {
  const li = document.createElement("li");
  const c = cuando(r);
  li.className = "m-fila" + (r.id === estado.elegida ? " activa" : "") + (c.clase ? ` ${c.clase}` : "");
  const ini = new Date(r.inicio), fin = new Date(r.fin);
  const gente = r.invitados.length ? ` · ${r.invitados.length} ${r.invitados.length === 1 ? "invitado" : "invitados"}` : "";
  li.innerHTML = `
    <button type="button" class="m-fila-texto" aria-current="${r.id === estado.elegida}">
      <span class="m-fila-hora">${esc(hora(ini))}<span> – ${esc(hora(fin))}</span></span>
      <span class="m-fila-titulo">${esc(r.titulo)}</span>
      <span class="m-fila-sub"><span class="punto ${esc(r.plataforma)}" aria-hidden="true"></span>${esc(PLATAFORMAS[r.plataforma] || "Videollamada")}${esc(gente)}${c.clase ? ` · <b>${esc(c.texto)}</b>` : ""}</span>
    </button>
    ${enlaceUnirme(r, "boton boton-chico" + (c.clase ? " boton-azul" : ""))}`;
  li.querySelector(".m-fila-texto").addEventListener("click", () => elegir(r.id, true));
  return li;
}

function pintarLista() {
  const caja = $("lista");
  caja.innerHTML = "";
  if (!estado.reuniones.length) {
    caja.innerHTML = `<div class="m-vacio"><b>Sin videollamadas</b>No tienes reuniones con enlace en los próximos 7 días.${estado.plataformas.length ? " Crea una con «Nueva reunión»." : ""}</div>`;
    return;
  }
  let dia = null, ul = null;
  for (const r of estado.reuniones) {
    const ini = new Date(r.inicio);
    const etiqueta = enCurso(r) ? "Ahora" : nombreDelDia(ini);
    if (etiqueta !== dia) {
      dia = etiqueta;
      caja.insertAdjacentHTML("beforeend", `<h3 class="m-dia">${esc(etiqueta)}</h3>`);
      ul = document.createElement("ul");
      ul.className = "m-filas";
      caja.appendChild(ul);
    }
    ul.appendChild(filaDeReunion(r));
  }
}

// ---------------------------------------------------------------- detalle

function elegida() { return estado.reuniones.find((r) => r.id === estado.elegida) || null; }

/** El bot de Jarvis solo entra a Google Meet (y solo si este Jarvis lo tiene). */
const puedeGrabar = (r) => estado.grabar && r.plataforma === "meet";

function pintarDetalle() {
  const r = elegida();
  const caja = $("detalle");
  if (!r) { caja.hidden = true; caja.innerHTML = ""; return; }
  caja.hidden = false;
  const c = cuando(r);
  const ini = new Date(r.inicio), fin = new Date(r.fin);
  const fecha = `${nombreDelDia(ini)} · ${hora(ini)} – ${hora(fin)}`;
  const gente = r.invitados.map((p) => `
      <li><span class="m-avatar" aria-hidden="true">${esc((p.nombre || p.correo || "?").trim().charAt(0).toUpperCase())}</span>
        <span class="m-persona"><b>${esc(p.nombre || p.correo)}</b>${p.nombre && p.correo ? `<span>${esc(p.correo)}</span>` : ""}</span>
        <span class="m-respuesta ${esc(p.estado)}">${esc(RESPUESTAS[p.estado] || "")}</span></li>`).join("");
  const organiza = r.soy_organizador ? "La organizas tú." : r.organizador ? `La organiza ${r.organizador}.` : "";
  caja.innerHTML = `
    <div class="m-tarjeta ${esc(c.clase)}">
      <p class="m-estado">${esc(c.texto)}</p>
      <h2>${esc(r.titulo)}</h2>
      <p class="m-fecha">${esc(fecha)}</p>
      <p class="m-donde"><span class="punto ${esc(r.plataforma)}" aria-hidden="true"></span>${esc(PLATAFORMAS[r.plataforma] || "Videollamada")} · <span class="m-url">${esc(sinProtocolo(r.enlace))}</span></p>
      <div class="m-botones">
        ${enlaceUnirme(r, "boton boton-grande boton-azul")}
        <button type="button" class="boton" data-accion="copiar">Copiar enlace</button>
        ${puedeGrabar(r) ? '<button type="button" class="boton" data-accion="grabar" title="El bot de Jarvis entra, graba y deja el resumen en Reuniones">Grabar con Jarvis</button>' : ""}
      </div>
      ${r.invitados.length ? `<h3 class="m-sub">Invitados (${r.invitados.length})</h3><ul class="m-gente">${gente}</ul>` : ""}
      ${organiza ? `<p class="nota">${esc(organiza)}</p>` : ""}
      ${r.descripcion ? `<p class="m-descripcion">${esc(r.descripcion)}</p>` : ""}
      <div class="m-pie">
        <button type="button" class="boton-texto" data-accion="jarvis">Pregúntale a Jarvis</button>
        ${r.en_calendario ? `<a class="boton-texto" href="${esc(r.en_calendario)}" target="${destino()}" rel="noopener">${r.origen === "outlook" ? "Abrir en Outlook" : "Abrir en Google Calendar"}</a>` : ""}
      </div>
    </div>`;
  caja.querySelector('[data-accion="copiar"]').addEventListener("click", () => copiar(r.enlace));
  caja.querySelector('[data-accion="grabar"]')?.addEventListener("click", (e) => grabar(r, e.currentTarget));
  caja.querySelector('[data-accion="jarvis"]').addEventListener("click", () => {
    contarAJarvis();
    parent.postMessage({ tipo: "atajo-jarvis" }, location.origin);
  });
}

function elegir(id, mover = false) {
  if (!estado.reuniones.some((r) => r.id === id)) return;
  estado.elegida = id;
  pintarLista();
  pintarDetalle();
  contarAJarvis();
  if (mover && enCelular()) $("detalle").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
}

async function grabar(r, boton) {
  boton.disabled = true;
  try {
    const { mensaje } = await pedir("/grabar", json("POST", { enlace: r.enlace, titulo: r.titulo, inicio: r.inicio, fin: r.fin }));
    avisar(mensaje);
  } catch (error) {
    avisar(error.message);
  } finally {
    boton.disabled = false;
  }
}

// ---------------------------------------------------------------- contexto para Jarvis

function contarAJarvis() {
  const r = elegida();
  if (!r) {
    estructura.contexto(estado.cargada ? "Meet: mirando sus próximas videollamadas (no tiene ninguna en 7 días)." : "", "Meet");
    return;
  }
  const ini = new Date(r.inicio), fin = new Date(r.fin);
  const gente = r.invitados.map((p) => (p.nombre ? `${p.nombre} <${p.correo || ""}>` : p.correo)).join(", ");
  const origen = r.origen === "google" ? `Google Calendar, evento id ${r.id} del calendario ${r.calendario}` : `calendario de Outlook, evento id ${r.id}`;
  estructura.contexto(`Meet: videollamada «${r.titulo}» (${origen}), ${nombreDelDia(ini)} ${hora(ini)}–${hora(fin)}`
    + `, ${PLATAFORMAS[r.plataforma] || "videollamada"}, enlace ${r.enlace}`
    + (gente ? `. Invitados: ${gente}` : ". Sin invitados")
    + (r.soy_organizador ? ". La organiza la persona." : r.organizador ? `. La organiza ${r.organizador}.` : ".")
    + ` Tiene ${estado.reuniones.length} videollamada(s) en los próximos 7 días.`, r.titulo);
}

// ---------------------------------------------------------------- cargar

async function cargar(callado = false) {
  if (estado.cargando) return;
  estado.cargando = true;
  if (!callado && !estado.reuniones.length) $("lista").innerHTML = '<div class="m-vacio">Cargando…</div>';
  try {
    const datos = await pedir("/reuniones");
    estado.reuniones = datos.reuniones || [];
    estado.cargada = true;
    $("avisos").hidden = !(datos.avisos || []).length;
    $("avisos").textContent = (datos.avisos || []).join(" · ");
    if (!estado.reuniones.some((r) => r.id === estado.elegida)) estado.elegida = estado.reuniones[0]?.id || null;
    pintarLista();
    pintarDetalle();
    contarAJarvis();
  } catch (error) {
    if ($("conectar").hidden && !callado) $("lista").innerHTML = `<div class="m-vacio">${esc(error.message)}</div>`;
  } finally {
    estado.cargando = false;
  }
}

function agregar(r) {
  estado.reuniones = [...estado.reuniones.filter((x) => x.id !== r.id), r].sort((a, b) => new Date(a.inicio) - new Date(b.inicio));
  elegir(r.id, true);
}

// ---------------------------------------------------------------- crear

function sinCuenta() {
  if (estado.plataformas.length) return false;
  avisar("Para crear una reunión conecta tu Google (con la casilla del calendario) o tu Outlook en Integraciones.");
  return true;
}

/** Lo que volvio al crear: con enlace, a la lista y a la ventanita; sin enlace (p. ej. una
    cuenta de Microsoft sin Teams), el aviso tal cual, sin inventar un enlace. */
function alCrear(r, ventana, aviso) {
  if (!r.enlace) {
    ventana?.close();
    avisar(r.aviso || "Se creó el evento, pero sin enlace de videollamada.");
    cargar(true);
    return;
  }
  agregar(r);
  if (ventana) entrar(r.enlace, ventana);
  if (aviso) avisar(aviso);
}

$("btn-ahora").addEventListener("click", async () => {
  if (sinCuenta()) return;
  const ventana = ventanaNueva("Creando la reunión…");
  $("btn-ahora").disabled = true;
  try {
    const r = await pedir("/reuniones", json("POST", { con: conPorDefecto() }));
    alCrear(r, ventana, ventana ? "" : "Reunión creada: toca Unirme para entrar.");
  } catch (error) {
    ventana?.close();
    avisar(error.message);
  } finally {
    $("btn-ahora").disabled = false;
  }
});

const dialogo = $("nueva");
const formulario = $("nueva-form");

function esLuego() { return formulario.cuando.value === "luego"; }

function revisarFormulario() {
  const luego = esLuego();
  $("cuando-luego").hidden = !luego;
  const hay = !!formulario.invitados.value.trim();
  $("nueva-crear").textContent = hay ? (luego ? "Crear e invitar" : "Crear, invitar y entrar") : (luego ? "Crear" : "Crear y entrar");
  const con = estado.plataformas.length > 1 ? formulario.con.value : conPorDefecto();
  $("nueva-nota").textContent = hay
    ? `Les llega la invitación por correo, con el enlace de ${con === "teams" ? "Teams" : "Meet"}.`
    : "Sin invitados, la reunión es solo para ti: compartes el enlace como quieras.";
}

function valorLocal(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

$("btn-nueva").addEventListener("click", () => {
  if (sinCuenta()) return;
  formulario.reset();
  $("nueva-con").hidden = estado.plataformas.length < 2;
  formulario.con.value = conPorDefecto();
  const proxima = new Date(Date.now() + 60 * 60000);
  proxima.setMinutes(proxima.getMinutes() < 30 ? 30 : 60, 0, 0);
  formulario.inicio.value = valorLocal(proxima);
  $("nueva-error").textContent = "";
  revisarFormulario();
  dialogo.showModal();
  formulario.titulo.focus();
});
formulario.addEventListener("input", revisarFormulario);
formulario.addEventListener("change", revisarFormulario);
const cerrarDialogo = () => { cerrarSugerencias(); if (dialogo.open) dialogo.close(); };
$("nueva-cerrar").addEventListener("click", cerrarDialogo);
$("nueva-cancelar").addEventListener("click", cerrarDialogo);
dialogo.addEventListener("click", (e) => { if (e.target === dialogo) cerrarDialogo(); });

formulario.addEventListener("submit", async (e) => {
  e.preventDefault();
  const error = $("nueva-error");
  error.textContent = "";
  const invitados = formulario.invitados.value.split(",").map((x) => x.trim()).filter(Boolean);
  const malo = invitados.find((x) => !/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(x));
  if (malo) { error.textContent = `«${malo}» no es un correo: elige a la persona de la lista o escribe su correo.`; return; }
  const luego = esLuego();
  const con = estado.plataformas.length > 1 ? formulario.con.value : conPorDefecto();
  if (estado.plataformas.length > 1) localStorage.setItem(CLAVE_CON, con);
  let inicio = "";
  if (luego) {
    const d = new Date(formulario.inicio.value);
    if (!formulario.inicio.value || Number.isNaN(d.getTime())) { error.textContent = "Elige el día y la hora."; return; }
    if (d < Date.now() - 5 * 60000) { error.textContent = "Esa hora ya pasó."; return; }
    inicio = d.toISOString();
  }
  // Invitar a otras personas les manda un correo: se pregunta una sola vez.
  if (invitados.length && !(await confirmar(`Se le manda la invitación por correo a ${invitados.join(", ")}. ¿Crear la reunión?`, { si: "Crear e invitar" }))) return;
  const ventana = luego ? null : ventanaNueva("Creando la reunión…");
  $("nueva-crear").disabled = true;
  try {
    const r = await pedir("/reuniones", json("POST", {
      titulo: formulario.titulo.value.trim(), inicio, minutos: Number(formulario.minutos.value), invitados, con,
    }));
    cerrarDialogo();
    alCrear(r, ventana, invitados.length ? "Reunión creada y invitación enviada." : luego ? "Reunión creada en tu calendario." : "Reunión creada.");
  } catch (fallo) {
    ventana?.close();
    error.textContent = fallo.message;
  } finally {
    $("nueva-crear").disabled = false;
  }
});

// ---------------------------------------------------------------- sugerencias de invitados (contactos de Google)
// Como el Para del correo: se busca lo que va después de la última coma. Sin el permiso de
// contactos no sale nada y el campo funciona igual con correos escritos a mano.

const sugerir = { caja: null, lista: [], marcado: -1, reloj: null, pedido: 0 };
const campoInvitados = $("nueva-invitados");

function cerrarSugerencias() {
  sugerir.caja?.remove();
  Object.assign(sugerir, { caja: null, lista: [], marcado: -1 });
}
function elegirSugerencia(i) {
  const c = sugerir.lista[i];
  if (!c) return;
  const corte = campoInvitados.value.lastIndexOf(",");
  campoInvitados.value = (corte >= 0 ? `${campoInvitados.value.slice(0, corte + 1)} ` : "") + `${c.correo}, `;
  cerrarSugerencias();
  campoInvitados.focus();
  revisarFormulario();
}
function marcarSugerencia(i) {
  sugerir.marcado = i;
  sugerir.caja?.querySelectorAll("li").forEach((li, n) => li.classList.toggle("marcada", n === i));
}
async function buscarSugerencias() {
  const q = campoInvitados.value.slice(campoInvitados.value.lastIndexOf(",") + 1).trim();
  if (q.length < 2) { cerrarSugerencias(); return; }
  const n = ++sugerir.pedido;
  let datos = { contactos: [] };
  try { datos = await (await fetch(`/api/apps/correo/contactos?q=${encodeURIComponent(q)}`)).json(); } catch { /* sin red: nada */ }
  if (n !== sugerir.pedido || document.activeElement !== campoInvitados) return;
  cerrarSugerencias();
  const lista = datos.contactos || [];
  if (!lista.length) return;
  const caja = document.createElement("ul");
  caja.className = "sugerencias";
  caja.setAttribute("role", "listbox");
  lista.forEach((c, i) => {
    const li = document.createElement("li");
    li.setAttribute("role", "option");
    li.innerHTML = `<b>${esc(c.nombre || c.correo)}</b><span>${esc(c.correo)}</span>`;
    li.addEventListener("pointerdown", (e) => { e.preventDefault(); elegirSugerencia(i); });
    caja.appendChild(li);
  });
  campoInvitados.closest(".campo").appendChild(caja);
  Object.assign(sugerir, { caja, lista, marcado: -1 });
}
campoInvitados.addEventListener("input", () => {
  clearTimeout(sugerir.reloj);
  sugerir.reloj = setTimeout(buscarSugerencias, 200);
});
campoInvitados.addEventListener("keydown", (e) => {
  if (!sugerir.caja) return;
  const total = sugerir.lista.length;
  if (e.key === "ArrowDown") { e.preventDefault(); marcarSugerencia((sugerir.marcado + 1) % total); }
  else if (e.key === "ArrowUp") { e.preventDefault(); marcarSugerencia((sugerir.marcado - 1 + total) % total); }
  else if ((e.key === "Enter" || e.key === "Tab") && sugerir.marcado >= 0) { e.preventDefault(); elegirSugerencia(sugerir.marcado); }
  else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cerrarSugerencias(); }
});
campoInvitados.addEventListener("blur", () => setTimeout(cerrarSugerencias, 150));

// ---------------------------------------------------------------- arranque

$("btn-recargar").addEventListener("click", async () => {
  $("btn-recargar").classList.add("girando");
  await cargar(true);
  $("btn-recargar").classList.remove("girando");
});

async function arrancar() {
  try {
    const datos = await (await fetch(API + "/estado")).json();
    Object.assign(estado, { google: !!datos.google, outlook: !!datos.outlook, grabar: !!datos.grabar, plataformas: datos.plataformas || [] });
    if (!datos.conectado) { mostrarConectar(datos.reconectar, datos.mensaje); return; }
    $("cuenta").textContent = datos.cuenta || "";
    $("titulo").textContent = estado.plataformas.length > 1 ? "Meet y Teams" : estado.plataformas[0] === "teams" ? "Teams" : "Meet";
    $("btn-ahora").title = estado.plataformas.length
      ? `Una videollamada de ${NOMBRE_CON[conPorDefecto()]} solo para ti, ya`
      : "Conecta tu Google o tu Outlook para crear una reunión";
    await cargar();
    // Las etiquetas («empieza en 5 min») al día cada 30 s; la lista, cada 2 min si se ve.
    setInterval(() => {
      if (dialogo.open) return;
      const foco = document.activeElement;   // sin robarle el foco a quien usa el teclado
      if (!$("lista").contains(foco)) pintarLista();
      if (!$("detalle").contains(foco)) pintarDetalle();
    }, 30000);
    setInterval(() => { if (!dialogo.open && document.visibilityState === "visible") cargar(true); }, 120000);
  } catch (error) {
    $("lista").innerHTML = `<div class="m-vacio">${esc(error.message)}</div>`;
  }
}

/** Al volver a la vista (después de conectar en el navegador) se revisa la conexión. */
document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState !== "visible" || $("conectar").hidden) return;
  try {
    const datos = await (await fetch(API + "/estado")).json();
    if (datos.conectado) location.reload();
  } catch { /* sin red: se revisa la próxima vez */ }
});

arrancar();
