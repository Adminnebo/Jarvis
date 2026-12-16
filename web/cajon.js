/* El menu «Más» de cuadritos y la barra de abajo del celular que arma cada persona.

   Celular: la barra es Jarvis (fijo) + los lugares que elige la persona + «Más» (fijo). Todo
   lo que no esta en la barra va como cuadrito en el menu. Con el lapiz (o dejando el dedo
   sobre un cuadrito) se entra a editar: los cuadritos tiemblan y se arrastran para
   ordenarlos, bajarlos a la barra (cambian de lugar con el que estaba ahi) o subir uno de
   la barra al menu. Se guarda por persona en el servidor (backend/barra.py) y una copia en
   el telefono para que la barra salga al instante.

   Computadora: la barra de la izquierda no cambia; el boton Ajustes abre este mismo panel
   directo en la pagina de Ajustes.

   El arrastre es con Pointer Events (la API de arrastrar de HTML no sirve con el dedo): el
   cuadrito sigue al dedo, los demas se acomodan con FLIP (solo transform) y al soltar se
   asienta en su lugar. El boton atras (Android y navegador) y Esc van cerrando por capas. */

const CLAVE_LOCAL = "jarvis-barra-v1";
const $ = (id) => document.getElementById(id);
const sinMovimiento = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const CURVA = "cubic-bezier(.2,.8,.2,1)";

let op = null;   // lo que pasa estructura.js en iniciar()
const st = {
  espacios: 3, barra: [], orden: [],
  abierto: false, pagina: "raiz", soloAjustes: false, editando: false,
  boton: null, tocado: false, ignorarPop: false, contadores: {},
};
let arr = null;                  // el arrastre en curso
let suprimirClicHasta = 0;       // el clic que sigue a un arrastre no abre nada
const cuadritos = new Map();     // id -> boton del cuadrito (se crean una vez y se reordenan)
const huecos = [];               // los lugares vacios de la barra (solo se ven al editar)

// ---------------------------------------------------------------- configuracion

function normalizar(barra, orden) {
  const validos = op.elementos.map((e) => e.id);
  const b = (Array.isArray(barra) ? barra : []).slice(0, st.espacios);
  while (b.length < st.espacios) b.push(null);
  const limpia = [], caidos = [];
  b.forEach((e, i) => {
    if (e == null || e === "") limpia.push(null);
    else if (validos.includes(e) && !limpia.includes(e)) limpia.push(e);
    else { limpia.push(null); caidos.push(i); }
  });
  for (const i of caidos) limpia[i] = [...op.porDefecto, ...validos].find((d) => validos.includes(d) && !limpia.includes(d)) ?? null;
  const menu = [];
  for (const e of Array.isArray(orden) ? orden : []) if (validos.includes(e) && !limpia.includes(e) && !menu.includes(e)) menu.push(e);
  for (const e of validos) if (!limpia.includes(e) && !menu.includes(e)) menu.push(e);
  return { barra: limpia, orden: menu };
}

function aplicar(datos) {
  const n = normalizar(datos.barra, datos.orden);
  st.barra = n.barra;
  st.orden = n.orden;
}

function guardarLocal() {
  try { localStorage.setItem(CLAVE_LOCAL, JSON.stringify({ barra: st.barra, orden: st.orden, espacios: st.espacios })); } catch { /* sin storage */ }
}

function cargarLocal() {
  try {
    const d = JSON.parse(localStorage.getItem(CLAVE_LOCAL) || "null");
    if (d && typeof d === "object") {
      if (Number.isInteger(d.espacios) && d.espacios > 0 && d.espacios < 6) st.espacios = d.espacios;
      aplicar(d);
      return;
    }
  } catch { /* copia rota: la de por defecto */ }
  aplicar({ barra: op.porDefecto, orden: [] });
}

async function cargarDelServidor() {
  try {
    const r = await fetch("/api/estructura/barra");
    if (!r.ok) return;
    const d = await r.json();
    if (st.tocado || arr) return;   // la persona ya movio algo mientras llegaba
    if (Number.isInteger(d.espacios)) st.espacios = d.espacios;
    prepararHuecos();
    const antes = JSON.stringify([st.barra, st.orden]);
    aplicar(d);
    guardarLocal();
    if (JSON.stringify([st.barra, st.orden]) !== antes) conFlip(() => { pintarBarra(); if (st.abierto) pintarMosaico(st.orden); });
  } catch { /* sin red: se queda con la copia local */ }
}

