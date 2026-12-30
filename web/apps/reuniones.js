/* Reuniones grabadas por el bot de Meet: lista a la izquierda, detalle a la derecha
   (en el celular, una debajo de la otra). Vive dentro de la estructura comun (/#reuniones).
   Un enlace /apps/reuniones#<id> (el del WhatsApp) deja el id en sessionStorage antes de
   que comun.js redirija a la estructura, y aqui se abre al cargar. */
import { EMBEBIDO, enEstructura } from "./comun.js";
import * as grabadora from "./grabadora.js";
import { avisar, confirmar, pedir as pedirTexto } from "/dialogo.js";

const PENDIENTE = "jarvis-reunion-abrir";
if (!EMBEBIDO && location.hash.length > 1) {
  try { sessionStorage.setItem(PENDIENTE, location.hash.slice(1)); } catch { /* sin storage: abre la lista */ }
}

const $ = (id) => document.getElementById(id);
const ESTADOS = {
  propuesta: "Sin pedir", agendada: "Agendada", esperando: "Esperando que lo admitan", grabando: "Grabando",
  procesando: "Procesando", lista: "Lista", rechazada: "No lo admitieron", fallida: "No pudo entrar",
  cancelada: "Cancelada", sin_bot: "Sin bot libre",
};
const hora = (iso) => new Date(iso).toLocaleString("es", { dateStyle: "medium", timeStyle: "short" });
const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
let abierta = null;

const estructura = enEstructura("reuniones", { refrescar: () => { cargarLista(); cargarEnCurso(); }, abrir: (id) => abrir(id) });

async function cargarLista() {
  const r = await fetch("/api/reuniones");
  const { reuniones = [] } = r.ok ? await r.json() : {};
  const lista = $("lista");
  lista.replaceChildren();
  if (!reuniones.length) {
    lista.innerHTML = '<p class="vacio">Todavía no hay reuniones grabadas. Actívalas en Integraciones o con el botón Grabar del aviso de cada reunión.</p>';
    return;
  }
  for (const x of reuniones) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "fila" + (x.id === abierta ? " activa" : "");
    b.dataset.id = x.id;
    const t = document.createElement("strong");
    t.textContent = x.titulo;
    const d = document.createElement("span");
    d.textContent = `${hora(x.inicio)} · ${ESTADOS[x.estado] || x.estado}`;
    b.append(t, d);
    b.addEventListener("click", () => abrir(x.id));
    lista.append(b);
  }
}

function seccion(caja, titulo, nodo) {
  const s = document.createElement("section");
  const h = document.createElement("h2");
  h.textContent = titulo;
  s.append(h, nodo);
  caja.append(s);
}

// Las tareas de la reunión, con el botón que las manda al Google Tasks de quien mira
// (cada persona las suyas; las que ya mandó quedan marcadas y no se repiten).
function tareasDe(x) {
  const caja = document.createElement("div");
  const ul = document.createElement("ul");
  ul.className = "tareas";
  const pintar = (mandadas) => {
    ul.replaceChildren();
    x.tareas.forEach((t, i) => {
      const li = document.createElement("li");
      li.textContent = `${t.quien || "?"}: ${t.que || ""}` + (t.cuando ? ` (${t.cuando})` : "");
      if (mandadas.has(i)) {
        const marca = document.createElement("span");
        marca.className = "en-google";
        marca.textContent = "✓ en Google Tasks";
        li.append(" ", marca);
      }
      ul.append(li);
    });
    const faltan = x.tareas.length - mandadas.size;
    boton.hidden = faltan <= 0;
    boton.textContent = mandadas.size ? `Mandar las ${faltan} que faltan a Google Tasks` : "Mandar a Google Tasks";
    if (faltan === 1 && mandadas.size) boton.textContent = "Mandar la que falta a Google Tasks";
  };
  const fila = document.createElement("div");
  fila.className = "tareas-google";
  const boton = document.createElement("button");
  boton.type = "button";
  const nota = document.createElement("span");
  nota.className = "tareas-nota";
  nota.setAttribute("role", "status");
  boton.addEventListener("click", async () => {
    boton.disabled = true;
    nota.textContent = "Mandando…";
    try {
      const r = await fetch(`/api/reuniones/${encodeURIComponent(x.id)}/tareas-google`, { method: "POST" });
      const d = await r.json().catch(() => ({}));
      nota.textContent = d.mensaje || d.error || "No se pudo mandar.";
      if (Array.isArray(d.mandadas)) pintar(new Set(d.mandadas));
    } catch {
      nota.textContent = "No hay conexión. Intenta de nuevo.";
    } finally {
      boton.disabled = false;
    }
  });
  fila.append(boton, nota);
  pintar(new Set(x.tareas_google || []));
  caja.append(ul, fila);
  return caja;
}

