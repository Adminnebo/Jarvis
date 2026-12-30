/* El visor de imagenes y PDF: la vista previa a pantalla completa de lo que llega al chat
   (fotos, cotizaciones, fichas tecnicas).

   - Se monta en la ventana de arriba si es del mismo sitio: en la app (estructura.html carga
     a Jarvis en un iframe) asi tapa tambien la barra de abajo y la de arriba. Si no se puede
     (Jarvis dentro de un panel de otro sitio), se monta en esta misma pagina.
   - Zoom: pellizco con dos dedos (centrado en los dedos), doble toque (1x <-> 2.5x donde se
     toco), Ctrl + rueda en la computadora y los botones + y -. Entre 1x y 5x. Con zoom, se
     mueve arrastrando (es un scroll normal del navegador).
   - PDF: pdf.js (vendor/pdfjs), todas las paginas una debajo de otra; al terminar un zoom se
     vuelven a pintar nitidas las que estan a la vista.
   - Se cierra con la X, Escape, tocando fuera del contenido (sin zoom) y con el boton atras
     de Android (una entrada en el historial, como el menu «Mas» en cajon.js).

   Uso: abrirVisor({ tipo: "imagen" | "pdf", url, titulo, original }) y cerrarVisor(); para
   manejarlo por voz o por chat (visor-ordenes.js), visorAbierto() y zoomVisor().
   «original» es el enlace de «Abrir aparte»; si es una URL data: (fotos del usuario o de los
   lentes) ese boton no sale. */

const ZOOM_MIN = 1;
const ZOOM_MAX = 5;
const ZOOM_DOBLE = 2.5;
const PASO_ORDEN = 1.6;          // «acércala más», «aléjala»
const PRIMER_ZOOM = 2;           // «dale zoom» con la foto entera: que se note
const ESPERA_CONTENIDO = 2200;   // lo que se espera a que cargue para contestar como quedó
// Tope de pixeles por pagina de PDF pintada (ancho x alto): mas que esto el telefono sufre.
const MAX_PIXELES_PAGINA = 12e6;
const RUTA_PDFJS = new URL("./vendor/pdfjs/pdf.min.mjs", import.meta.url).href;
const RUTA_TRABAJADOR = new URL("./vendor/pdfjs/pdf.worker.min.mjs", import.meta.url).href;

let actual = null;   // el visor abierto (uno a la vez)

/* La ventana donde va el visor: la de arriba si es del mismo sitio, si no esta. */
function ventanaDestino() {
  try {
    const arriba = window.top;
    if (arriba && arriba !== window && arriba.document?.body) return arriba;
  } catch { /* otro sitio: no se puede tocar */ }
  return window;
}