let temporizadorGuardar = 0;
function guardar() {
  st.tocado = true;
  guardarLocal();
  clearTimeout(temporizadorGuardar);
  temporizadorGuardar = setTimeout(enviar, 350);
}

async function enviar() {
  try {
    const r = await fetch("/api/estructura/barra", {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ barra: st.barra, orden: st.orden }),
    });
    if (!r.ok) return;
    const d = await r.json();
    if (arr) return;
    const antes = JSON.stringify([st.barra, st.orden]);
    aplicar(d);   // el servidor manda la version limpia
    guardarLocal();
    if (JSON.stringify([st.barra, st.orden]) !== antes) conFlip(() => { pintarBarra(); if (st.abierto) pintarMosaico(st.orden); });
  } catch { /* sin red: queda la copia local; se manda con el proximo cambio */ }
}

async function restablecer() {
  aplicar({ barra: op.porDefecto, orden: [] });
  st.tocado = true;
  guardarLocal();
  conFlip(() => { pintarBarra(); pintarMosaico(st.orden); });
  clearTimeout(temporizadorGuardar);
  try { await fetch("/api/estructura/barra", { method: "DELETE" }); } catch { /* sin red */ }
}

// ---------------------------------------------------------------- pintar

function crearCuadrito(el, { arrastrable = false, peligro = false } = {}) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "tile" + (peligro ? " peligro" : "");
  b.dataset.elemento = el.id;
  b.innerHTML = `<span class="tile-cuerpo"><span class="tile-icono">${el.icono}<span class="globo" hidden></span></span><span class="tile-nombre"></span></span>`;
  b.querySelector(".tile-nombre").textContent = el.nombre;
  b.addEventListener("click", (e) => {
    if (st.editando || performance.now() < suprimirClicHasta) { e.preventDefault(); return; }
    el.abrir(b);
  });
  if (arrastrable) {
    b.addEventListener("pointerdown", (e) => alApretar(e, b, "cajon"));
    b.addEventListener("contextmenu", (e) => e.preventDefault());   // el dedo largo no abre el menu del navegador
  }
  return b;
}

function pintarMosaico(lista, levantado = null) {
  const caja = $("cajon-mosaico");
  const quedan = new Set(lista);
  for (const t of [...caja.children]) if (!quedan.has(t.dataset.elemento)) t.remove();
  lista.forEach((id, i) => {
    const t = cuadritos.get(id);
    if (!t) return;
    t.classList.toggle("levantado", id === levantado);
    if (caja.children[i] !== t) {
      const nuevo = !t.isConnected;
      caja.insertBefore(t, caja.children[i] || null);
      // El que llega al menu desde la barra aparece en su lugar (no viene volando de ningun lado).
      if (nuevo && st.abierto && !sinMovimiento()) {
        t.querySelector(".tile-cuerpo").animate([{ opacity: 0, transform: "scale(.8)" }, { opacity: 1, transform: "none" }],
          { duration: 200, easing: CURVA });
      }
    }
  });
  marcarActivo();
  pintarGlobos();
}

function prepararHuecos() {
  while (huecos.length > st.espacios) huecos.pop().remove();
  while (huecos.length < st.espacios) {
    const h = document.createElement("div");
    h.className = "riel-hueco";
    h.innerHTML = '<span class="riel-icono"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z"/></svg></span><span class="riel-texto">Libre</span>';
    op.riel.appendChild(h);
    huecos.push(h);
  }
}

function pintarBarra(barra = st.barra, levantado = null) {
  for (const b of op.riel.querySelectorAll(".riel-boton[data-elemento]")) {
    const id = b.dataset.elemento;
    if (id === "jarvis") continue;
    const i = barra.indexOf(id);
    b.classList.toggle("en-barra", i >= 0);
    b.classList.toggle("levantado", i >= 0 && i === levantado);
    if (i >= 0) { b.dataset.espacio = String(i); b.style.setProperty("--orden", String(i + 1)); }
    else { delete b.dataset.espacio; b.style.removeProperty("--orden"); }
  }
  huecos.forEach((h, i) => {
    const libre = !barra[i];
    h.classList.toggle("libre", libre);
    if (libre) { h.dataset.espacio = String(i); h.style.setProperty("--orden", String(i + 1)); }
    else delete h.dataset.espacio;
  });
  marcarActivo();
  pintarGlobos();
}