/** Guarda el título. Devuelve "" si quedó, o qué pasó. */
async function guardarTitulo(id, titulo) {
  try {
    const r = await fetch(`/api/reuniones/${encodeURIComponent(id)}/titulo`, {
      method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ titulo }) });
    if (r.ok) return "";
    return (await r.json().catch(() => ({}))).error || "No se pudo guardar, inténtalo otra vez.";
  } catch {
    return "No hay conexión. Inténtalo otra vez.";
  }
}

async function abrir(id) {
  abierta = id;
  document.querySelectorAll(".fila").forEach((f) => f.classList.toggle("activa", f.dataset.id === id));
  const caja = $("detalle");
  const r = await fetch(`/api/reuniones/${encodeURIComponent(id)}`);
  if (!r.ok) {
    caja.innerHTML = '<p class="vacio">No encontré esa reunión.</p>';
    estructura.contexto(null);
    return;
  }
  const x = await r.json();
  caja.replaceChildren();
  const h = document.createElement("h1");
  h.textContent = x.titulo;
  const sub = document.createElement("p");
  sub.className = "sub";
  sub.textContent = `${hora(x.inicio)} · ${ESTADOS[x.estado] || x.estado}` + (x.tipo === "presencial" ? " · en persona" : "")
    + (x.incompleta ? " · grabación incompleta" : "");
  caja.append(h, sub);
  if (x.puede_titular) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cambiar-titulo";
    b.textContent = "Cambiar título";
    b.addEventListener("click", async () => {
      const t = await pedirTexto("¿Cómo se llama la reunión?", { valor: x.titulo, si: "Guardar" });
      if (!t?.trim() || t.trim() === x.titulo) return;
      const fallo = await guardarTitulo(id, t);
      if (fallo) { await avisar(fallo); return; }
      cargarLista();
      if (abierta === id) abrir(id);
    });
    caja.append(b);
  }
  estructura.contexto(`Reuniones: reunión grabada «${x.titulo}» del ${hora(x.inicio)}, id ${x.id}`, x.titulo);
  if (x.estado !== "lista") return;

  const resumen = document.createElement("p");
  resumen.textContent = x.resumen || "";
  seccion(caja, "Resumen", resumen);

  if (x.tareas.length) seccion(caja, "Tareas", tareasDe(x));

  const genericas = x.tipo === "presencial" ? x.hablantes
    : x.hablantes.filter((v) => /^(Hablante|Participante) /.test(v.etiqueta));
  if (genericas.length) {
    const voces = document.createElement("div");
    voces.className = "voces";
    for (const v of genericas) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "voz";
      b.textContent = v.nombre;
      b.title = v.nombre === v.etiqueta ? "Tocar para poner el nombre" : `${v.etiqueta} · tocar para cambiar`;
      b.addEventListener("click", async () => {
        const a = await pedirTexto(`¿Quién es «${v.etiqueta}»? (vacío = sin nombre)`, { valor: v.nombre === v.etiqueta ? "" : v.nombre, si: "Guardar" });
        if (a === null) return;
        const r = await fetch(`/api/reuniones/${encodeURIComponent(id)}/nombres`, {
          method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ de: v.etiqueta, a }) });
        if (r.ok) abrir(id);
      });
      voces.append(b);
    }
    seccion(caja, "Quién habló (toca para corregir)", voces);
  }

  if (!x.audio_borrado && x.pedazos.length) {
    const audio = document.createElement("audio");
    audio.controls = true;
    audio.preload = "none";
    let actual = 0;
    const cargar = async (i) => {
      actual = i;
      const p = await fetch(`/api/reuniones/${encodeURIComponent(id)}/audio/${x.pedazos[i]}`);
      if (p.ok) audio.src = (await p.json()).url;
    };
    audio.addEventListener("ended", async () => {
      if (actual + 1 < x.pedazos.length) { await cargar(actual + 1); audio.play(); }
    });
    await cargar(0);
    seccion(caja, x.pedazos.length > 1 ? `Audio (${x.pedazos.length} partes de 5 min, siguen solas)` : "Audio", audio);
  }

  const texto = document.createElement("div");
  texto.className = "transcripcion";
  for (const l of x.transcripcion) {
    const p = document.createElement("p");
    const q = document.createElement("b");
    q.textContent = `${mmss(l.t)} ${l.quien}: `;
    p.append(q, document.createTextNode(l.texto));
    texto.append(p);
  }
  seccion(caja, "Transcripción", texto);
}

