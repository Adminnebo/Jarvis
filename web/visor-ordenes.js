/* El visor del chat, tocando o hablando: que foto o PDF se abre y que hacer con lo que pide
   Jarvis («muéstramela en grande», «dale zoom», «aléjala», «ciérrala», «ponla aquí»).

   Las órdenes van a la que esté abierta o, si no hay, a la última del chat. Cada una contesta lo
   que pasó de verdad: en la voz en vivo eso es lo que oye el modelo. visor.js se carga a la
   primera (trae pdf.js); si no carga, tocar la foto la abre aparte como antes. */

const SE_ABREN = "a.adjunto-imagen, a.adjunto-ficha:not(.adjunto-meet), .mensaje.imagen img";
const NO_HAY = "En el chat no hay ninguna foto ni PDF. Dilo así, corto.";
const NADA_ABIERTO = "No hay ninguna foto ni PDF abierto ahora mismo. Dilo así, corto.";
const NO_CARGA = "No se pudo cargar en pantalla. Dilo así, corto.";

/** Lo que necesita abrirVisor() de una foto o ficha del chat. */
export function datosDe(nodo) {
  if (nodo.matches("img")) return { tipo: "imagen", url: nodo.src, titulo: nodo.alt || "Imagen", original: nodo.src };
  return nodo.matches(".adjunto-imagen")
    ? { tipo: "imagen", url: nodo.querySelector("img")?.src || nodo.href, titulo: nodo.title, original: nodo.href }
    : { tipo: "pdf", url: nodo.href, titulo: nodo.title || nodo.textContent, original: nodo.href };
}

export function crearVisorDelChat(conversacion, { alAgregar = () => {}, cargar = () => import("./visor.js") } = {}) {
  let visor = null;      // visor.js, cuando ya se cargó
  let abiertoCon = null; // la última del chat cuando se abrió: si llega otra, «ábrela» es la nueva
  let cola = Promise.resolve();

  const ultima = () => [...conversacion.querySelectorAll(SE_ABREN)].at(-1) || null;
  const abierto = () => Boolean(visor?.visorAbierto());

  async function abrir(nodo) {
    visor = await cargar();
    abiertoCon = ultima();
    visor.abrirVisor(datosDe(nodo));
  }

  conversacion.addEventListener("click", (evento) => {
    const nodo = evento.target.closest(SE_ABREN);
    if (!nodo) return;
    evento.preventDefault();
    abrir(nodo).catch(() => window.open(datosDe(nodo).original, "_blank", "noopener"));
  });

  function ponerOtraVez(nodo) {
    const burbuja = nodo.closest(".mensaje");
    const copia = burbuja.cloneNode(true);
    if (nodo.matches("img")) copia.classList.replace("usuario", "jarvis");   // ahora la pone Jarvis
    copia.querySelector(".archivo-texto")?.remove();
    for (const imagen of copia.querySelectorAll("img")) {   // al cargar crece: que quede a la vista
      imagen.loading = "eager";
      imagen.onload = () => alAgregar();
    }
    conversacion.append(copia);
    alAgregar();
  }

  async function una(accion) {
    const nodo = ultima();
    if (accion === "cerrar") {
      return visor?.cerrarVisor() ? "Cerrada; se ve el chat otra vez. Dilo corto." : NADA_ABIERTO;
    }
    if (accion === "alejar" && !abierto()) return NADA_ABIERTO;
    if (!nodo && !abierto()) return NO_HAY;
    if (accion === "mostrar") {
      if (!nodo) return NO_HAY;
      ponerOtraVez(nodo);
      return "Puesta otra vez al final del chat. Dilo corto.";
    }
    if (!abierto() || (accion === "abrir" && nodo && nodo !== abiertoCon)) await abrir(nodo);
    const quedo = await visor.zoomVisor({ acercar: 1, alejar: -1 }[accion] || 0);
    if (!quedo || quedo.error) return NO_CARGA;
    if (quedo.cargando) return "Abierta; todavía está cargando. Dilo corto.";
    const zoom = `${Math.round(quedo.zoom * 100)} %`;
    if (accion === "abrir") return "Abierta a pantalla completa. Dilo corto.";
    if (quedo.zoom === quedo.antes) {
      return accion === "acercar" ? `Ya está al máximo (${zoom}). Dilo corto.` : "Ya se ve entera, no se aleja más. Dilo corto.";
    }
    return `${accion === "acercar" ? "Acercada" : "Alejada"}: está al ${zoom}. Dilo corto, sin la cifra.`;
  }

  return {
    abierto,
    cerrar: () => Boolean(visor?.cerrarVisor()),
    /** Cómo está esta pantalla, para el servidor (backend/visor.py). */
    estado: () => (abierto() ? "abierto" : ultima() ? "hay" : "nada"),
    /** Cumple las órdenes en fila (dos seguidas no se pisan) y devuelve qué pasó con la última. */
    cumplir(acciones) {
      cola = cola.then(async () => {
        let paso = "";
        for (const accion of acciones) paso = await una(accion).catch(() => NO_CARGA);
        return paso;
      });
      return cola;
    },
  };
}