/** «Más» resaltado si la vista abierta esta en el menu (en el celular); el cuadrito tambien. */
function marcarActivo() {
  const vista = op.vistaActual();
  for (const [id, t] of cuadritos) {
    t.classList.toggle("activa", id === vista);
    if (id === vista) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
  }
  op.botonMas.classList.toggle("activa", st.orden.includes(vista) || (st.abierto && !st.soloAjustes));
}

/** Los contadores (avisos, chats, correos, reuniones grabando) en la barra, en los cuadritos y,
    sumados los que quedan en el menu, en «Más». */
export function contador(id, n) {
  st.contadores[id] = Number(n) || 0;
  pintarGlobos();
}

function textoGlobo(id, n) {
  return id === "avisos" ? (n > 9 ? "9+" : String(n)) : (n > 99 ? "99+" : String(n));
}

function pintarGlobos() {
  for (const [id, n] of Object.entries(st.contadores)) {
    for (const g of document.querySelectorAll(`[data-elemento="${id}"] .globo`)) {
      g.hidden = !n;
      g.textContent = n ? textoGlobo(id, n) : "";
    }
  }
  const enMenu = st.orden.reduce((suma, id) => suma + (st.contadores[id] || 0), 0);
  const g = $("globo-mas");
  g.hidden = !enMenu;
  g.textContent = enMenu > 9 ? "9+" : String(enMenu);
}

function pintarAjustes() {
  const caja = $("cajon-mosaico-ajustes");
  caja.innerHTML = "";
  for (const item of op.ajustes()) {
    if (typeof item === "string") {
      const s = document.createElement("div");
      s.className = "cajon-seccion";
      s.textContent = item;
      caja.appendChild(s);
    } else caja.appendChild(crearCuadrito(item, { peligro: item.peligro }));
  }
}

// ---------------------------------------------------------------- FLIP

const ANIMABLES = "#cajon-mosaico > .tile, .riel .riel-boton, .riel .riel-hueco, #cajon-raiz > .cajon-cabeza, #cajon-ayuda";

/** Cambia el DOM y anima lo que se movio desde donde estaba (solo transform: interrumpible,
    si algo ya venia moviendose sale desde donde se ve ahora). Devuelve donde queda cada uno. */
function conFlip(cambiar) {
  const c = $("cajon");
  const alto0 = st.abierto && !sinMovimiento() ? c.offsetHeight : 0;
  const antes = new Map();
  if (!sinMovimiento()) for (const e of document.querySelectorAll(ANIMABLES)) {
    const r = e.getBoundingClientRect();
    if (r.width) antes.set(e, r);
  }
  cambiar();
  const despues = new Map();
  for (const e of document.querySelectorAll(ANIMABLES)) {
    e.style.transition = "none";
    e.style.transform = "";
  }
  for (const e of document.querySelectorAll(ANIMABLES)) despues.set(e, e.getBoundingClientRect());
  const mover = [];
  for (const [e, r] of antes) {
    const n = despues.get(e);
    if (!n || !n.width) continue;
    const dx = r.left - n.left, dy = r.top - n.top;
    if (Math.abs(dx) < .5 && Math.abs(dy) < .5) continue;
    e.style.transform = `translate(${dx}px, ${dy}px)`;
    mover.push(e);
  }
  if (mover.length) document.body.offsetWidth;   // que el navegador tome el punto de partida
  for (const e of document.querySelectorAll(ANIMABLES)) e.style.transition = "";
  for (const e of mover) e.style.transform = "";
  // Si el panel cambio de alto (una fila mas o menos, el texto de ayuda) el fondo se estira
  // desde abajo en vez de saltar.
  const alto1 = alto0 ? c.offsetHeight : 0;
  if (alto0 && alto1 && Math.abs(alto0 - alto1) > 1) {
    $("cajon-fondo").animate([{ transform: `scaleY(${alto0 / alto1})` }, { transform: "none" }], { duration: 240, easing: CURVA });
  }
  return despues;
}