// ---------------------------------------------------------------- presencial
// El teléfono o la computadora graban la reunión en la sala (grabadora.js).
const NOTA = {
  web: "Deja la pantalla prendida y Jarvis abierto: si bloqueas el teléfono, la grabación se pausa.",
  nativo: "Puedes bloquear el teléfono: sigue grabando (lo ves en la notificación).",
  sala: "Este teléfono graba el audio: deja la pantalla prendida. Los demás entran con el QR o el link.",
};

// ---------------------------------------------------------------- sala
// Cada participante entra con su teléfono (link/QR o invitación): así se sabe quién habla.
let salaPintada = null;
function pintarSala(e) {
  const caja = $("sala-caja");
  caja.hidden = !e.sala;
  if (!e.sala) { salaPintada = null; return; }
  if (salaPintada === e.id) return;
  salaPintada = e.id;
  $("sala-qr").src = `/api/reuniones/${encodeURIComponent(e.id)}/sala/qr.svg`;
  $("sala-link").value = e.sala.link;
  cargarGenteSala();
}

async function cargarGenteSala() {
  const e = grabadora.estado();
  if (!e.sala) return;
  try {
    const r = await fetch(`/api/reuniones/${encodeURIComponent(e.id)}/sala`);
    if (!r.ok) return;
    const { participantes } = await r.json();
    const ul = $("sala-gente");
    ul.replaceChildren();
    for (const p of participantes) {
      const li = document.createElement("li");
      const conectado = p.visto_hace_s !== null && p.visto_hace_s < 15;
      li.className = conectado ? "conectado" : "";
      li.textContent = p.nombre;
      li.title = conectado ? "Conectado" : "Sin señal hace un rato (¿se bloqueó su pantalla?)";
      ul.append(li);
    }
  } catch { /* sin red: en la próxima vuelta */ }
}

function prepararSala() {
  $("presencial-sala").addEventListener("click", async () => {
    const titulo = await pedirTexto("¿Cómo se llama la reunión? (opcional)", { si: "Crear sala" });
    if (titulo === null) return;
    await empezarAGrabar(titulo, { sala: true });
  });
  $("sala-copiar").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText($("sala-link").value); $("sala-copiar").textContent = "Copiado"; }
    catch { $("sala-link").select(); }
    setTimeout(() => { $("sala-copiar").textContent = "Copiar"; }, 2000);
  });
  $("sala-invitar").addEventListener("click", async () => {
    const d = $("invitar");
    const lista = $("invitar-lista");
    lista.innerHTML = '<li class="vacio">Cargando…</li>';
    $("invitar-mensaje").textContent = "";
    $("invitar-mandar").disabled = false;
    d.showModal();
    try {
      const { equipo } = await (await fetch("/api/reuniones/equipo")).json();
      lista.replaceChildren();
      if (!equipo.length) lista.innerHTML = '<li class="vacio">No encontré a nadie más del equipo que use Jarvis. Comparte el link.</li>';
      for (const p of equipo) {
        const li = document.createElement("li");
        const label = document.createElement("label");
        const caja = document.createElement("input");
        caja.type = "checkbox";
        caja.value = p.id;
        label.append(caja, document.createTextNode(` ${p.nombre}`));
        li.append(label);
        lista.append(li);
      }
    } catch {
      lista.innerHTML = '<li class="vacio">No pude cargar el equipo.</li>';
    }
  });
  $("invitar-cancelar").addEventListener("click", () => $("invitar").close());
  $("invitar-mandar").addEventListener("click", async () => {
    const usuarios = [...$("invitar-lista").querySelectorAll("input:checked")].map((c) => c.value);
    if (!usuarios.length) { $("invitar-mensaje").textContent = "Elige al menos a una persona."; return; }
    $("invitar-mandar").disabled = true;
    const e = grabadora.estado();
    try {
      const r = await fetch(`/api/reuniones/${encodeURIComponent(e.id)}/invitar`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ usuarios }) });
      const { enviadas = 0 } = r.ok ? await r.json() : {};
      $("invitar-mensaje").textContent = enviadas ? `Listo: ${enviadas === 1 ? "invitación enviada" : `${enviadas} invitaciones enviadas`}.`
        : "No se pudo mandar. ¿Ya los habías invitado?";
      if (enviadas) setTimeout(() => $("invitar").close(), 1500);
    } catch {
      $("invitar-mensaje").textContent = "No se pudo mandar, inténtalo otra vez.";
    } finally {
      $("invitar-mandar").disabled = false;
    }
  });
  setInterval(cargarGenteSala, 5000);
}

