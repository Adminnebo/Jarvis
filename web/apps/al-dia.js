/* «Al día» (/apps/al-dia): el resumen que Jarvis arma solo cada mañana (Jarvis pasivo).
   Muestra el ultimo, los anteriores, «Generar ahora», 👍/👎 (queda en la memoria de la
   persona) y los ajustes: horas, dias, zona, que mira y por donde llega. Todo por
   /api/al-dia (rutas_al_dia.py). */

import { enEstructura } from "./comun.js";

const estructura = enEstructura("aldia", { refrescar: () => cargar(true), abrir: (id) => mostrar(id),
  atras: () => { if ($("ajustes").hidden) return false; cerrarAjustes(); return true; } });

const $ = (id) => document.getElementById(id);
const API = "/api/al-dia";
const DIAS = [[1, "Lun"], [2, "Mar"], [3, "Mié"], [4, "Jue"], [5, "Vie"], [6, "Sáb"], [7, "Dom"]];
const NOMBRE_DIA = { 1: "lunes", 2: "martes", 3: "miércoles", 4: "jueves", 5: "viernes", 6: "sábado", 7: "domingo" };
const ZONAS = ["America/Santo_Domingo", "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles",
  "America/Bogota", "America/Mexico_City", "America/Caracas", "America/Lima", "America/Argentina/Buenos_Aires",
  "America/Sao_Paulo", "Europe/Madrid", "UTC"];

const estado = { datos: null, abierto: null, generando: false };

// ---------------------------------------------------------------- utilidades

const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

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
  if (!r.ok) throw new Error(datos.error || `Error ${r.status}`);
  return datos;
}
const json = (metodo, cuerpo) => ({ method: metodo, headers: { "content-type": "application/json" }, body: JSON.stringify(cuerpo) });