const CSS = `
.jv-visor {
  position: fixed; inset: 0; z-index: 2147483000;
  display: flex; flex-direction: column;
  background: #060608; color: #ececf0;
  font: 14px/1.4 Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  -webkit-tap-highlight-color: transparent;
}
.jv-visor * { box-sizing: border-box; }
.jv-visor-arriba {
  flex: none; display: flex; align-items: center; gap: 8px;
  padding: calc(8px + env(safe-area-inset-top)) calc(8px + env(safe-area-inset-right)) 8px calc(14px + env(safe-area-inset-left));
  background: rgba(17, 17, 19, 0.92); border-bottom: 1px solid #232327;
}
.jv-visor-titulo {
  flex: 1; min-width: 0; margin: 0; font-size: 15px; font-weight: 600;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.jv-visor-aparte {
  flex: none; display: inline-flex; align-items: center; height: 36px; padding: 0 12px;
  border: 1px solid #2f2f35; border-radius: 18px; color: #cfe4ff; text-decoration: none;
  font-size: 13px; white-space: nowrap;
}
.jv-visor-aparte[hidden] { display: none; }
.jv-visor-cerrar {
  flex: none; width: 44px; height: 44px; padding: 0; border: 0; border-radius: 50%;
  background: #232327; color: #fff; font-size: 26px; line-height: 44px; cursor: pointer;
}
.jv-visor-cerrar:hover, .jv-visor-cerrar:focus-visible { background: #34343b; outline: none; }
.jv-visor-lienzo {
  flex: 1; min-height: 0; display: flex; overflow: auto;
  touch-action: pan-x pan-y; overscroll-behavior: contain; -webkit-overflow-scrolling: touch;
}
.jv-visor-contenido { flex: none; margin: auto; }
.jv-visor-contenido.pdf { padding: 8px 0; display: flex; flex-direction: column; gap: 8px; }
.jv-visor-contenido img {
  display: block; width: 100%; height: 100%; user-select: none; -webkit-user-drag: none;
}
.jv-visor-pagina { display: block; width: 100%; background: #fff; box-shadow: 0 1px 6px rgba(0,0,0,.5); }
.jv-visor-aviso {
  margin: auto; max-width: 320px; padding: 20px; text-align: center; color: #b4b4bc;
}
.jv-visor-aviso a { color: #4da3ff; }
.jv-visor-abajo {
  flex: none; display: flex; align-items: center; justify-content: center; gap: 10px;
  padding: 8px calc(12px + env(safe-area-inset-right)) calc(10px + env(safe-area-inset-bottom)) calc(12px + env(safe-area-inset-left));
  background: rgba(17, 17, 19, 0.92); border-top: 1px solid #232327;
}
.jv-visor-boton {
  width: 44px; height: 44px; padding: 0; border: 1px solid #2f2f35; border-radius: 50%;
  background: #18181c; color: #fff; font-size: 22px; line-height: 1; cursor: pointer;
}
.jv-visor-boton:disabled { opacity: 0.35; cursor: default; }
.jv-visor-zoom { min-width: 48px; text-align: center; color: #b4b4bc; font-variant-numeric: tabular-nums; }
.jv-visor-paginas { min-width: 96px; text-align: center; color: #b4b4bc; font-variant-numeric: tabular-nums; }
.jv-visor-paginas[hidden] { display: none; }
`;

function ponerCss(doc) {
  if (doc.getElementById("jv-visor-css")) return;
  const estilo = doc.createElement("style");
  estilo.id = "jv-visor-css";
  estilo.textContent = CSS;
  doc.head.appendChild(estilo);
}

function crear(doc, etiqueta, clase, texto) {
  const nodo = doc.createElement(etiqueta);
  if (clase) nodo.className = clase;
  if (texto != null) nodo.textContent = texto;
  return nodo;
}

const limitar = (z) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z));
const esData = (enlace) => /^data:/i.test(enlace || "");

/**
 * Abre la vista previa. tipo: "imagen" o "pdf"; url: lo que se muestra; titulo: el nombre
 * arriba; original: el enlace de «Abrir aparte» (si no, la misma url; si es data:, no sale).
 */