// Al terminar se le puede poner título: opcional, y los botones de grabar siguen a mano.
let ultima = null, sinTitulo = null;
const TITULO_AUTOMATICO = /^Reunión presencial de las /;
function pintarDespues(e) {
  sinTitulo = e.id;
  const campo = $("despues-titulo");
  const automatico = TITULO_AUTOMATICO.test(e.titulo);
  campo.value = automatico ? "" : e.titulo;
  campo.placeholder = automatico ? e.titulo : "";
  $("despues-mensaje").textContent = "";
  $("presencial-despues").hidden = false;
}

function prepararDespues() {
  $("presencial-despues").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const id = sinTitulo, titulo = $("despues-titulo").value.trim();
    if (!titulo) { $("presencial-despues").hidden = true; return; }
    $("despues-guardar").disabled = true;
    const fallo = await guardarTitulo(id, titulo);
    $("despues-guardar").disabled = false;
    if (id !== sinTitulo) return;   // mientras tanto terminó otra
    if (fallo) { $("despues-mensaje").textContent = fallo; return; }
    $("presencial-despues").hidden = true;
    $("presencial-mensaje").textContent = `Guardada como «${titulo}». Te aviso cuando esté el resumen.`;
    cargarLista();
  });
}

function pintarPresencial(e = grabadora.estado()) {
  $("presencial-botones").hidden = e.grabando;
  $("presencial-grabando").hidden = !e.grabando;
  pintarSala(e);
  if (!e.grabando) {
    if (ultima) pintarDespues(ultima);   // recién terminó (aquí, desde otro aparato o por el tope)
    ultima = null;
    return;
  }
  ultima = e;
  $("presencial-despues").hidden = true;
  $("presencial-titulo").textContent = e.titulo;
  $("presencial-reloj").textContent = desde(new Date(Date.now() - e.segundos * 1000).toISOString());
  $("presencial-nota").textContent = (e.sala ? NOTA.sala : e.nativo ? NOTA.nativo : NOTA.web)
    + (e.pausaS ? ` Estuvo en pausa ${Math.max(1, Math.round(e.pausaS / 60))} min.` : "");
}

const mensajeMicrofono = (error) => error?.name === "NotAllowedError"
  ? "Jarvis no tiene permiso para usar el micrófono. Actívalo en el navegador y vuelve a intentar."
  : error?.message || "No pude empezar la grabación.";

// ---------------------------------------------------------------- calibración
// Opcional («Identificar voces antes»): antes de grabar, cada persona dice su nombre y lee una frase: esa muestra es la que
// el modelo usa para reconocer su voz. Devuelve [{nombre, blob}], [] (sin nombres) o
// null (canceló).
const FRASES = [
  "Buenos días a todos, hoy vamos a revisar los números del mes y decidir los próximos pasos.",
  "Yo me encargo de mandar la propuesta al cliente antes del viernes por la tarde.",
  "Antes de cerrar, repasemos las tareas pendientes y quién se ocupa de cada una.",
  "La entrega se puede adelantar si confirmamos el pedido esta misma semana.",
  "Me parece bien, pero necesito ver el presupuesto completo antes de aprobarlo.",
  "Tomo nota y lo comento con el equipo de ventas en la reunión de mañana.",
  "Propongo que hagamos una prueba pequeña primero y después lo ampliamos.",
  "El cliente pidió dos cambios en el diseño y una fecha nueva de instalación.",
  "Si les parece, dejamos la próxima reunión para el lunes a primera hora.",
  "Gracias por venir, empecemos por lo más urgente y después lo demás.",
];