// ---------------------------------------------------------------- abrir y cerrar

export function abierto() { return st.abierto; }
export function editando() { return st.editando; }

export function abrir({ pagina = "raiz", soloAjustes = false, boton = null } = {}) {
  if (st.abierto) {
    if (st.soloAjustes === soloAjustes) { cerrar(); return; }   // el mismo boton otra vez: cierra
    cerrar({ historia: false });
  }
  const c = $("cajon"), velo = $("cajon-velo");
  st.abierto = true;
  st.soloAjustes = soloAjustes;
  st.boton = boton;
  c.classList.toggle("solo-ajustes", soloAjustes);
  pintarAjustes();
  pintarMosaico(st.orden);
  irPagina(pagina, { animar: false });
  c.hidden = false;
  velo.hidden = false;
  ubicar(boton);
  document.body.classList.add("cajon-abierto");
  getComputedStyle(c).opacity;   // el estado cerrado ya pintado: la transicion sale de ahi
  c.classList.add("abierto");
  velo.classList.add("abierto");
  boton?.setAttribute("aria-expanded", "true");
  marcarActivo();
  try { if (history.state?.capa !== "cajon") history.pushState({ capa: "cajon" }, "", location.href); } catch { /* sin historial */ }
  const primero = c.querySelector(`#${st.pagina === "raiz" ? "cajon-mosaico" : "cajon-mosaico-ajustes"} button`);
  primero?.focus({ preventScroll: true });
}

/** Cierra todo el panel. historia=false cuando ya se volvio atras (popstate) o cuando la
    navegacion reemplazo la entrada del panel (estructura.js, ir()). */
export function cerrar({ historia = true } = {}) {
  if (!st.abierto) return false;
  if (arr) soltar(true);
  if (st.editando) salirDeEdicion();
  const c = $("cajon"), velo = $("cajon-velo");
  st.abierto = false;
  const focoAdentro = c.contains(document.activeElement);
  c.classList.remove("abierto");
  velo.classList.remove("abierto");
  st.boton?.setAttribute("aria-expanded", "false");
  const terminar = () => {
    if (st.abierto) return;   // se volvio a abrir mientras se iba
    c.hidden = true;
    velo.hidden = true;
    document.body.classList.remove("cajon-abierto");
  };
  if (sinMovimiento()) terminar(); else setTimeout(terminar, 190);
  if (focoAdentro && st.boton?.isConnected) st.boton.focus({ preventScroll: true });
  if (historia && history.state?.capa === "cajon") { st.ignorarPop = true; history.back(); }
  marcarActivo();
  return true;
}

/** El boton atras / Esc: suelta lo que se arrastra, sale de editar, vuelve de Ajustes o cierra.
    Devuelve si hizo algo (si no, el atras sigue su camino normal). */
export function atras({ desdeHistorial = false } = {}) {
  if (!st.abierto) return false;
  if (arr) soltar(true);
  else if (st.editando) salirDeEdicion();
  else if (st.pagina === "ajustes" && !st.soloAjustes) irPagina("raiz");
  else { cerrar({ historia: !desdeHistorial }); return true; }
  // Sigue abierto: si el atras gasto la entrada del historial, se pone otra.
  if (desdeHistorial) try { history.pushState({ capa: "cajon" }, "", location.href); } catch { /* idem */ }
  return true;
}

window.addEventListener("popstate", () => {
  if (st.ignorarPop) { st.ignorarPop = false; return; }
  if (st.abierto) atras({ desdeHistorial: true });
});

function ubicar(boton) {
  const c = $("cajon");
  if (op.esCelular()) {
    const barra = op.riel.closest(".riel").getBoundingClientRect();
    c.style.left = c.style.top = "";
    c.style.bottom = `${Math.max(8, innerHeight - barra.top + 8)}px`;
    c.style.setProperty("--alto-libre", `${Math.max(200, barra.top - 16)}px`);
    return;
  }
  const r = (boton || $("btn-ajustes")).getBoundingClientRect();
  c.style.left = `${r.right + 10}px`;
  c.style.top = "auto";
  c.style.bottom = `${Math.max(12, innerHeight - r.bottom)}px`;
  c.style.setProperty("--alto-libre", `${innerHeight - 24}px`);
}