export function abrirVisor({ tipo, url, titulo = "", original } = {}) {
  if (!url) return;
  // Si ya habia uno abierto, el nuevo se queda con su entrada del historial.
  const habia = actual;
  const reusarEntrada = !!(habia?.conHistoria && habia.ventana.history.state?.capa === "visor");
  cerrarVisor({ historia: false });

  const ventana = ventanaDestino();
  const doc = ventana.document;
  ponerCss(doc);

  // ---- La estructura
  const raiz = crear(doc, "div", "jv-visor");
  raiz.setAttribute("role", "dialog");
  raiz.setAttribute("aria-modal", "true");
  raiz.setAttribute("aria-label", titulo || "Vista previa");

  const arriba = crear(doc, "div", "jv-visor-arriba");
  const h = crear(doc, "p", "jv-visor-titulo", titulo || (tipo === "pdf" ? "Documento" : "Imagen"));
  const destinoAparte = original || url;
  const aparte = crear(doc, "a", "jv-visor-aparte", "Abrir aparte");
  if (esData(destinoAparte)) aparte.hidden = true;
  else {
    aparte.href = destinoAparte;
    aparte.target = "_blank";
    aparte.rel = "noopener";
  }
  const botonCerrar = crear(doc, "button", "jv-visor-cerrar", "×");
  botonCerrar.type = "button";
  botonCerrar.setAttribute("aria-label", "Cerrar");
  arriba.append(h, aparte, botonCerrar);

  const lienzo = crear(doc, "div", "jv-visor-lienzo");
  const contenido = crear(doc, "div", `jv-visor-contenido ${tipo === "pdf" ? "pdf" : "imagen"}`);
  lienzo.appendChild(contenido);

  const abajo = crear(doc, "div", "jv-visor-abajo");
  const menos = crear(doc, "button", "jv-visor-boton", "−");
  menos.type = "button";
  menos.setAttribute("aria-label", "Alejar");
  const textoZoom = crear(doc, "span", "jv-visor-zoom", "100 %");
  const mas = crear(doc, "button", "jv-visor-boton", "+");
  mas.type = "button";
  mas.setAttribute("aria-label", "Acercar");
  const textoPaginas = crear(doc, "span", "jv-visor-paginas");
  textoPaginas.hidden = tipo !== "pdf";
  abajo.append(menos, textoZoom, mas, textoPaginas);

  raiz.append(arriba, lienzo, abajo);

  // ---- El estado de este visor
  const v = {
    ventana, doc, raiz, lienzo, contenido, tipo,
    aparte: esData(destinoAparte) ? null : destinoAparte,
    zoom: 1,
    ancho: 0, alto: 0,           // tamano del contenido a 1x, en px CSS
    natural: null,
    cerrado: false,
    quitar: [],                  // listeners por quitar al cerrar
    pdf: null, paginas: [], tareaCarga: null, observador: null, relojNitido: 0,
    ignorarPop: false, conHistoria: false,
    listo: null, alListo: null,  // promesa: true al cargar, false si no se pudo o se cerró
    focoAntes: habia ? habia.focoAntes : document.activeElement,
    overflowAntes: habia && habia.doc === doc ? habia.overflowAntes : doc.documentElement.style.overflow,
  };
  v.listo = new Promise((r) => { v.alListo = r; });
  actual = v;

  const escuchar = (blanco, evento, fn, opciones) => {
    blanco.addEventListener(evento, fn, opciones);
    v.quitar.push(() => blanco.removeEventListener(evento, fn, opciones));
  };

  doc.body.appendChild(raiz);
  doc.documentElement.style.overflow = "hidden";   // el fondo no se mueve
  botonCerrar.focus({ preventScroll: true });

  // ---- Tamano y zoom
  function aplicarTamano() {
    contenido.style.width = `${Math.round(v.ancho * v.zoom)}px`;
    if (tipo !== "pdf") contenido.style.height = `${Math.round(v.alto * v.zoom)}px`;
    textoZoom.textContent = `${Math.round(v.zoom * 100)} %`;
    menos.disabled = v.zoom <= ZOOM_MIN + 0.001;
    mas.disabled = v.zoom >= ZOOM_MAX - 0.001;
  }

  /* Cambia el zoom dejando quieto el punto (x, y) del lienzo (px desde su esquina). */
  function fijarZoom(nuevo, x, y) {
    nuevo = limitar(nuevo);
    if (Math.abs(nuevo - v.zoom) < 0.001 || !v.ancho) return;
    const marco = lienzo.getBoundingClientRect();
    if (x == null) { x = marco.width / 2; y = marco.height / 2; }
    const antes = contenido.getBoundingClientRect();
    const fx = antes.width ? (marco.left + x - antes.left) / antes.width : 0.5;
    const fy = antes.height ? (marco.top + y - antes.top) / antes.height : 0.5;
    v.zoom = nuevo;
    aplicarTamano();
    const despues = contenido.getBoundingClientRect();
    lienzo.scrollLeft += despues.left + fx * despues.width - (marco.left + x);
    lienzo.scrollTop += despues.top + fy * despues.height - (marco.top + y);
    pedirNitido();
  }
  v.fijarZoom = fijarZoom;

  /* El tamano a 1x: la imagen entera a la vista; el PDF al ancho de la pantalla. */
  function medirBase() {
    const W = lienzo.clientWidth;
    const H = lienzo.clientHeight;
    if (tipo === "pdf") {
      v.ancho = Math.max(200, Math.min(W - 16, 900));
    } else if (v.natural) {
      const { w, h: alto } = v.natural;
      const escala = Math.min(W / w, H / alto);
      v.ancho = w * escala;
      v.alto = alto * escala;
    }
    aplicarTamano();
  }

  function pedirNitido() {
    if (tipo !== "pdf") return;
    clearTimeout(v.relojNitido);
    v.relojNitido = setTimeout(() => repintarVisibles(v), 220);
  }

  // ---- Gestos: pellizco (touch), doble toque, Ctrl + rueda
  let pellizco = null;
  let ultimoToque = null;
  let huboPellizco = false;
  let inicioToque = null;

  const distancia = (a, b) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);

  escuchar(lienzo, "touchstart", (e) => {
    if (e.touches.length === 2) {
      const [a, b] = e.touches;
      pellizco = { d0: distancia(a, b) || 1, z0: v.zoom };
      huboPellizco = true;
    } else if (e.touches.length === 1) {
      huboPellizco = false;
      inicioToque = { x: e.touches[0].clientX, y: e.touches[0].clientY, t: Date.now() };
    }
  }, { passive: true });

  escuchar(lienzo, "touchmove", (e) => {
    if (!pellizco || e.touches.length !== 2) return;
    e.preventDefault();   // dos dedos: el zoom es nuestro, no un scroll
    const [a, b] = e.touches;
    const marco = lienzo.getBoundingClientRect();
    const cx = (a.clientX + b.clientX) / 2 - marco.left;
    const cy = (a.clientY + b.clientY) / 2 - marco.top;
    fijarZoom(pellizco.z0 * (distancia(a, b) / pellizco.d0), cx, cy);
  }, { passive: false });

  escuchar(lienzo, "touchend", (e) => {
    if (e.touches.length < 2) pellizco = null;
    if (e.touches.length || huboPellizco || !inicioToque) return;
    // Un toque corto y sin moverse: puede ser el segundo de un doble toque.
    const t = e.changedTouches[0];
    const quieto = Math.hypot(t.clientX - inicioToque.x, t.clientY - inicioToque.y) < 12;
    if (!quieto || Date.now() - inicioToque.t > 350) { ultimoToque = null; return; }
    const ahora = Date.now();
    if (ultimoToque && ahora - ultimoToque.t < 320 &&
        Math.hypot(t.clientX - ultimoToque.x, t.clientY - ultimoToque.y) < 40) {
      ultimoToque = null;
      e.preventDefault();   // que no salga el clic (cerraria al tocar fuera)
      dobleToque(t.clientX, t.clientY);
    } else {
      ultimoToque = { x: t.clientX, y: t.clientY, t: ahora };
    }
  }, { passive: false });

  let ultimoDoble = 0;
  function dobleToque(clientX, clientY) {
    ultimoDoble = Date.now();
    const marco = lienzo.getBoundingClientRect();
    fijarZoom(v.zoom > 1.01 ? 1 : ZOOM_DOBLE, clientX - marco.left, clientY - marco.top);
  }

  // Con mouse; en el telefono ya lo atendio touchend (y no se hace dos veces).
  escuchar(lienzo, "dblclick", (e) => {
    if (Date.now() - ultimoDoble < 500) return;
    dobleToque(e.clientX, e.clientY);
  });

  escuchar(lienzo, "wheel", (e) => {
    if (!e.ctrlKey && !e.metaKey) return;   // sin Ctrl la rueda mueve, como siempre
    e.preventDefault();
    const marco = lienzo.getBoundingClientRect();
    fijarZoom(v.zoom * Math.exp(-e.deltaY * 0.0025), e.clientX - marco.left, e.clientY - marco.top);
  }, { passive: false });

  // Tocar fuera del contenido (en lo oscuro) sin zoom: cerrar.
  let cerrarAlSoltar = false;
  escuchar(lienzo, "pointerdown", (e) => {
    cerrarAlSoltar = (e.target === lienzo || e.target.classList.contains("jv-visor-aviso")) && v.zoom <= 1.01;
  });
  escuchar(lienzo, "click", (e) => {
    const fuera = e.target === lienzo || e.target.classList.contains("jv-visor-aviso");
    if (cerrarAlSoltar && fuera && v.zoom <= 1.01) cerrarVisor();
    cerrarAlSoltar = false;
  });

  escuchar(menos, "click", () => fijarZoom(v.zoom / 1.5));
  escuchar(mas, "click", () => fijarZoom(v.zoom * 1.5));
  escuchar(botonCerrar, "click", () => cerrarVisor());

  // Escape: en la ventana del visor y en esta (el foco puede seguir en el iframe).
  const alTeclado = (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); cerrarVisor(); }
    else if ((e.key === "+" || e.key === "=") && !e.ctrlKey && !e.metaKey) fijarZoom(v.zoom * 1.5);
    else if (e.key === "-" && !e.ctrlKey && !e.metaKey) fijarZoom(v.zoom / 1.5);
  };
  escuchar(doc, "keydown", alTeclado, true);
  if (doc !== document) escuchar(document, "keydown", alTeclado, true);

  // Girar el telefono o cambiar el tamano de la ventana: se vuelve a medir.
  escuchar(ventana, "resize", () => { const z = v.zoom; v.zoom = 1; medirBase(); fijarZoom(z); });

  // Si esta pagina (el iframe de Jarvis) se va, el visor de arriba se va con ella.
  if (ventana !== window) escuchar(window, "pagehide", () => cerrarVisor({ historia: false }));

  // ---- El atras de Android (y del navegador): una entrada en el historial
  if (reusarEntrada) v.conHistoria = true;
  else {
    try {
      ventana.history.pushState({ capa: "visor" }, "", ventana.location.href);
      v.conHistoria = true;
    } catch { v.conHistoria = false; }
  }
  escuchar(ventana, "popstate", () => {
    if (v.ignorarPop) { v.ignorarPop = false; return; }
    cerrarVisor({ historia: false });
  });

  // ---- El contenido
  if (tipo === "pdf") cargarPdf(v, url, { medirBase, textoPaginas });
  else cargarImagen(v, url, titulo, medirBase);
}