function calibrar() {
  const d = $("calibrar");
  const n = $("calibrar-n");
  let total = 0, i = 0, muestras = [], blob = null, grabando = false, vuelta = null, avisado = false;
  const mensaje = (t) => { $("calibrar-mensaje").textContent = t || ""; };
  const pintarPersona = () => {
    $("calibrar-cuantos").hidden = true;
    $("calibrar-persona").hidden = false;
    $("calibrar-saltar").hidden = true;
    $("calibrar-ya").hidden = false;
    $("calibrar-muestra").hidden = false;
    $("calibrar-paso").textContent = `Persona ${i + 1} de ${total}`;
    $("calibrar-nombre").value = "";
    $("calibrar-frase").textContent = `«${FRASES[i % FRASES.length]}»`;
    $("calibrar-estado").textContent = "";
    $("calibrar-muestra").textContent = "Grabar su voz (6 s)";
    $("calibrar-seguir").textContent = i + 1 < total ? "Siguiente" : "Empezar a grabar";
    $("calibrar-seguir").disabled = true;
    blob = null;
    avisado = false;
    mensaje("");
    $("calibrar-nombre").focus();
  };
  const listo = () => {
    $("calibrar-seguir").disabled = grabando || !blob || !$("calibrar-nombre").value.trim();
    $("calibrar-ya").disabled = grabando;
  };
  /** Suma la voz de esta persona. false si el nombre ya está. */
  const sumar = () => {
    const nombre = $("calibrar-nombre").value.trim();
    if (muestras.some((m) => m.nombre.toLowerCase() === nombre.toLowerCase())) { mensaje("Ese nombre ya está."); return false; }
    muestras.push({ nombre, blob });
    return true;
  };
  return new Promise((resolver) => {
    const fin = (valor) => {
      clearInterval(vuelta);
      d.close();
      for (const [id, fn] of manejadores) $(id).removeEventListener(fn[0], fn[1]);
      if (valor === null) grabadora.soltarMicrofono();
      resolver(valor);
    };
    const manejadores = new Map([
      ["calibrar-saltar", ["click", () => fin([])]],
      ["calibrar-ya", ["click", () => {   // las voces ya tomadas se conservan
        if (blob && $("calibrar-nombre").value.trim()) {
          if (!sumar()) return;
        } else if (blob && !avisado) {
          avisado = true;
          mensaje("Falta el nombre de esta voz. Escríbelo, o toca otra vez para grabar sin ella.");
          return;
        }
        fin(muestras);
      }]],
      ["calibrar-cerrar", ["click", () => fin(null)]],
      ["calibrar-nombre", ["input", listo]],
      ["calibrar-seguir", ["click", async () => {
        if (!total) {
          total = Math.max(1, Math.min(10, Number(n.value) || 1));
          try {
            await grabadora.abrirMicrofono();
          } catch (error) {
            mensaje(mensajeMicrofono(error));
            total = 0;
            return;
          }
          pintarPersona();
          return;
        }
        if (!sumar()) return;
        i += 1;
        if (i < total) pintarPersona();
        else fin(muestras);
      }]],
      ["calibrar-muestra", ["click", async () => {
        grabando = true;
        listo();
        $("calibrar-muestra").disabled = true;
        let quedan = 6;
        $("calibrar-estado").textContent = `Grabando… ${quedan}`;
        const cuenta = setInterval(() => { quedan -= 1; if (quedan > 0) $("calibrar-estado").textContent = `Grabando… ${quedan}`; }, 1000);
        try {
          blob = await grabadora.grabarMuestra(6);
          $("calibrar-estado").textContent = "✓ Voz grabada";
          $("calibrar-muestra").textContent = "Repetir";
        } catch (error) {
          mensaje(mensajeMicrofono(error));
        } finally {
          clearInterval(cuenta);
          grabando = false;
          $("calibrar-muestra").disabled = false;
          listo();
        }
      }]],
    ]);
    for (const [id, fn] of manejadores) $(id).addEventListener(fn[0], fn[1]);
    d.addEventListener("cancel", (e) => { e.preventDefault(); fin(null); }, { once: true });
    $("calibrar-cuantos").hidden = false;
    $("calibrar-persona").hidden = true;
    $("calibrar-saltar").hidden = false;
    $("calibrar-ya").hidden = true;
    $("calibrar-ya").disabled = false;
    $("calibrar-muestra").hidden = true;
    $("calibrar-seguir").textContent = "Seguir";
    $("calibrar-seguir").disabled = false;
    mensaje("");
    d.showModal();
    vuelta = setInterval(() => { $("calibrar-nivel").style.transform = `scaleX(${grabadora.nivel().toFixed(2)})`; }, 150);
  });
}

