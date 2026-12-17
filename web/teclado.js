/* El teclado del telefono y la barra de abajo de la estructura (/).

   Con el teclado abierto, encima de el solo queda lo que se esta escribiendo (p. ej. la caja
   de mensaje de WhatsApp): la barra de abajo (Jarvis, WhatsApp, Correo…) se esconde, y vuelve
   sola al cerrarse el teclado (atras de Android, tocar fuera, enviar y salir del campo).

   Como se sabe que el teclado esta abierto: hay un campo de escribir con el foco (aqui o dentro
   de una app, que son marcos del mismo origen) y la ventana es bastante mas baja que su alto de
   siempre con ese ancho. En el APK la pagina se achica lo que mide el teclado (MainActivity,
   ajustarABarrasDelSistema). Solo el foco no alcanza: el atras de Android cierra el teclado y el
   campo sigue con el foco. Solo el alto tampoco: la ventana se achica por otras cosas.

   No hace nada con teclado fisico ni en la computadora (la ventana no se achica, o el puntero
   no es tactil), ni donde el teclado se pone encima de la pagina sin achicarla (Safari del
   iPhone, Chrome del telefono): ahi la barra ya queda debajo del teclado. */

const UMBRAL = 150;   // px: un teclado mide mas; la barra de direcciones de Chrome, menos
const NO_SON_DE_ESCRIBIR = new Set(["button", "checkbox", "color", "file", "hidden", "image", "radio", "range", "reset", "submit"]);
const altoDeSiempre = new Map();   // ancho de la ventana -> su alto sin teclado
const tactil = matchMedia("(pointer: coarse)");

function esDeEscribir(el) {
  if (!el || el.disabled || el.readOnly) return false;
  if (el.isContentEditable) return true;
  if (el.tagName === "TEXTAREA") return true;
  return el.tagName === "INPUT" && !NO_SON_DE_ESCRIBIR.has(el.type);
}

/** El campo con el foco, aunque este dentro de un marco (y de un marco dentro de otro). */
function campoConFoco() {
  let el = document.activeElement;
  while (el?.tagName === "IFRAME") {
    try { el = el.contentDocument?.activeElement; } catch { return null; }   // otro origen
  }
  return esDeEscribir(el) ? el : null;
}

/** `medir`: viene de un cambio de tamaño (no de un cambio de foco). */
function revisar(medir = false) {
  const ancho = window.innerWidth;
  const alto = window.innerHeight;
  const campo = campoConFoco();
  let siempre = altoDeSiempre.get(ancho);
  // Sin nada escribiendose, el alto de ahora es el de siempre (puede bajar: pantalla dividida).
  // Escribiendo, solo puede subir. Al cambiar el foco no se mide: entre que un campo pierde el
  // foco y el otro lo gana, el teclado sigue abierto.
  if (siempre === undefined || alto > siempre || (medir && !campo)) {
    siempre = alto;
    altoDeSiempre.set(ancho, alto);
  }
  const abierto = Boolean(campo) && tactil.matches && siempre - alto > UMBRAL;
  document.documentElement.classList.toggle("teclado-abierto", abierto);
}

let espera = 0;
const alPerderElFoco = () => { clearTimeout(espera); espera = setTimeout(revisar, 120); };
const alTomarElFoco = () => { clearTimeout(espera); revisar(); };

/** Los focos de dentro de un marco no le llegan a esta ventana: se escuchan en el marco. */
function vigilarMarco(marco) {
  const enganchar = () => {
    try {
      const w = marco.contentWindow;
      if (!w || w.__jarvisTeclado) return;
      w.__jarvisTeclado = true;
      w.addEventListener("focusin", alTomarElFoco);
      w.addEventListener("focusout", alPerderElFoco);
    } catch { /* otro origen: solo queda el tamaño */ }
  };
  marco.addEventListener("load", enganchar);   // cada vez que el marco carga una pagina
  enganchar();
}

export function iniciar() {
  window.addEventListener("resize", () => revisar(true));
  window.visualViewport?.addEventListener("resize", () => revisar(true));
  window.addEventListener("orientationchange", () => revisar(true));
  document.addEventListener("focusin", alTomarElFoco);
  document.addEventListener("focusout", alPerderElFoco);
  document.querySelectorAll("iframe").forEach(vigilarMarco);
  new MutationObserver((cambios) => {
    for (const c of cambios) {
      for (const n of c.addedNodes) {
        if (n.tagName === "IFRAME") vigilarMarco(n);
        else n.querySelectorAll?.("iframe").forEach(vigilarMarco);
      }
    }
  }).observe(document.body, { childList: true, subtree: true });
  revisar(true);
}