function cargarImagen(v, url, titulo, medirBase) {
  const img = v.doc.createElement("img");
  img.alt = titulo || "Imagen";
  img.decoding = "async";
  img.draggable = false;
  img.onload = () => {
    if (v.cerrado) return;
    v.natural = { w: img.naturalWidth || 1, h: img.naturalHeight || 1 };
    medirBase();
    v.alListo(true);
  };
  img.onerror = () => {
    if (v.cerrado) return;
    mostrarAviso(v, "No pude cargar esta imagen.");
  };
  img.src = url;
  v.contenido.appendChild(img);
}

function mostrarAviso(v, texto) {
  v.alListo(false);
  v.contenido.remove();
  const aviso = crear(v.doc, "div", "jv-visor-aviso");
  aviso.append(crear(v.doc, "p", null, texto));
  if (v.aparte) {
    const enlace = crear(v.doc, "a", null, "Abrirlo aparte");
    enlace.href = v.aparte;
    enlace.target = "_blank";
    enlace.rel = "noopener";
    aviso.append(enlace);
  }
  v.lienzo.appendChild(aviso);
}

// ---------------------------------------------------------------- PDF

let pdfjsCargado = null;
function pdfjs() {
  if (!pdfjsCargado) {
    pdfjsCargado = import(RUTA_PDFJS).then((m) => {
      m.GlobalWorkerOptions.workerSrc = RUTA_TRABAJADOR;
      return m;
    });
    pdfjsCargado.catch(() => { pdfjsCargado = null; });
  }
  return pdfjsCargado;
}