const BOTONES_GRABAR = ["presencial-empezar", "presencial-sala", "presencial-voces"];
const apagarBotones = (si) => { for (const id of BOTONES_GRABAR) $(id).disabled = si; };

async function empezarAGrabar(titulo, opciones) {
  apagarBotones(true);   // los tres: un segundo toque no crea otra grabación
  $("presencial-mensaje").textContent = "Pidiendo el micrófono…";
  try {
    const e = await grabadora.empezar(titulo, opciones);
    $("presencial-mensaje").textContent = e.fallidas?.length
      ? `No pude guardar la voz de ${e.fallidas.join(", ")}: saldrá como «Hablante» y puedes corregirlo después.` : "";
    cargarEnCurso();
  } catch (error) {
    $("presencial-mensaje").textContent = mensajeMicrofono(error);
  } finally {
    apagarBotones(!grabadora.puedeGrabar());
  }
}

function prepararPresencial() {
  prepararSala();
  prepararDespues();
  if (!grabadora.puedeGrabar()) {
    apagarBotones(true);
    $("presencial-mensaje").textContent = "Este navegador no puede grabar audio.";
  }
  // Un toque y graba: el título y los nombres se ponen después, si hacen falta.
  $("presencial-empezar").addEventListener("click", () => empezarAGrabar("", {}));
  $("presencial-voces").addEventListener("click", async () => {
    const muestras = await calibrar();
    if (muestras !== null) await empezarAGrabar("", { muestras });
  });
  $("presencial-terminar").addEventListener("click", async () => {
    if (!(await confirmar("¿Terminar la grabación? Jarvis la resume en unos minutos.", { si: "Terminar" }))) return;
    $("presencial-terminar").disabled = true;
    await grabadora.terminar("usuario");
    $("presencial-terminar").disabled = false;
    $("presencial-mensaje").textContent = "Listo. Te aviso cuando esté el resumen.";
    setTimeout(() => { cargarEnCurso(); cargarLista(); }, 3000);
  });
  grabadora.alCambiar((e) => { pintarPresencial(e); cargarEnCurso(); });
  pintarPresencial();
  setInterval(() => {
    const e = grabadora.estado();
    if (!e.grabando) return;
    pintarPresencial(e);
    $("presencial-nivel").style.transform = `scaleX(${grabadora.nivel().toFixed(2)})`;
  }, 250);
}

// ---------------------------------------------------------------- en curso
// Lo que el bot tiene agendado, esperando entrar o grabando: cada 15 s se pide de nuevo
// y el reloj de "grabando hace" corre cada segundo sin pedir nada.
let todasEnCurso = [];
const desde = (iso) => {
  const s = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  const h = Math.floor(s / 3600);
  return h ? `${h} h ${String(Math.floor(s / 60) % 60).padStart(2, "0")} min` : mmss(s);
};

function textoEstado(x) {
  if (x.estado === "grabando" && x.grabando_desde)
    return `${x.tipo === "presencial" ? "En persona · " : ""}Grabando · ${desde(x.grabando_desde)}`;
  if (x.estado === "esperando") return "Esperando que lo admitan";
  return `Agendada · ${new Date(x.inicio).toLocaleTimeString("es", { hour: "numeric", minute: "2-digit" })}`;
}