function fecha(iso) {
  return new Date(iso).toLocaleString("es", { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

function listaDeDias(dias) {
  if (dias.length === 7) return "todos los días";
  if (dias.join() === "1,2,3,4,5") return "de lunes a viernes";
  if (dias.join() === "1,2,3,4,5,6") return "de lunes a sábado";
  return dias.map((d) => NOMBRE_DIA[d]).join(", ");
}

function pintarCuando() {
  const { ajustes } = estado.datos;
  $("cuando").textContent = ajustes.activo
    ? `Te llega solo a las ${ajustes.horas.join(", ")}, ${listaDeDias(ajustes.dias)}.`
    : "Apagado: solo cuando tocas Generar ahora.";
}

// ---------------------------------------------------------------- cargar

async function cargar(callado = false) {
  try {
    estado.datos = await pedir("");
  } catch (error) {
    if (!callado) $("resumen").innerHTML = `<div class="d-vacio">${esc(error.message)}</div>`;
    return;
  }
  pintarCuando();
  pintarAnteriores();
  const ultimo = estado.datos.resumenes[0];
  const sigue = estado.datos.resumenes.find((r) => r.id === estado.abierto);
  mostrar((sigue || ultimo)?.id || null);
  $("btn-generar").disabled = estado.datos.manuales_hoy >= estado.datos.max_manuales;
}

function pintarAnteriores() {
  const lista = estado.datos.resumenes;
  $("antes-caja").hidden = lista.length < 2;
  $("antes").innerHTML = "";
  for (const r of lista) {
    const li = document.createElement("li");
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.id = r.id;
    b.innerHTML = `<time></time><span></span>`;
    b.querySelector("time").textContent = fecha(r.creado);
    b.querySelector("span").textContent = r.titulo + (r.origen === "manual" ? " · a mano" : "");
    b.addEventListener("click", () => { mostrar(r.id); $("resumen").scrollIntoView({ behavior: "smooth", block: "start" }); });
    li.appendChild(b);
    $("antes").appendChild(li);
  }
}

// ---------------------------------------------------------------- el resumen

function mostrar(id) {
  const r = estado.datos?.resumenes.find((x) => x.id === id);
  estado.abierto = r?.id || null;
  document.querySelectorAll("#antes button").forEach((b) => b.setAttribute("aria-current", String(b.dataset.id === estado.abierto)));
  const caja = $("resumen");
  if (!r) {
    caja.innerHTML = `<div class="d-vacio"><b>Todavía no hay resúmenes</b>
      <span>Jarvis te arma uno a la hora que elijas con tus reuniones, tareas, correos importantes y WhatsApp pendientes. Toca Generar ahora para ver el de hoy.</span></div>`;
    estructura.contexto("", "");
    return;
  }
  const d = r.detalle || {};
  caja.innerHTML = `
    <div class="d-fecha"><time>${esc(fecha(r.creado))}</time>${r.origen === "manual" ? '<span class="d-etiqueta">Generado a mano</span>' : ""}</div>
    <h2 class="d-titulo">${esc(r.titulo)}</h2>
    <p class="d-texto">${esc(r.texto)}</p>
    ${r.faltan?.length ? `<p class="d-faltan">No pude mirar: ${r.faltan.map(esc).join(" · ")}</p>` : ""}
    <div id="secciones"></div>
    <div class="d-voto">
      <span>¿Te sirvió?</span>
      <button type="button" class="d-pulgar" data-voto="1" aria-pressed="${r.voto === 1}" aria-label="Me sirvió">👍</button>
      <button type="button" class="d-pulgar" data-voto="-1" aria-pressed="${r.voto === -1}" aria-label="No me sirvió">👎</button>
      <form class="d-comentario" hidden>
        <input name="comentario" maxlength="300" placeholder="¿Qué le cambio? (opcional) Ej.: no me pongas los WhatsApp de grupos">
        <button class="boton" type="submit">Guardar</button>
      </form>
    </div>`;
  const secciones = caja.querySelector("#secciones");
  seccion(secciones, "Reuniones", d.reuniones, (x) => ({
    hora: x.hora, titulo: x.titulo,
    sub: [x.con?.length ? `con ${x.con.join(", ")}${x.mas ? ` y ${x.mas} más` : ""}` : "", x.video ? "videollamada" : ""].filter(Boolean).join(" · "),
    ir: { vista: "calendario" },
  }));
  seccion(secciones, "Tareas", d.tareas, (x) => ({
    hora: x.vencida ? "vencida" : "hoy", titulo: x.titulo, sub: x.lista,
    marca: x.vencida ? ["rojo", `venció el ${x.vence}`] : null, ir: { vista: "tareas" },
  }));
  seccion(secciones, "Correos importantes sin responder", d.correos, (x) => ({
    hora: x.app === "outlook" ? "Outlook" : "Gmail", titulo: `${x.de} · ${x.asunto || "(sin asunto)"}`,
    sub: x.motivo || x.resumen,
    marca: x.antes_de ? ["ambar", `responder antes de ${x.antes_de}`] : x.responder ? ["azul", "pide respuesta"] : null,
    ir: x.hilo ? { vista: "correo", id: x.hilo } : { vista: "correo" },
  }));
  seccion(secciones, "WhatsApp sin ver", d.whatsapp, (x) => ({
    hora: "", titulo: x.de, sub: x.resumen, ir: x.hilo ? { vista: "whatsapp", id: x.hilo } : { vista: "whatsapp" },
  }));
  caja.querySelectorAll(".d-pulgar").forEach((b) => b.addEventListener("click", () => votar(r, Number(b.dataset.voto))));
  caja.querySelector(".d-comentario").addEventListener("submit", (e) => {
    e.preventDefault();
    const voto = r.voto || -1;
    votar(r, voto, e.target.comentario.value.trim(), true);
  });
  estructura.contexto(`Al día: resumen del ${fecha(r.creado)}, «${r.titulo}»: ${r.texto}`, `Al día · ${r.titulo}`);
  if (r.entrega_id && r === estado.datos.resumenes[0]) fetch(`${API}/${encodeURIComponent(r.id)}/visto`, { method: "POST" }).catch(() => {});
}

function seccion(caja, titulo, items, formato) {
  if (!items?.length) return;
  const s = document.createElement("section");
  s.className = "d-seccion";
  s.innerHTML = `<h3>${esc(titulo)}</h3><ul class="d-items"></ul>`;
  for (const x of items) {
    const f = formato(x);
    const li = document.createElement("li");
    const b = document.createElement("button");
    b.type = "button";
    b.className = "d-item";
    b.innerHTML = `<span class="d-hora">${esc(f.hora)}</span><span class="d-cuerpo"><span>${esc(f.titulo)}</span>`
      + (f.sub ? `<span class="d-sub">${esc(f.sub)}</span>` : "")
      + (f.marca ? `<span class="d-marca ${f.marca[0]}">${esc(f.marca[1])}</span>` : "") + "</span>";
    b.addEventListener("click", () => parent.postMessage({ tipo: "ir", ...f.ir }, location.origin));
    li.appendChild(b);
    s.querySelector("ul").appendChild(li);
  }
  caja.appendChild(s);
}

async function votar(r, voto, comentario = "", conComentario = false) {
  try {
    const { resumen } = await pedir(`/${encodeURIComponent(r.id)}/voto`, json("POST", { voto, comentario }));
    Object.assign(r, resumen);
    document.querySelectorAll(".d-pulgar").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.voto) === resumen.voto)));
    const form = document.querySelector(".d-comentario");
    if (conComentario) {
      form.hidden = true;
      avisar("Gracias: lo tengo en cuenta para los próximos.");
    } else {
      form.hidden = false;
      form.comentario.focus();
      avisar(voto === 1 ? "Anotado. Si quieres, dime qué le cambio." : "Anotado. Dime qué le cambio y lo tengo en cuenta.");
    }
  } catch (error) {
    avisar(error.message);
  }
}