async function cargarPdf(v, url, { medirBase, textoPaginas }) {
  const cargando = crear(v.doc, "p", "jv-visor-aviso", "Cargando…");
  v.contenido.appendChild(cargando);
  medirBase();
  try {
    const lib = await pdfjs();
    if (v.cerrado) return;
    // La url puede ser relativa (/api/...): pdf.js la resuelve contra esta pagina.
    // ownerDocument: el visor vive en la ventana de arriba y pdf.js registra las letras del
    // PDF en ESE documento; sin esto las registraba en el de Jarvis (el iframe) y los canvas
    // de arriba no las encontraban: cuadritos en vez de texto (las cotizaciones de JH).
    // Las fuentes estandar y los cmaps, para los PDF que no traen sus letras dentro.
    const base = new URL("./vendor/pdfjs/", import.meta.url).href;
    v.tareaCarga = lib.getDocument({
      url: new URL(url, location.href).href, isEvalSupported: false, ownerDocument: v.doc,
      standardFontDataUrl: base + "standard_fonts/", cMapUrl: base + "cmaps/", cMapPacked: true,
    });
    const pdf = await v.tareaCarga.promise;
    if (v.cerrado) { pdf.destroy(); return; }
    v.pdf = pdf;
    cargando.remove();

    // Un canvas por pagina, con su proporcion ya puesta (el alto no salta al pintar).
    for (let n = 1; n <= pdf.numPages; n++) {
      const pagina = await pdf.getPage(n);
      if (v.cerrado) return;
      const vista = pagina.getViewport({ scale: 1 });
      const canvas = v.doc.createElement("canvas");
      canvas.className = "jv-visor-pagina";
      canvas.style.aspectRatio = `${vista.width} / ${vista.height}`;
      canvas.dataset.n = String(n);
      v.contenido.appendChild(canvas);
      v.paginas.push({ n, pagina, canvas, ancho: vista.width, pintada: 0, tarea: null, visible: false });
    }
    textoPaginas.textContent = `Página 1 de ${pdf.numPages}`;
    v.alListo(true);

    // Se pinta (o se vuelve a pintar nitida) cada pagina cuando entra a la vista.
    v.observador = new v.ventana.IntersectionObserver((entradas) => {
      for (const e of entradas) {
        const p = v.paginas[Number(e.target.dataset.n) - 1];
        p.visible = e.isIntersecting;
        if (e.isIntersecting) pintar(v, p);
      }
    }, { root: v.lienzo, rootMargin: "200px 0px" });
    v.paginas.forEach((p) => v.observador.observe(p.canvas));

    // «Pagina x de N»: la que ocupa el centro de la pantalla.
    const alMover = () => {
      const marco = v.lienzo.getBoundingClientRect();
      const centro = marco.top + marco.height / 2;
      let n = 1;
      for (const p of v.paginas) if (p.canvas.getBoundingClientRect().top <= centro) n = p.n;
      textoPaginas.textContent = `Página ${n} de ${v.paginas.length}`;
    };
    v.lienzo.addEventListener("scroll", alMover, { passive: true });
    v.quitar.push(() => v.lienzo.removeEventListener("scroll", alMover));
  } catch (error) {
    if (v.cerrado) return;
    console.warn("visor: no pude abrir el PDF", error);
    textoPaginas.hidden = true;
    mostrarAviso(v, "No pude mostrar este PDF aquí.");
  }
}