function pintarEnCurso() {
  const caja = $("en-curso");
  // La que se graba en este aparato ya tiene su tarjeta grande arriba.
  const aqui = grabadora.estado().id;
  const enCurso = todasEnCurso.filter((x) => x.id !== aqui);
  caja.hidden = !enCurso.length;
  caja.replaceChildren();
  if (!enCurso.length) return;
  const t = document.createElement("h2");
  t.textContent = enCurso.some((x) => x.estado === "grabando") ? "Grabando ahora" : "Próximas del bot";
  caja.append(t);
  for (const x of enCurso) {
    const fila = document.createElement("div");
    fila.className = "en-curso-fila" + (x.estado === "grabando" ? " vivo" : "");
    const info = document.createElement("div");
    const nombre = document.createElement("strong");
    nombre.textContent = x.titulo;
    const estado = document.createElement("span");
    estado.className = "estado";
    estado.dataset.id = x.id;
    estado.textContent = textoEstado(x);
    info.append(nombre, estado);
    const boton = document.createElement("button");
    boton.type = "button";
    const presencial = x.tipo === "presencial";
    boton.textContent = presencial ? "Terminar" : x.estado === "agendada" ? "No grabar" : "Sacar al bot";
    boton.addEventListener("click", async () => {
      const pregunta = presencial
        ? `¿Terminar la grabación de «${x.titulo}»? Lo grabado hasta ahora se resume igual.`
        : x.estado === "agendada"
          ? `¿Cancelar la grabación de «${x.titulo}»?`
          : `¿Sacar al bot de «${x.titulo}»? Sale para todos; lo grabado hasta ahora se resume igual.`;
      if (!(await confirmar(pregunta, { si: presencial ? "Terminar" : x.estado === "agendada" ? "Cancelar grabación" : "Sacar al bot", no: "Volver", peligro: !presencial }))) return;
      boton.disabled = true;
      if (presencial && grabadora.estado().id === x.id) {   // se graba en este aparato
        await grabadora.terminar("usuario");
        estado.textContent = "Listo. Te aviso cuando esté el resumen.";
      } else {   // en otro aparato: se entera al subir el próximo pedazo
        const r = await fetch(`/api/reuniones/${encodeURIComponent(x.id)}/sacar`, { method: "POST" });
        estado.textContent = r.ok ? (await r.json()).mensaje : "No se pudo, inténtalo otra vez.";
      }
      setTimeout(() => { cargarEnCurso(); cargarLista(); }, 4000);
    });
    fila.append(info, boton);
    caja.append(fila);
  }
}

async function cargarEnCurso() {
  try {
    const r = await fetch("/api/reuniones/en-curso");
    todasEnCurso = r.ok ? (await r.json()).reuniones : [];
  } catch { /* sin red: se reintenta en la próxima vuelta */ }
  pintarEnCurso();
}

setInterval(() => {
  for (const x of todasEnCurso) {
    const e = document.querySelector(`.en-curso .estado[data-id="${x.id}"]`);
    if (e && x.estado === "grabando" && x.grabando_desde) e.textContent = textoEstado(x);
  }
}, 1000);
setInterval(cargarEnCurso, 15000);

$("grabar-link").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const boton = form.querySelector("button");
  const mensaje = $("mensaje-link");
  boton.disabled = true;
  mensaje.textContent = "Mandando el bot…";
  try {
    const r = await fetch("/api/reuniones/grabar-link", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ url: form.url.value.trim() }),
    });
    const datos = await r.json();
    mensaje.textContent = r.ok ? `${datos.mensaje} Admítelo cuando pida entrar.` : datos.mensaje;
    mensaje.classList.toggle("mal", !r.ok);
    if (r.ok) { form.reset(); cargarLista(); cargarEnCurso(); }
  } catch {
    mensaje.textContent = "No se pudo, inténtalo otra vez.";
    mensaje.classList.add("mal");
  } finally {
    boton.disabled = false;
  }
});

// Suelta (fuera de la estructura) la página ya se está yendo a /#reuniones: si siguiera,
// podría leer y borrar el id pendiente antes que la vista de verdad (pasaba en celular).
if (EMBEBIDO) {
  await Promise.all([cargarLista(), cargarEnCurso()]);
  let inicial = null;
  try { inicial = sessionStorage.getItem(PENDIENTE); sessionStorage.removeItem(PENDIENTE); } catch { /* nada */ }
  if (inicial) abrir(inicial);
}

prepararPresencial();