function irPagina(pagina, { animar = true } = {}) {
  const c = $("cajon");
  const alto0 = animar ? c.getBoundingClientRect().height : 0;
  st.pagina = pagina;
  if (!animar) c.classList.add("sin-transicion");
  c.dataset.pagina = pagina;
  $("cajon-raiz").inert = pagina !== "raiz";
  $("cajon-ajustes").inert = pagina !== "ajustes";
  $("cajon-volver").hidden = st.soloAjustes;
  c.setAttribute("aria-label", pagina === "ajustes" ? "Ajustes" : "Más");
  if (!animar) { c.offsetWidth; c.classList.remove("sin-transicion"); }
  else {
    // El fondo pasa de la altura de antes a la nueva (desde abajo, donde esta anclado).
    const alto1 = c.getBoundingClientRect().height;
    if (alto0 && alto1 && Math.abs(alto0 - alto1) > 1 && !sinMovimiento()) {
      $("cajon-fondo").animate([{ transform: `scaleY(${alto0 / alto1})` }, { transform: "none" }], { duration: 260, easing: CURVA });
    }
    const primero = c.querySelector(`#${pagina === "raiz" ? "cajon-mosaico" : "cajon-mosaico-ajustes"} button`);
    primero?.focus({ preventScroll: true });
  }
}

// ---------------------------------------------------------------- editar

function entrarAEdicion() {
  if (st.editando || !op.esCelular()) return;
  conFlip(() => {
    st.editando = true;
    $("cajon").classList.add("editando");
    op.riel.closest(".riel").classList.add("editando");
    $("cajon-editar").hidden = true;
    $("cajon-listo").hidden = false;
    $("cajon-restablecer").hidden = false;
    $("cajon-ayuda").hidden = false;
    $("cajon-titulo").textContent = "Editar barra";
  });
  $("cajon-listo").focus({ preventScroll: true });
}

function salirDeEdicion() {
  if (!st.editando) return;
  conFlip(() => {
    st.editando = false;
    $("cajon").classList.remove("editando");
    op.riel.closest(".riel").classList.remove("editando");
    $("cajon-editar").hidden = false;
    $("cajon-listo").hidden = true;
    $("cajon-restablecer").hidden = true;
    $("cajon-ayuda").hidden = true;
    $("cajon-titulo").textContent = "Más";
  });
  if (temporizadorGuardar) { clearTimeout(temporizadorGuardar); temporizadorGuardar = 0; if (st.tocado) enviar(); }
}

// ---------------------------------------------------------------- arrastrar

/** pointerdown en un cuadrito del menu o en un boton de la barra. Editando, arrastrar
    empieza al mover el dedo; sin editar, dejando el dedo quieto un momento (entra a editar). */
function alApretar(e, fuente, desde) {
  if (e.pointerType === "mouse" && e.button !== 0) return;
  if (arr || !st.abierto || !op.esCelular() || st.pagina !== "raiz") return;
  if (desde === "barra" && (!st.editando || !fuente.classList.contains("en-barra"))) return;
  const id = fuente.dataset.elemento;
  const p = { id: e.pointerId, x0: e.clientX, y0: e.clientY, x: e.clientX, y: e.clientY };
  let largo = st.editando ? 0 : setTimeout(() => {
    largo = 0;
    entrarAEdicion();
    empezar(p, fuente, desde, id);
    navigator.vibrate?.(12);
  }, 420);

  const mover = (ev) => {
    if (ev.pointerId !== p.id) return;
    p.x = ev.clientX; p.y = ev.clientY;
    if (arr) { seguir(p); return; }
    const d = Math.hypot(p.x - p.x0, p.y - p.y0);
    if (largo) { if (d > 10) { clearTimeout(largo); largo = 0; } return; }
    if (st.editando && d > 6) empezar(p, fuente, desde, id);
  };
  // Mientras se arrastra, el dedo no mueve la pagina (por si el navegador ya habia decidido
  // que ese toque podia hacer scroll: pasa al dejar el dedo largo sin estar editando).
  const sinScroll = (ev) => { if (arr) ev.preventDefault(); };
  const fin = (ev) => {
    if (ev.pointerId !== p.id) return;
    clearTimeout(largo);
    window.removeEventListener("pointermove", mover);
    window.removeEventListener("pointerup", fin);
    window.removeEventListener("pointercancel", fin);
    document.removeEventListener("touchmove", sinScroll);
    if (arr) {
      suprimirClicHasta = performance.now() + 400;
      p.x = ev.clientX || p.x; p.y = ev.clientY || p.y;
      soltar(ev.type === "pointercancel");
    }
  };
  window.addEventListener("pointermove", mover);
  window.addEventListener("pointerup", fin);
  window.addEventListener("pointercancel", fin);
  document.addEventListener("touchmove", sinScroll, { passive: false });
}