/* La resolucion que toca para una pagina con el zoom de ahora. */
function escalaDeseada(v, p) {
  const dpr = v.ventana.devicePixelRatio || 1;
  const anchoCss = p.canvas.clientWidth || v.ancho * v.zoom;
  const altoCss = p.canvas.clientHeight || anchoCss * 1.3;
  let escala = (anchoCss * dpr) / p.ancho;
  const pixeles = anchoCss * dpr * altoCss * dpr;
  if (pixeles > MAX_PIXELES_PAGINA) escala *= Math.sqrt(MAX_PIXELES_PAGINA / pixeles);
  return escala;
}

async function pintar(v, p) {
  if (v.cerrado) return;
  const escala = escalaDeseada(v, p);
  if (p.pintada && Math.abs(p.pintada - escala) / escala < 0.15) return;   // ya esta bien
  p.tarea?.cancel();
  const vista = p.pagina.getViewport({ scale: escala });
  // Se pinta en un canvas aparte y se copia al terminar: no se ve en blanco mientras tanto.
  const nuevo = v.doc.createElement("canvas");
  nuevo.width = Math.floor(vista.width);
  nuevo.height = Math.floor(vista.height);
  const tarea = p.pagina.render({ canvasContext: nuevo.getContext("2d"), viewport: vista });
  p.tarea = tarea;
  try {
    await tarea.promise;
  } catch {
    return;   // cancelada (otro zoom) o el visor se cerro
  }
  if (v.cerrado || p.tarea !== tarea) return;
  p.tarea = null;
  p.canvas.width = nuevo.width;
  p.canvas.height = nuevo.height;
  p.canvas.getContext("2d").drawImage(nuevo, 0, 0);
  nuevo.width = nuevo.height = 0;
  p.pintada = escala;
}