async function generar() {
  if (estado.generando) return;
  estado.generando = true;
  const b = $("btn-generar");
  b.disabled = true;
  b.classList.add("girando");
  b.textContent = "Armando…";
  try {
    const { resumen } = await pedir("/generar", { method: "POST" });
    estado.abierto = resumen.id;
    await cargar(true);
  } catch (error) {
    avisar(error.message);
  } finally {
    estado.generando = false;
    b.classList.remove("girando");
    b.textContent = "Generar ahora";
    b.disabled = estado.datos ? estado.datos.manuales_hoy >= estado.datos.max_manuales : false;
  }
}

// ---------------------------------------------------------------- ajustes

function filaDeHora(valor) {
  const div = document.createElement("div");
  div.className = "d-hora-campo";
  div.innerHTML = `<input type="time" required aria-label="Hora del resumen"><button type="button" aria-label="Quitar esta hora">✕</button>`;
  div.querySelector("input").value = valor;
  div.querySelector("button").addEventListener("click", () => {
    if ($("aj-horas").children.length > 1) div.remove();
    $("aj-mas-hora").disabled = $("aj-horas").children.length >= 4;
  });
  $("aj-horas").appendChild(div);
  $("aj-mas-hora").disabled = $("aj-horas").children.length >= 4;
}