function empezar(p, fuente, desde, id) {
  const cuadrito = cuadritos.get(id);
  if (!cuadrito) return;
  const origen = (desde === "cajon" ? cuadrito.querySelector(".tile-icono") : fuente.querySelector(".riel-icono")).getBoundingClientRect();
  const fantasma = cuadrito.cloneNode(true);
  fantasma.className = "tile fantasma";
  fantasma.removeAttribute("data-elemento");
  fantasma.setAttribute("aria-hidden", "true");
  fantasma.style.width = `${(desde === "cajon" ? cuadrito : $("cajon-mosaico").firstElementChild || cuadrito).getBoundingClientRect().width || 76}px`;
  document.body.appendChild(fantasma);
  const icono = fantasma.querySelector(".tile-icono").getBoundingClientRect();   // el fantasma esta en 0,0
  const izq = origen.left + origen.width / 2 - (icono.left + icono.width / 2);
  const arriba = origen.top + origen.height / 2 - (icono.top + icono.height / 2);
  arr = {
    id, desde, fantasma, p,
    espacio: desde === "barra" ? Number(fuente.dataset.espacio) : null,
    dx: p.x - izq, dy: p.y - arriba,
    orden: [...st.orden], enMosaico: desde === "cajon", destino: null, raf: 0,
  };
  posicionar();
  if (!sinMovimiento()) {
    fantasma.querySelector(".tile-cuerpo").animate(
      [{ transform: desde === "cajon" ? "scale(1)" : "scale(.7)" }, { transform: "scale(1.08)" }],
      { duration: 180, easing: CURVA, fill: "forwards" });
  } else fantasma.querySelector(".tile-cuerpo").style.transform = "scale(1.08)";
  conFlip(() => {
    if (desde === "cajon") pintarMosaico(arr.orden, id);
    else pintarBarra(st.barra, arr.espacio);
  });
  document.body.classList.add("arrastrando");
}

function posicionar() {
  arr.fantasma.style.transform = `translate3d(${arr.p.x - arr.dx}px, ${arr.p.y - arr.dy}px, 0)`;
}

function seguir() {
  if (arr.raf) return;
  arr.raf = requestAnimationFrame(() => {
    if (!arr) return;
    arr.raf = 0;
    posicionar();
    evaluar();
  });
}

function marcarDestino(elemento) {
  const j = elemento ? Number(elemento.dataset.espacio) : null;
  arr.destino = j;
  for (const e of op.riel.querySelectorAll(".destino")) if (e !== elemento) e.classList.remove("destino");
  elemento?.classList.add("destino");
}

function sacarDelMosaico() {
  conFlip(() => {
    arr.orden = arr.orden.filter((e) => e !== arr.id);
    arr.enMosaico = false;
    pintarMosaico(arr.orden);
  });
}

/** Donde esta el dedo: sobre un lugar de la barra se marca ese lugar; sobre el menu, el
    cuadrito se hace lugar entre los demas (medidas de diseño, no las animadas: asi lo que
    se esta moviendo no hace saltar el orden de un lado a otro). */