function repintarVisibles(v) {
  if (v.cerrado) return;
  for (const p of v.paginas) if (p.visible) pintar(v, p);
}

// ---------------------------------------------------------------- Manejarlo hablando

export const visorAbierto = () => Boolean(actual);

/**
 * Acerca (sentido 1) o aleja (-1) lo que está abierto; con 0 solo espera a que cargue.
 * Devuelve { zoom, antes } (1 = entera), { error: true } si no se pudo cargar o { cargando: true }
 * si tarda (el zoom se aplica igual en cuanto carga). null = no hay nada abierto.
 */
export async function zoomVisor(sentido) {
  const v = actual;
  if (!v) return null;
  const hecho = v.listo.then((bien) => {
    if (!bien || v.cerrado) return { error: true };
    const antes = v.zoom;
    if (sentido > 0) v.fijarZoom(Math.max(v.zoom * PASO_ORDEN, PRIMER_ZOOM));
    else if (sentido < 0) v.fijarZoom(v.zoom / PASO_ORDEN < 1.2 ? 1 : v.zoom / PASO_ORDEN);
    return { zoom: v.zoom, antes };
  });
  return Promise.race([hecho, new Promise((r) => setTimeout(() => r({ cargando: true }), ESPERA_CONTENIDO))]);
}

// ---------------------------------------------------------------- Cerrar

/**
 * Cierra el visor si esta abierto. historia=false cuando ya se volvio atras (popstate) o
 * cuando otro visor se queda con la entrada; si no, se gasta la entrada que puso al abrirse.
 */
export function cerrarVisor({ historia = true } = {}) {
  const v = actual;
  if (!v || v.cerrado) return false;
  v.cerrado = true;
  v.alListo(false);
  actual = null;

  clearTimeout(v.relojNitido);
  v.observador?.disconnect();
  for (const p of v.paginas) {
    p.tarea?.cancel();
    p.pagina.cleanup?.();
    p.canvas.width = p.canvas.height = 0;   // suelta la memoria de cada pagina
  }
  v.tareaCarga?.destroy?.();
  v.pdf?.destroy?.();

  if (historia && v.conHistoria && v.ventana.history.state?.capa === "visor") {
    // El popstate de esta vuelta atras no debe cerrar nada mas: se lo traga este visor
    // y despues suelta sus listeners.
    v.ignorarPop = true;
    const soltar = () => v.quitar.forEach((q) => q());
    v.ventana.addEventListener("popstate", () => setTimeout(soltar, 0), { once: true });
    setTimeout(soltar, 1500);   // por si el popstate no llega
    v.ventana.history.back();
  } else {
    v.quitar.forEach((q) => q());
  }

  v.raiz.remove();
  if (!actual || actual.doc !== v.doc) v.doc.documentElement.style.overflow = v.overflowAntes;
  if (!actual) try { v.focoAntes?.focus?.({ preventScroll: true }); } catch { /* ya no esta */ }
  return true;
}