function abrirAjustes() {
  const { ajustes, canales, numero_whatsapp: numero, fuentes, conectado } = estado.datos;
  $("aj-activo").checked = ajustes.activo;
  $("aj-horas").innerHTML = "";
  ajustes.horas.forEach(filaDeHora);
  $("aj-dias").innerHTML = DIAS.map(([n, corto]) => `<label class="d-dia"><input type="checkbox" value="${n}" ${ajustes.dias.includes(n) ? "checked" : ""} aria-label="${NOMBRE_DIA[n]}"><span>${corto}</span></label>`).join("");
  const zonas = ZONAS.includes(ajustes.zona) ? ZONAS : [ajustes.zona, ...ZONAS];
  $("aj-zona").innerHTML = zonas.map((z) => `<option value="${esc(z)}">${esc(z.replace("America/", "").replaceAll("_", " "))}</option>`).join("");
  $("aj-zona").value = ajustes.zona;
  const sinConectar = { reuniones: !conectado.calendario, tareas: !conectado.google, correos: !conectado.correo, whatsapp: !conectado.whatsapp };
  $("aj-incluir").innerHTML = fuentes.map((f) => `<label><input type="checkbox" value="${f.id}" ${ajustes.incluir[f.id] ? "checked" : ""}> ${esc(f.nombre)}`
    + (sinConectar[f.id] ? ' <small>(no conectado: se conecta en Integraciones)</small>' : "") + "</label>").join("");
  $("aj-app").checked = canales.app;
  $("aj-telefono").checked = canales.telefono;
  $("aj-whatsapp").checked = canales.whatsapp;
  $("aj-whatsapp").disabled = !numero && !canales.whatsapp;
  $("aj-numero").textContent = numero ? `(${numero})` : "(primero pon tu número en Integraciones › Avisos)";
  $("aj-error").textContent = "";
  $("ajustes").hidden = false;
  $("btn-ajustes").setAttribute("aria-expanded", "true");
  $("aj-activo").focus();
}

function cerrarAjustes() {
  $("ajustes").hidden = true;
  $("btn-ajustes").setAttribute("aria-expanded", "false");
  $("btn-ajustes").focus({ preventScroll: true });
}

async function guardarAjustes(e) {
  e.preventDefault();
  const cuerpo = {
    activo: $("aj-activo").checked,
    horas: [...$("aj-horas").querySelectorAll("input")].map((i) => i.value).filter(Boolean),
    dias: [...$("aj-dias").querySelectorAll("input:checked")].map((i) => Number(i.value)),
    zona: $("aj-zona").value,
    incluir: Object.fromEntries([...$("aj-incluir").querySelectorAll("input")].map((i) => [i.value, i.checked])),
    canales: { app: $("aj-app").checked, telefono: $("aj-telefono").checked, whatsapp: $("aj-whatsapp").checked },
  };
  if (!cuerpo.dias.length) { $("aj-error").textContent = "Marca al menos un día."; return; }
  if (!cuerpo.horas.length) { $("aj-error").textContent = "Pon al menos una hora."; return; }
  $("aj-guardar").disabled = true;
  try {
    const r = await pedir("/ajustes", json("PUT", cuerpo));
    Object.assign(estado.datos, { ajustes: r.ajustes, canales: r.canales });
    pintarCuando();
    cerrarAjustes();
    avisar("Guardado.");
  } catch (error) {
    $("aj-error").textContent = error.message;
  } finally {
    $("aj-guardar").disabled = false;
  }
}

async function probar() {
  try {
    await pedir("/probar", { method: "POST" });
    const c = estado.datos.canales;
    const por = [c.app && "la campanita", c.telefono && "el teléfono", c.whatsapp && "WhatsApp"].filter(Boolean);
    avisar(por.length ? `Prueba enviada por ${por.join(", ")} (con lo guardado).` : "No tienes ningún canal encendido.");
  } catch (error) {
    avisar(error.message);
  }
}

// ---------------------------------------------------------------- arranque

$("btn-generar").addEventListener("click", generar);
$("btn-ajustes").addEventListener("click", () => ($("ajustes").hidden ? abrirAjustes() : cerrarAjustes()));
$("aj-cancelar").addEventListener("click", cerrarAjustes);
$("aj-mas-hora").addEventListener("click", () => filaDeHora("13:00"));
$("aj-probar").addEventListener("click", probar);
$("ajustes").addEventListener("submit", guardarAjustes);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("ajustes").hidden) cerrarAjustes(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) cargar(true); });

cargar();