function evaluar() {
  const { x, y } = arr.p;
  const debajo = document.elementFromPoint(x, y);
  const lugar = debajo?.closest?.(".riel [data-espacio]") || null;
  marcarDestino(lugar && !(arr.desde === "barra" && Number(lugar.dataset.espacio) === arr.espacio) ? lugar : null);
  if (lugar) { if (arr.desde === "barra" && arr.enMosaico) sacarDelMosaico(); return; }

  // Solo dentro de la rejilla: al bajar el dedo hacia la barra pasa por debajo de la ultima
  // fila, y eso no debe mandar el cuadrito al final.
  const caja = $("cajon-mosaico");
  const r = caja.getBoundingClientRect();
  const dentro = x >= r.left - 8 && x <= r.right + 8 && y >= r.top - 8 && y <= r.bottom + 6;
  if (!dentro) { if (arr.desde === "barra" && arr.enMosaico) sacarDelMosaico(); return; }

  const hijos = [...caja.children];
  let objetivo = hijos.findIndex((t) => {
    const L = r.left + t.offsetLeft, T = r.top + t.offsetTop;
    return x >= L && x < L + t.offsetWidth && y >= T && y < T + t.offsetHeight;
  });
  if (objetivo === -1) {
    // En el hueco a la derecha del ultimo (misma fila): al final. En los espacios entre
    // cuadritos no cambia nada (los que vienen de la barra entran al final).
    const ultimo = hijos[hijos.length - 1];
    const alLado = !ultimo || (y >= r.top + ultimo.offsetTop && y <= r.top + ultimo.offsetTop + ultimo.offsetHeight
      && x > r.left + ultimo.offsetLeft + ultimo.offsetWidth);
    if (alLado) objetivo = arr.enMosaico ? hijos.length - 1 : hijos.length;
    else if (!arr.enMosaico) objetivo = hijos.length;
    else return;
  }
  if (arr.enMosaico && arr.orden.indexOf(arr.id) === objetivo) return;
  conFlip(() => {
    const o = arr.orden.filter((e) => e !== arr.id);
    o.splice(Math.min(objetivo, o.length), 0, arr.id);
    arr.orden = o;
    arr.enMosaico = true;
    pintarMosaico(o, arr.id);
  });
}

function soltar(cancelado) {
  const a = arr;
  arr = null;
  cancelAnimationFrame(a.raf);
  document.body.classList.remove("arrastrando");
  const barra = [...st.barra];
  let orden = st.orden;
  if (!cancelado && a.destino != null) {
    const j = a.destino, previo = barra[j];
    if (a.desde === "cajon") {
      orden = [...a.orden];
      const k = orden.indexOf(a.id);
      if (previo) orden[k] = previo; else orden.splice(k, 1);   // el de la barra toma el lugar del que bajo
    } else barra[a.espacio] = previo;                          // entre lugares de la barra: se cambian
    barra[j] = a.id;
  } else if (!cancelado && a.enMosaico) {
    orden = [...a.orden];
    if (a.desde === "barra") barra[a.espacio] = null;          // subio al menu: el lugar queda libre
  }
  const cambio = JSON.stringify([barra, orden]) !== JSON.stringify([st.barra, st.orden]);
  st.barra = barra;
  st.orden = orden;
  for (const e of op.riel.querySelectorAll(".destino")) e.classList.remove("destino");
  const enBarra = st.barra.includes(a.id);
  const llegada = enBarra ? op.riel.querySelector(`.riel-boton[data-elemento="${a.id}"]`) : cuadritos.get(a.id);
  const despues = conFlip(() => { pintarMosaico(st.orden); pintarBarra(); });
  asentar(a, llegada, despues.get(llegada), enBarra);
  if (cambio) guardar();
}

/** El fantasma vuela hasta donde quedo el elemento y desaparece; el elemento se ve al llegar. */
function asentar(a, llegada, rect, enBarra) {
  const f = a.fantasma;
  if (!llegada || !rect || sinMovimiento()) { f.remove(); return; }
  llegada.classList.add("llegando");
  const icono = f.querySelector(".tile-icono").getBoundingClientRect();
  const desdeX = a.p.x - a.dx, desdeY = a.p.y - a.dy;
  // centro del icono del fantasma (relativo a su esquina) -> centro del icono donde llega
  const cx = icono.left + icono.width / 2 - desdeX, cy = icono.top + icono.height / 2 - desdeY;
  const destinoIcono = llegada.querySelector(enBarra ? ".riel-icono" : ".tile-icono");
  const di = destinoIcono.getBoundingClientRect();
  // la llegada puede tener aun el transform del FLIP: se corrige con su rect final
  const actual = llegada.getBoundingClientRect();
  const finX = di.left - actual.left + rect.left + di.width / 2 - cx;
  const finY = di.top - actual.top + rect.top + di.height / 2 - cy;
  const escala = enBarra ? .62 : 1;
  const anim = f.animate([
    { transform: `translate3d(${desdeX}px, ${desdeY}px, 0)` },
    { transform: `translate3d(${finX}px, ${finY}px, 0)` },
  ], { duration: 220, easing: CURVA, fill: "forwards" });
  f.querySelector(".tile-cuerpo").animate([{ transform: "scale(1.08)" }, { transform: `scale(${escala})`, opacity: enBarra ? 0 : 1 }],
    { duration: 220, easing: CURVA, fill: "forwards" });
  const listo = () => { f.remove(); llegada.classList.remove("llegando"); };
  anim.finished.then(listo, listo);
  if (enBarra) setTimeout(() => llegada.classList.remove("llegando"), 120);   // el boton aparece mientras el fantasma se encoge
}

// ---------------------------------------------------------------- teclado

/** Flechas dentro de la rejilla (4 por fila), Inicio y Fin. */
function moverConFlechas(e) {
  if (!st.abierto || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(e.key)) return;
  const caja = $(st.pagina === "raiz" ? "cajon-mosaico" : "cajon-mosaico-ajustes");
  const botones = [...caja.querySelectorAll("button")];
  const i = botones.indexOf(document.activeElement);
  if (i === -1 || !botones.length) return;
  e.preventDefault();
  const columnas = getComputedStyle(caja).gridTemplateColumns.split(" ").length || 4;
  const salto = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -columnas, ArrowDown: columnas }[e.key];
  const n = e.key === "Home" ? 0 : e.key === "End" ? botones.length - 1 : Math.min(botones.length - 1, Math.max(0, i + salto));
  botones[n].focus();
}

// ---------------------------------------------------------------- arranque

/**
 * o.elementos: [{ id, nombre, icono, abrir(boton) }] lo que puede ir en la barra o el menu,
 *   en el orden por defecto (el mismo de backend/barra.py, ELEMENTOS).
 * o.porDefecto: los ids de la barra por defecto.
 * o.ajustes(): [{ id, nombre, icono, abrir, peligro? } | "Titulo de seccion"] segun permisos.
 * o.riel: el contenedor de los botones de la barra; o.botonMas; o.esCelular(); o.vistaActual().
 */
export function iniciar(o) {
  op = o;
  for (const el of op.elementos) cuadritos.set(el.id, crearCuadrito(el, { arrastrable: true }));
  cargarLocal();
  prepararHuecos();
  pintarBarra();
  for (const b of op.riel.querySelectorAll(".riel-boton[data-elemento]")) {
    if (b.dataset.elemento === "jarvis") continue;
    b.addEventListener("pointerdown", (e) => alApretar(e, b, "barra"));
    b.addEventListener("contextmenu", (e) => { if (st.editando) e.preventDefault(); });
  }
  $("cajon-velo").addEventListener("click", () => cerrar());
  $("cajon-editar").addEventListener("click", entrarAEdicion);
  $("cajon-listo").addEventListener("click", () => { salirDeEdicion(); $("cajon-editar").focus({ preventScroll: true }); });
  $("cajon-restablecer").addEventListener("click", restablecer);
  $("cajon-volver").addEventListener("click", () => irPagina("raiz"));
  $("cajon").addEventListener("keydown", moverConFlechas);
  // Pasar de celular a computadora (girar una tableta, achicar la ventana) con el panel abierto.
  matchMedia("(max-width: 900px)").addEventListener("change", () => cerrar());
  addEventListener("resize", () => { if (st.abierto) ubicar(st.boton); });
  cargarDelServidor();
}

export function irAAjustes() {
  if (!st.abierto) return;
  irPagina("ajustes");
}

/** Para estructura.js: si el clic en la barra debe ignorarse (editando o justo despues de arrastrar). */
export function clicBloqueado() {
  return st.editando || performance.now() < suprimirClicHasta;
}

export function refrescarActivo() { if (op) marcarActivo(); }
