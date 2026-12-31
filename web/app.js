/* Interfaz de Jarvis.

   Dos modos que comparten memoria e historial:
     - texto: escribes o dictas con la Web Speech API, responde el backend.
     - voz en vivo: audio directo con OpenAI Realtime sobre WebRTC; en la app del
       telefono, con los lentes conectados, va por los lentes (lentes.js). */

import { crearSesionDeVoz } from "./voz.js";
import { crearSesionDeLentes, vozPorLentes } from "./lentes.js";
import { abrirPanelFuentes } from "./fuentes.js";
import { abrirPanelConsumo } from "./consumo.js";
import { prepararImagen } from "./imagen.js";
import { ACEPTA, burbujaDeArchivo, prepararArchivo, tarjetaDeArchivo } from "./adjunto.js";
import { abrirPanelIntegraciones } from "./integraciones.js";
import { iniciarAvisos } from "./avisos.js";
import { abrirPanelOrganizacion } from "./organizacion.js";
import { abrirPanelCuentas } from "./cuentas.js";
import { abrirPanelAsistente } from "./asistente.js";
import { configurarAvatar } from "./avatar.js";
import { configurarMesa, refrescar as refrescarMesa } from "./mesa.js";
import { sincronizarAgenda } from "./agenda.js";
import { confirmar } from "./dialogo.js";
import { cerrarDialogo } from "./atras.js";
import { tocarSinCerrarElTeclado } from "./tocar.js";
import { crearOrdenEnVivo } from "./orden-vivo.js";
import { crearVisorDelChat } from "./visor-ordenes.js";

const $ = (id) => document.getElementById(id);

const orbe = $("orbe");
const pieOrbe = $("pie-orbe");
const estadoCorto = $("estado-corto");   // la linea bajo el nombre (telefono)
const conversacion = $("conversacion");
const campo = $("campo");
const btnMicrofono = $("btn-microfono");
const casillaManosLibres = $("manos-libres");
const puntoEstado = $("punto-estado");

const btnVivo = $("btn-vivo");
const btnImagen = $("btn-imagen");
const archivoImagen = $("archivo-imagen");
const btnEnviar = $("btn-enviar");
const barraEntrada = document.querySelector(".entrada");
const cajaArchivo = $("archivo-listo");

let ocupado = false;       // hay una respuesta en curso
let escuchando = false;    // el microfono esta abierto
let queremosEscuchar = false;
let sesionViva = null;     // sesion de voz en vivo, si esta activa
let archivoListo = null;   // el archivo elegido para el proximo mensaje (adjunto.js)
let preparando = false;    // se eligio uno y todavia se esta achicando la foto

// --------------------------------------------------------------------------
// Estado visual
// --------------------------------------------------------------------------

function estadoVisual(modo, texto) {
  orbe.classList.remove("escuchando", "pensando", "hablando");
  if (modo) orbe.classList.add(modo);
  pieOrbe.textContent = texto;
  // En el telefono el estado va bajo el nombre, en una linea: en reposo, "En línea".
  estadoCorto.textContent = modo ? texto : "En línea";
}

function enReposo() {
  estadoVisual(
    null,
    casillaManosLibres.checked
      ? 'Escuchando. Di "Jarvis" para empezar.'
      : "Presiona el microfono o escribe"
  );
}

// --------------------------------------------------------------------------
// Burbujas de conversacion
// --------------------------------------------------------------------------

function burbuja(clase, texto = "") {
  const nodo = document.createElement("div");
  nodo.className = `mensaje ${clase}`;
  nodo.textContent = texto;
  conversacion.appendChild(nodo);
  aLoUltimo(clase.split(" ")[0] === "usuario");   // lo que manda la persona siempre la lleva abajo
  return nodo;
}

/* Como un chat: lo ultimo queda abajo, junto a la barra de escribir. Mientras la
   persona este abajo, lo nuevo (y cada trozo de una respuesta que va llegando) la
   mantiene ahi; si subio a leer lo viejo, no se la mueve. */
let pegadoAbajo = true;
conversacion.addEventListener("scroll", () => {
  pegadoAbajo = conversacion.scrollHeight - conversacion.scrollTop - conversacion.clientHeight < 80;
}, { passive: true });
function aLoUltimo(forzar = false) {
  if (forzar) pegadoAbajo = true;
  if (pegadoAbajo) conversacion.scrollTop = conversacion.scrollHeight;
}
// El teclado del telefono achica la vista: que no tape lo ultimo.
window.addEventListener("resize", () => aLoUltimo());

/* Imagenes y fichas tecnicas que manda Jarvis. Cada una abre el archivo
   original en otra pestana: la miniatura es para reconocerla, no para leerla. */
function burbujaDeAdjuntos(adjuntos) {
  const nodo = burbuja("jarvis adjuntos");
  for (const adjunto of adjuntos) {
    // Las cotizaciones se abren por Jarvis (bucket privado): su enlace pide
    // uno firmado cada vez, asi que no caduca en el historial.
    const destino = /^\/api\//.test(adjunto.enlace || "") ? adjunto.enlace : adjunto.url;
    if (!/^(https?:\/\/|\/api\/)/.test(destino || "")) continue;

    const enlace = document.createElement("a");
    enlace.href = destino;
    enlace.target = "_blank";
    enlace.rel = "noopener";
    enlace.title = adjunto.archivo || adjunto.titulo;

    if (adjunto.tipo === "imagen") {
      enlace.className = "adjunto-imagen";
      const imagen = document.createElement("img");
      imagen.src = adjunto.url;
      imagen.alt = adjunto.titulo;
      imagen.loading = "lazy";
      imagen.onload = aLoUltimo;
      const pie = document.createElement("span");
      pie.textContent = adjunto.titulo;
      enlace.append(imagen, pie);
    } else if (adjunto.tipo === "meet") {
      // Una videollamada que Jarvis creo (Meet o Teams): el boton para entrar (no caben en un marco).
      enlace.className = "adjunto-ficha adjunto-meet";
      enlace.textContent = `Entrar · ${adjunto.titulo}`;
    } else {
      enlace.className = "adjunto-ficha";
      enlace.textContent = adjunto.tipo === "cotizacion"
        ? adjunto.titulo
        : `Ficha técnica · ${adjunto.titulo}`;
    }
    nodo.appendChild(enlace);
  }
  aLoUltimo();
  return nodo;
}

// Tocar una imagen o un PDF del chat lo abre en el visor (visor.js): a pantalla completa,
// con zoom y una X para volver. Jarvis tambien lo maneja («dale zoom», «cierrala»).
const visorDelChat = crearVisorDelChat(conversacion, { alAgregar: () => aLoUltimo(true) });

/* Las ordenes de Jarvis para el visor. Devuelve lo que paso, para la voz; null si no habia. */
function ordenesDelVisor(adjuntos) {
  const acciones = adjuntos.filter((a) => a.tipo === "visor" && a.orden).map((a) => a.orden.accion);
  return acciones.length ? visorDelChat.cumplir(acciones) : null;
}

// Lo que queda en el historial como texto, para el modelo y por si falla la
// miniatura: que se mando, no las URLs.
function resumenDeAdjuntos(adjuntos) {
  const nombres = { imagen: "imagen", ficha: "ficha técnica", cotizacion: "cotización", meet: "enlace de la videollamada" };
  return `[Enviado al chat: ${adjuntos.map((a) => `${nombres[a.tipo] || a.tipo} de ${a.titulo}`).join(", ")}]`;
}

// --------------------------------------------------------------------------
// Voz de salida
// --------------------------------------------------------------------------

let vozElegida = null;
// El WebView de Android (el APK) no trae speechSynthesis: sin esto app.js se caia al
// cargar y la vista entera quedaba muerta (Integraciones, Voz en vivo...). Sin sintesis
// las respuestas solo se escriben; la voz en vivo no la usa (va por WebRTC).
const sintesis = window.speechSynthesis || null;

function elegirVoz() {
  if (!sintesis) return;
  const voces = sintesis.getVoices();
  if (!voces.length) return;
  // Preferimos una voz en espanol; si no hay, la que sea.
  vozElegida =
    voces.find((v) => /^es-(MX|US|419)/i.test(v.lang)) ||
    voces.find((v) => v.lang.toLowerCase().startsWith("es")) ||
    voces[0];
}
elegirVoz();
if (sintesis) sintesis.onvoiceschanged = elegirVoz;
// iPhone/iPad: el primer speak() tiene que salir de un toque. Sin esto la respuesta (que llega
// despues de un await) no sonaba. Un speak() mudo en el primer toque deja la voz habilitada.
if (sintesis) {
  const desbloquear = () => { try { const u = new SpeechSynthesisUtterance(" "); u.volume = 0; sintesis.speak(u); } catch { /* nada */ } };
  addEventListener("pointerdown", desbloquear, { once: true, capture: true });
  addEventListener("keydown", desbloquear, { once: true, capture: true });
}

const colaDeVoz = [];
let hablando = false;

function decir(texto) {
  const limpio = texto
    .replace(/[*_`#>]/g, "")          // restos de markdown
    .replace(/https?:\/\/\S+/g, "")   // los enlaces no se leen bien
    .trim();
  if (!limpio) return;

  colaDeVoz.push(limpio);
  if (!hablando) siguienteFrase();
}

function siguienteFrase() {
  if (!sintesis) colaDeVoz.length = 0;
  const frase = colaDeVoz.shift();
  if (frase === undefined) {
    hablando = false;
    if (!ocupado) {
      enReposo();
      if (queremosEscuchar) abrirMicrofono();
    }
    return;
  }

  hablando = true;
  // Mientras Jarvis habla cerramos el microfono para no oirse a si mismo.
  cerrarMicrofono();
  orbe.classList.add("hablando");

  const locucion = new SpeechSynthesisUtterance(frase);
  if (vozElegida) locucion.voice = vozElegida;
  locucion.lang = vozElegida?.lang || "es-MX";
  locucion.rate = 1.03;
  locucion.onend = () => {
    orbe.classList.remove("hablando");
    siguienteFrase();
  };
  locucion.onerror = locucion.onend;
  sintesis.speak(locucion);
}

function callar() {
  colaDeVoz.length = 0;
  sintesis?.cancel();
  hablando = false;
  orbe.classList.remove("hablando");
}

// --------------------------------------------------------------------------
// Voz de entrada
// --------------------------------------------------------------------------

const Reconocimiento =
  window.SpeechRecognition || window.webkitSpeechRecognition;

let reconocimiento = null;

if (Reconocimiento) {
  reconocimiento = new Reconocimiento();
  reconocimiento.lang = "es-MX";
  reconocimiento.continuous = true;
  reconocimiento.interimResults = true;

  reconocimiento.onstart = () => {
    escuchando = true;
    btnMicrofono.classList.add("activo");
    if (!ocupado && !hablando) estadoVisual("escuchando", "Te escucho...");
  };

  reconocimiento.onend = () => {
    escuchando = false;
    btnMicrofono.classList.remove("activo");
    // El navegador corta la escucha cada cierto tiempo; la reabrimos.
    if (queremosEscuchar && !hablando && !ocupado) {
      setTimeout(abrirMicrofono, 250);
    } else if (!queremosEscuchar && !ocupado && !hablando) {
      enReposo();
    }
  };

  reconocimiento.onerror = (evento) => {
    if (evento.error === "not-allowed" || evento.error === "service-not-allowed") {
      queremosEscuchar = false;
      casillaManosLibres.checked = false;
      burbuja("error", "El navegador bloqueo el microfono. Permitelo y vuelve a intentar.");
    }
    // 'no-speech' y 'aborted' son normales: los ignoramos y onend reabre.
  };

  reconocimiento.onresult = (evento) => {
    let parcial = "";
    let definitivo = "";

    for (let i = evento.resultIndex; i < evento.results.length; i++) {
      const texto = evento.results[i][0].transcript;
      if (evento.results[i].isFinal) definitivo += texto;
      else parcial += texto;
    }

    if (parcial && !ocupado) estadoVisual("escuchando", parcial.trim());
    if (!definitivo.trim()) return;

    const orden = casillaManosLibres.checked
      ? extraerTrasPalabraClave(definitivo)
      : definitivo.trim();

    if (orden === null) return;  // manos libres sin palabra clave: seguimos oyendo

    if (!casillaManosLibres.checked) cerrarMicrofono();

    if (!orden) {
      estadoVisual("escuchando", "Dime.");
      return;
    }
    enviar(orden);
  };
} else {
  btnMicrofono.disabled = true;
  btnMicrofono.title = "Este navegador no reconoce voz. Usa Chrome o Edge.";
  casillaManosLibres.disabled = true;
}

// El reconocimiento en espanol suele escribir mal el nombre; aceptamos variantes.
const PALABRA_CLAVE = /\b(jarvis|yarvis|harvis|charvis|jarbis|yarbis)\b/i;

function extraerTrasPalabraClave(texto) {
  const encontrada = texto.match(PALABRA_CLAVE);
  if (!encontrada) return null;
  return texto.slice(encontrada.index + encontrada[0].length).trim();
}

function abrirMicrofono() {
  if (!reconocimiento || escuchando) return;
  try {
    reconocimiento.start();
  } catch {
    // start() lanza si ya estaba arrancando; no hay nada que hacer.
  }
}

function cerrarMicrofono() {
  if (!reconocimiento || !escuchando) return;
  try {
    reconocimiento.stop();
  } catch {
    /* ignorado */
  }
}

btnMicrofono.addEventListener("click", () => {
  callar();
  if (escuchando) {
    queremosEscuchar = false;
    cerrarMicrofono();
  } else {
    queremosEscuchar = casillaManosLibres.checked;
    abrirMicrofono();
  }
});

casillaManosLibres.addEventListener("change", () => {
  queremosEscuchar = casillaManosLibres.checked;
  if (queremosEscuchar) abrirMicrofono();
  else cerrarMicrofono();
  if (!ocupado && !hablando) enReposo();
});

// En el telefono «Manos libres» no se muestra: si quedo encendido (se achico la ventana, o el
// navegador lo recordo al recargar) se apaga, porque seguiria botando todo lo dictado sin «Jarvis».
const enTelefono = window.matchMedia("(max-width: 720px)");
function sinManosLibresEnTelefono() {
  if (!enTelefono.matches || !casillaManosLibres.checked) return;
  casillaManosLibres.checked = false;
  casillaManosLibres.dispatchEvent(new Event("change"));
}
enTelefono.addEventListener("change", sinManosLibresEnTelefono);
window.addEventListener("pageshow", sinManosLibresEnTelefono);

// Barra espaciadora como pulsar-para-hablar, salvo mientras se escribe.
// Cuenta cualquier campo de texto, no solo el del chat: en los formularios
// de fuentes un espacio abriria el microfono en medio de una contrasena.
function escribiendo() {
  const activo = document.activeElement;
  // Con el foco en un boton (el clip, enviar), el espacio es para tocarlo.
  if (activo?.closest?.(".boton-clip, .boton-enviar, .archivo-listo button")) return true;
  return activo && (
    activo.tagName === "INPUT" ||
    activo.tagName === "TEXTAREA" ||
    activo.tagName === "SELECT" ||
    activo.isContentEditable
  );
}

document.addEventListener("keydown", (evento) => {
  if (evento.code === "Space" && !escribiendo()) {
    evento.preventDefault();
    btnMicrofono.click();
  }
});

// --------------------------------------------------------------------------
// Conversacion con el backend
// --------------------------------------------------------------------------

/* La barra segun lo que hay para enviar: con texto o un archivo sale «enviar» y, en el
   telefono, se guardan el microfono y la voz en vivo. En una llamada el archivo espera. */
const enLlamada = () => Boolean(sesionViva && !sesionViva.porLentes);
const hayParaEnviar = () => Boolean(campo.value.trim() || (archivoListo && !sesionViva));
function pintarBarra() {
  barraEntrada.classList.toggle("con-algo", hayParaEnviar());
  barraEntrada.classList.toggle("ocupada", (ocupado || preparando) && !enLlamada());
}
campo.addEventListener("input", pintarBarra);
campo.addEventListener("keydown", (evento) => {
  // isComposing: el Enter que acepta una palabra del teclado no es enviar.
  if (evento.key === "Enter" && !evento.isComposing) enviarLoEscrito();
});
tocarSinCerrarElTeclado(btnEnviar, () => enviarLoEscrito());

function enviarLoEscrito() {
  if (!hayParaEnviar()) return;
  // Mientras contesta no se manda otro: lo escrito se queda en la caja (antes se perdia).
  // Y si la foto no esta lista, el texto no sale sin ella.
  if ((ocupado || preparando) && !enLlamada()) return;

  const texto = campo.value.trim();
  campo.value = "";

  // En vivo el texto entra por el canal de datos y sale hablado. Por los lentes no hay
  // ese canal: lo escrito va al chat de siempre.
  if (sesionViva && !sesionViva.porLentes) {
    burbuja("usuario", texto);
    if (orden) orden.completar(orden.reservar(), ["user", texto]);
    else guardarTurno("user", texto);
    sesionViva.escribir(texto);
  } else {
    const archivo = sesionViva ? null : archivoListo;
    if (archivo) ponerArchivo(null);
    enviar(texto, archivo);
  }
  pintarBarra();
}

async function enviar(mensaje, archivo = null) {
  if (ocupado) return;
  ocupado = true;
  pintarBarra();
  callar();
  cerrarMicrofono();

  const enviado = archivo ? burbujaDeArchivo(burbuja, archivo, mensaje, aLoUltimo) : burbuja("usuario", mensaje);
  estadoVisual("pensando", "Pensando...");

  const nodoRespuesta = burbuja("jarvis");
  let completo = "";
  let porDecir = "";
  let usoHerramientas = false;
  let leido = false;   // con un archivo: ya se leyo y Jarvis empezo a contestar

  try {
    const respuesta = await (archivo ? mandarConArchivo(mensaje, archivo) : fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mensaje, contexto: contextoApps.texto, visor: visorDelChat.estado() }),
    }));

    if (!respuesta.ok) {
      // Si el servidor explico que paso, eso vale mas que el numero del estado.
      const motivo = await respuesta.json().then((d) => d.error).catch(() => null);
      throw Object.assign(new Error(motivo || `El servidor respondio ${respuesta.status}`), { delArchivo: Boolean(motivo) });
    }

    const lector = respuesta.body.getReader();
    const decodificador = new TextDecoder();
    let pendiente = "";

    while (true) {
      const { value, done } = await lector.read();
      if (done) break;

      pendiente += decodificador.decode(value, { stream: true });
      const bloques = pendiente.split("\n\n");
      pendiente = bloques.pop();

      for (const bloque of bloques) {
        const linea = bloque.split("\n").find((l) => l.startsWith("data: "));
        if (!linea) continue;

        const evento = JSON.parse(linea.slice(6));

        if (evento.tipo === "texto") {
          leido = true;
          completo += evento.dato;
          porDecir += evento.dato;
          nodoRespuesta.textContent = completo;
          aLoUltimo();

          // Hablamos frase por frase para no esperar a que termine todo.
          const corte = porDecir.search(/[.!?\n](?=\s|$)/);
          if (corte !== -1) {
            decir(porDecir.slice(0, corte + 1));
            porDecir = porDecir.slice(corte + 1);
          }
        } else if (evento.tipo === "leyendo") {
          estadoVisual("pensando", "Leyendo el archivo...");
        } else if (evento.tipo === "herramienta") {
          leido = true;
          estadoVisual("pensando", `Consultando ${evento.dato}...`);
          usoHerramientas = true;
        } else if (evento.tipo === "adjuntos") {
          const archivos = evento.dato.filter((a) => !a.orden);
          if (archivos.length) burbujaDeAdjuntos(archivos);
          ordenesDelVisor(evento.dato);
        } else if (evento.tipo === "aviso") {
          // Algo degradado, pero la respuesta sigue en camino.
          burbuja("error", evento.dato);
          conversacion.insertBefore(nodoRespuesta, null);
        } else if (evento.tipo === "error") {
          nodoRespuesta.remove();
          burbuja("error", evento.dato);
          completo = "";
          porDecir = "";
          if (archivo && !leido) devolverALaBarra(enviado, mensaje, archivo);
        }
      }
    }

    if (porDecir.trim()) decir(porDecir);
    if (!completo && nodoRespuesta.isConnected) nodoRespuesta.remove();
    // Si la mesa de cotizaciones cambio, la tabla se abre con lo nuevo.
    if (usoHerramientas) refrescarMesa({ abrir: "cambio" });
    if (usoHerramientas && EMBEBIDO) parent.postMessage({ tipo: "herramientas-usadas" }, location.origin);
  } catch (error) {
    nodoRespuesta.remove();
    burbuja("error", archivo && error.delArchivo ? error.message : `No pude conectar con el servidor: ${error.message}`);
    if (archivo && !leido) devolverALaBarra(enviado, mensaje, archivo);
  } finally {
    ocupado = false;
    pintarBarra();
    if (!hablando) {
      enReposo();
      if (queremosEscuchar) abrirMicrofono();
    }
    cargarEstado();
    if (avisosPorTraer) traerAvisos();
  }
}

// --------------------------------------------------------------------------
// Un archivo en el chat escrito (adjunto.js)
// --------------------------------------------------------------------------

function mandarConArchivo(mensaje, archivo) {
  const datos = new FormData();
  datos.append("archivo", archivo.contenido, archivo.nombre);
  datos.append("mensaje", mensaje);
  datos.append("contexto", contextoApps.texto);
  datos.append("visor", visorDelChat.estado());
  return fetch("/api/chat/archivo", { method: "POST", body: datos });
}

/** Lo que se va a mandar con el proximo mensaje, a la vista encima de la barra. null = nada. */
function ponerArchivo(archivo) {
  archivoListo = archivo;
  cajaArchivo.replaceChildren();
  cajaArchivo.hidden = !archivo;
  if (archivo) {
    const tarjeta = tarjetaDeArchivo(archivo);
    const quitar = document.createElement("button");
    quitar.type = "button";
    quitar.className = "archivo-quitar";
    quitar.setAttribute("aria-label", `Quitar ${archivo.nombre}`);
    quitar.textContent = "×";
    tocarSinCerrarElTeclado(quitar, () => ponerArchivo(null));
    tarjeta.append(quitar);
    cajaArchivo.append(tarjeta);
  }
  pintarBarra();
  aLoUltimo();
}

/** No se pudo leer: el archivo y el texto vuelven a la barra para mandarlos otra vez o cambiarlos. */
function devolverALaBarra(enviado, mensaje, archivo) {
  if (archivoListo || campo.value.trim()) return;   // ya esta escribiendo otra cosa
  enviado.remove();
  campo.value = mensaje;
  ponerArchivo(archivo);
}

// --------------------------------------------------------------------------
// Modo voz en vivo
// --------------------------------------------------------------------------

let burbujaViva = null;   // burbuja que se va llenando mientras Jarvis habla
let turnoVivo = null;     // su lugar en el historial (orden-vivo.js)
let orden = null;         // el orden de la conversacion en vivo (orden-vivo.js)

const medidor = $("medidor");
const barraMedidor = $("medidor-barra");
const umbralMedidor = $("medidor-umbral");

let colaDeGuardado = Promise.resolve();
function guardarTurno(...turno) {
  // De a uno y en orden: dos POST seguidos podian llegar al servidor al reves.
  colaDeGuardado = colaDeGuardado.then(() => guardarAhora(...turno));
  return colaDeGuardado;
}

async function guardarAhora(role, content, adjuntos = null) {
  try {
    await fetch("/api/conversacion/agregar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(adjuntos ? { role, content, adjuntos } : { role, content }),
    });
  } catch {
    // Que falle el guardado no debe cortar la conversacion.
  }
}

async function abrirVozEnVivo({ sola = false } = {}) {
  // En la app, con los lentes conectados, la conversacion va por ellos.
  btnVivo.disabled = true;
  const porLentes = await vozPorLentes();
  btnVivo.disabled = false;
  if (sesionViva) return;   // dos toques seguidos
  // El modo texto y el de voz se pelean por el microfono.
  callar();
  queremosEscuchar = false;
  casillaManosLibres.checked = false;
  cerrarMicrofono();
  btnMicrofono.disabled = true;
  casillaManosLibres.disabled = true;

  btnVivo.classList.add("activo");
  btnVivo.textContent = "Cortar";
  btnVivo.title = "Terminar la voz en vivo";
  btnVivo.setAttribute("aria-label", "Terminar la voz en vivo");
  document.body.classList.add("en-vivo");
  campo.placeholder = "Escribe y te responde hablando...";
  // Por los lentes no hay medidor ni adjuntar imagen: Jarvis les toma la foto.
  medidor.hidden = porLentes;
  btnImagen.hidden = porLentes;
  cajaArchivo.hidden = true;   // lo elegido para el chat escrito espera a que termine la llamada

  // Por los lentes, Jarvis guarda solo lo dicho en el historial (guardaSola).
  const guardar = (...turno) => { if (!sesionViva?.guardaSola) guardarTurno(...turno); };
  // Lo dicho se guarda en el orden de la pantalla, no en el que llegan los textos.
  orden = crearOrdenEnVivo({ crearBurbuja: burbuja, guardar, alCambiar: () => aLoUltimo() });
  const crear = porLentes ? crearSesionDeLentes : crearSesionDeVoz;
  sesionViva = crear({
    onEstado: (modo, texto) => {
      const animacion = { escuchando: "escuchando", conectando: "pensando" }[modo] || null;
      estadoVisual(animacion, texto);
      if (modo === "listo") contarleElContexto();   // antes de esto no hay por donde mandarlo
    },

    // Empezaste a hablar: tu burbuja (con puntos) va antes que la respuesta.
    onUsuarioEmpieza: (itemId) => orden?.empieza(itemId),
    onUsuarioCalla: (itemId) => orden?.calla(itemId),
    onUsuarioDescartado: (itemId) => orden?.descartar(itemId),

    onUsuario: (texto, itemId) => orden?.usuario(texto, itemId),

    onRespuestaParcial: (fragmento) => {
      if (!burbujaViva) {
        burbujaViva = burbuja("jarvis viva");
        turnoVivo = orden?.reservar();
      }
      burbujaViva.textContent += fragmento;
      orbe.classList.add("hablando");
      aLoUltimo();
    },

    onRespuestaCompleta: (texto) => {
      orbe.classList.remove("hablando");
      cerrarRespuestaViva(texto);
      cargarEstado();
    },

    // Si no llego el texto final de la respuesta (la cortaron), queda lo que se vio.
    onRespuestaFin: () => { if (burbujaViva) cerrarRespuestaViva(burbujaViva.textContent); },

    onNivel: (nivel, umbral, abierto) => {
      // Escala fija: por encima de 0.15 ya es voz claramente alta.
      const porcentaje = (valor) => Math.min(100, (valor / 0.15) * 100);
      barraMedidor.style.width = `${porcentaje(nivel)}%`;
      barraMedidor.classList.toggle("abierto", abierto);
      umbralMedidor.style.left = `${porcentaje(umbral)}%`;
    },

    onHerramienta: (nombre) => estadoVisual("pensando", `Consultando ${nombre}...`),

    // Lo que cambio algo de otra vista (el nombre de una reunion) la refresca, como en el chat.
    onHerramientaLista: (nombre) => {
      if (EMBEBIDO && nombre === "renombrar_reunion") parent.postMessage({ tipo: "herramientas-usadas" }, location.origin);
    },

    onAdjuntos: (todos) => {
      // Las ordenes para una pagina (mover la presentacion) no son archivos; las del visor se
      // cumplen aqui y lo que paso se le devuelve al modelo.
      const adjuntos = todos.filter((a) => !a.orden);
      if (!adjuntos.length) return ordenesDelVisor(todos);
      burbujaDeAdjuntos(adjuntos);
      orden?.completar(orden.reservar(), ["assistant", resumenDeAdjuntos(adjuntos), adjuntos]);
    },

    // La foto que Jarvis le pidio a los lentes (o al telefono), para ver que vio.
    onFoto: (url, delTelefono) => {
      const nodo = burbuja("usuario imagen");
      const miniatura = document.createElement("img");
      miniatura.src = url;
      miniatura.alt = delTelefono ? "Foto del teléfono" : "Foto de los lentes";
      miniatura.onload = aLoUltimo;
      nodo.appendChild(miniatura);
    },

    // Una herramienta de la mesa termino: la tabla se abre (o se repinta) y
    // al modelo se le dice que ya esta a la vista.
    onMesa: (nombre) => {
      if (nombre === "emitir_cotizacion") {
        refrescarMesa();
        return "";
      }
      refrescarMesa({ abrir: true });
      return NOTA_MESA_EN_PANTALLA;
    },

    onError: (mensaje) => burbuja("error", mensaje),

    onCierre: () => cerrarVozEnVivo(),
  }, { consulta: () => ({ visor: 1 }) });   // esta pantalla tiene el visor de fotos

  try {
    pintarBarra();
    const datos = await sesionViva.conectar();
    burbuja("jarvis", "").remove();
    estadoVisual("escuchando", "En vivo. Habla cuando quieras.");
    $("meta").textContent = porLentes ? "por los lentes · en vivo" : `${datos.modelo} · en vivo`;
  } catch (error) {
    // Abierta sola (al tocar un aviso), sin un toque aquí el navegador puede negar el micrófono.
    if (sola) burbuja("jarvis", "Toca el teléfono para hablar conmigo, o escríbeme qué hago con el aviso.");
    else burbuja("error", `No pude abrir la voz en vivo: ${motivoDeVoz(error)}`);
    cerrarVozEnVivo();
  }
}

// El porque del fallo del microfono, en una frase util. getUserMedia tira
// errores con nombre en ingles; aqui se traducen a algo accionable.
function motivoDeVoz(error) {
  const nombre = error && error.name;
  if (nombre === "NotAllowedError" || nombre === "SecurityError") {
    return "el navegador bloqueo el microfono. En Mac: Ajustes del Sistema > " +
      "Privacidad y seguridad > Microfono, activa tu navegador; y en el candado " +
      "de la barra de direcciones permite el microfono para este sitio. En iPhone: Ajustes > " +
      "Safari > Micrófono (o Ajustes > Jarvis si la abriste desde el inicio). Despues reintenta.";
  }
  if (nombre === "NotFoundError" || nombre === "DevicesNotFoundError") {
    return "no encontre ningun microfono conectado.";
  }
  if (nombre === "NotReadableError" || nombre === "TrackStartError") {
    return "el microfono lo esta usando otra app; cierrala y reintenta.";
  }
  return error && error.message ? error.message : "error desconocido";
}

/* «Sobre: chat con Ana»: la voz en vivo tambien sabe de que se habla (el chat escrito lo manda en
   cada mensaje). Con clave: si cambia, reemplaza al anterior. */
function contarleElContexto() {
  if (contextoApps.texto) sesionViva?.contexto?.(contextoApps.texto, "aviso");
}

/* La respuesta en vivo termino: su turno se guarda en su lugar (si hay texto). */
function cerrarRespuestaViva(texto) {
  const limpio = (texto || "").trim();
  if (turnoVivo) orden?.completar(turnoVivo, limpio ? ["assistant", limpio] : null);
  else if (limpio && orden) orden.completar(orden.reservar(), ["assistant", limpio]);
  burbujaViva?.classList.remove("viva");
  if (burbujaViva && !burbujaViva.textContent.trim()) burbujaViva.remove();
  burbujaViva = null;
  turnoVivo = null;
}

function cerrarVozEnVivo() {
  const sesion = sesionViva;
  sesionViva = null;
  sesion?.cerrar();

  // Lo que estaba a medias: la respuesta queda con lo que se vio, las frases sin texto se quitan.
  if (burbujaViva) cerrarRespuestaViva(burbujaViva.textContent);
  orden?.cerrar();
  orden = null;
  document.body.classList.remove("en-vivo");
  medidor.hidden = true;
  btnImagen.hidden = false;
  cajaArchivo.hidden = !archivoListo;
  pintarBarra();
  barraMedidor.style.width = "0%";
  btnVivo.classList.remove("activo");
  btnVivo.textContent = btnVivo.title = "Voz en vivo";
  btnVivo.setAttribute("aria-label", "Voz en vivo");
  btnMicrofono.disabled = !Reconocimiento;
  casillaManosLibres.disabled = !Reconocimiento;
  campo.placeholder = "Escribe algo...";
  orbe.classList.remove("hablando");
  enReposo();
  cargarEstado();
}

btnVivo.addEventListener("click", () => {
  if (sesionViva) cerrarVozEnVivo();
  else abrirVozEnVivo();
});

// --------------------------------------------------------------------------
// El clip: en el chat escrito, una foto, PDF, Excel o Word; en la voz en vivo, solo fotos
// --------------------------------------------------------------------------

btnImagen.addEventListener("click", () => {
  archivoImagen.accept = sesionViva ? "image/*" : ACEPTA;
  archivoImagen.click();
});

archivoImagen.addEventListener("change", async () => {
  const archivo = archivoImagen.files?.[0];
  // Vaciarlo permite elegir la misma foto dos veces seguidas.
  archivoImagen.value = "";
  // La sesion puede cerrarse mientras se reduce la foto; se usa la de ahora.
  const sesion = sesionViva;
  if (!archivo) return;
  if (!sesion) {
    preparando = true;
    cajaArchivo.textContent = "Preparando el archivo...";
    cajaArchivo.hidden = false;
    pintarBarra();
    try {
      const listo = await prepararArchivo(archivo);
      preparando = false;
      ponerArchivo(listo);
      if (sesionViva) cajaArchivo.hidden = true;
      if (!enTelefono.matches) campo.focus();   // en el telefono abriria el teclado sin pedirlo
    } catch (error) {
      preparando = false;
      ponerArchivo(archivoListo);   // el que ya estaba, si habia
      burbuja("error", error.message);
    }
    return;
  }
  if (!archivo.type.startsWith("image/")) {
    burbuja("error", "En la voz en vivo solo puedo ver fotos. Para un PDF, Excel o Word, termina la voz y mándalo por el chat.");
    return;
  }

  try {
    const { url } = await prepararImagen(archivo, sesion.espacioParaImagen());
    sesion.adjuntarImagen(url);

    const nodo = burbuja("usuario imagen");
    const miniatura = document.createElement("img");
    miniatura.src = url;
    miniatura.alt = "Imagen adjunta";
    nodo.appendChild(miniatura);
    miniatura.onload = aLoUltimo;

    // El historial es texto: queda constancia, no la foto.
    if (orden) orden.completar(orden.reservar(), ["user", "[Imagen adjunta]"]);
    else guardarTurno("user", "[Imagen adjunta]");
    estadoVisual("escuchando", "Imagen adjunta. Preguntame sobre ella.");
  } catch (error) {
    burbuja("error", `No pude adjuntar la imagen: ${error.message}`);
  }
});

// --------------------------------------------------------------------------
// Panel de memoria
// --------------------------------------------------------------------------

const panel = $("panel-memoria");

$("btn-memoria").addEventListener("click", async () => {
  panel.hidden = false;
  const { hechos } = await (await fetch("/api/memoria")).json();
  const lista = $("lista-memoria");

  if (!hechos.length) {
    lista.innerHTML = '<p class="vacio">Todavia no recuerdo nada. Cuentame algo.</p>';
    return;
  }

  lista.innerHTML = "";
  for (const hecho of hechos.slice().reverse()) {
    const nodo = document.createElement("div");
    nodo.className = "hecho";

    const cabecera = document.createElement("div");
    cabecera.className = "hecho-cabecera";

    const etiqueta = document.createElement("span");
    etiqueta.className = "etiqueta";
    etiqueta.textContent = hecho.categoria;

    const borrar = document.createElement("button");
    borrar.textContent = "×";
    borrar.title = "Olvidar";
    borrar.addEventListener("click", async () => {
      await fetch(`/api/memoria/${hecho.id}`, { method: "DELETE" });
      nodo.remove();
      cargarEstado();
    });

    cabecera.append(etiqueta, borrar);

    const contenido = document.createElement("div");
    contenido.textContent = hecho.contenido;

    nodo.append(cabecera, contenido);
    lista.appendChild(nodo);
  }
});

$("btn-cerrar-panel").addEventListener("click", () => {
  panel.hidden = true;
});

$("btn-fuentes").addEventListener("click", abrirPanelFuentes);
$("btn-consumo").addEventListener("click", abrirPanelConsumo);
// El reloj y los lentes se vinculan desde Integraciones (un solo lugar).
$("btn-dispositivos").addEventListener("click", abrirPanelIntegraciones);
$("btn-integraciones").addEventListener("click", abrirPanelIntegraciones);
$("btn-cerrar-integraciones").addEventListener("click", () => { $("panel-integraciones").hidden = true; });
$("btn-cerrar-avisos").addEventListener("click", () => { $("panel-avisos").hidden = true; });
$("btn-organizacion").addEventListener("click", abrirPanelOrganizacion);
$("btn-cuentas").addEventListener("click", abrirPanelCuentas);
$("btn-asistente").addEventListener("click", abrirPanelAsistente);
// Celular: los accesos de la barra se pliegan en un menu "⋯".
$("btn-menu").addEventListener("click", (e) => {
  const abierto = document.querySelector(".acciones").classList.toggle("abierto");
  e.currentTarget.setAttribute("aria-expanded", String(abierto));
});
document.querySelector(".acciones").addEventListener("click", (e) => {
  if (e.target.closest(".boton-texto:not(#btn-menu)")) document.querySelector(".acciones").classList.remove("abierto");
});

// --------------------------------------------------------------------------
// Volver al panel
// --------------------------------------------------------------------------

// La marca la pone /entrar al llegar desde un panel. Vive en sessionStorage:
// es de esta pestana, y abrir Jarvis por su cuenta en otra no la hereda.
function leerMarca(clave) {
  try {
    return sessionStorage.getItem(clave);
  } catch {
    return null;
  }
}

function vieneDeUnPanel() {
  return leerMarca("jarvis_desde_panel") === "1";
}

/** Un panel lo muestra en un marco con su propia barra (portaljh /jarvis/): «Volver al panel»
    sobra y abriria el panel dentro del marco. Al de arriba, de otro sitio, no se le puede leer. */
function dentroDelMarcoDeUnPanel() {
  try { return window.top.location.origin !== location.origin; } catch (_) { return true; }
}

$("btn-salir").addEventListener("click", async () => {
  if (!(await confirmar("¿Cerrar sesión en Jarvis?", { si: "Cerrar sesión" }))) return;
  try { await fetch("/salir", { method: "POST", credentials: "same-origin" }); } catch (_) { /* igual se va */ }
  // Toda la ventana, no solo este marco: si no, el login (y despues la estructura
  // entera) quedaba dentro de la vista de Jarvis, con dos barras de apps.
  let ventana = window;
  try { if (window.top.location.origin === location.origin) ventana = window.top; } catch (_) { /* otro sitio arriba */ }
  ventana.location.replace("/");
});

$("btn-volver").addEventListener("click", () => {
  // Los tres paneles abren Jarvis en otra pestana: cerrarla deja a la persona
  // en el panel exactamente donde estaba, en la conversacion o la cotizacion
  // que tenia abierta.
  window.close();

  // Si el navegador no dejo cerrarla -Jarvis no se abrio desde el boton del
  // panel-, se va al panel. Si se cerro, esto ya no corre.
  setTimeout(() => {
    const origen = leerMarca("jarvis_panel_origen");
    if (origen) location.href = origen;
  }, 200);
});

// --------------------------------------------------------------------------
// Mesa de cotizaciones en pantalla (mesa.js)
// --------------------------------------------------------------------------

// Va pegado al resultado de la herramienta, solo en la voz en vivo: con la
// tabla delante, leerla en voz alta sobra.
const NOTA_MESA_EN_PANTALLA =
  "\n\n[PANTALLA: esta cotizacion ya se ve en una tabla al lado del chat, con " +
  "precios, costos y margenes. Por voz di solo lo importante, en una o dos frases: " +
  "el margen general (y el de cuando se cotizo, si cambio), lo que rompe el piso o " +
  "queda a perdida, y lo que cambio. No leas la tabla ni la lista de productos " +
  "salvo que te la pidan.]";

configurarMesa({
  // Lo que se cambia a mano en la tabla se le cuenta a Jarvis: en vivo, sin
  // que hable; y en el historial, para el chat escrito.
  alCambiarAMano: (nota, corto) => {
    sesionViva?.contexto?.(nota);
    guardarTurno("user", `[Desde la tabla] ${corto}`);
  },
  alEmitir: (nombre, resultado, adjuntos) => {
    if (adjuntos.length) {
      burbujaDeAdjuntos(adjuntos);
      guardarTurno("assistant", resumenDeAdjuntos(adjuntos), adjuntos);
    } else {
      burbuja("error", resultado);
    }
    sesionViva?.contexto?.(
      `Se emitio «${nombre}» con el boton de la tabla de la pantalla, no por voz. ` +
      `Resultado: ${resultado}`,
    );
  },
  alError: (mensaje) => burbuja("error", mensaje),
});

// --------------------------------------------------------------------------
// Cerrar paneles: Escape y clic en el fondo
// --------------------------------------------------------------------------

function capasAbiertas() {
  // En orden del documento, asi que la ultima es la que esta mas encima.
  return [...document.querySelectorAll(".modal:not([hidden]), .panel:not([hidden])")];
}

/** El boton atras del telefono (estructura.js): el visor, un dialogo o el panel de encima. */
window.jarvisAtras = () => {
  if (visorDelChat.cerrar() || cerrarDialogo()) return true;
  const encima = capasAbiertas().at(-1);
  if (encima) encima.hidden = true;
  return Boolean(encima);
};

document.addEventListener("keydown", (evento) => {
  if (evento.key !== "Escape" || evento.defaultPrevented) return;
  // Con un dialogo abierto (dialogo.js), Escape es suyo: no cierra el panel de abajo.
  if (document.querySelector("dialog[open]")) return;
  const encima = capasAbiertas().at(-1);
  if (encima) {
    encima.hidden = true;
    evento.preventDefault();
  }
});

// Clic en el fondo oscuro del modal, no en su contenido.
for (const modal of document.querySelectorAll(".modal")) {
  modal.addEventListener("click", (evento) => {
    if (evento.target === modal) modal.hidden = true;
  });
}

// Los paneles se portan todos igual, sin tocar cada uno: un panel a la vez (abrir
// Integraciones cierra Memoria), el foco entra al panel al abrirlo y vuelve al boton
// que lo abrio al cerrarlo, y un clic fuera (en la conversacion) lo cierra. La mesa
// de cotizaciones queda fuera de todo esto: la abre la voz y puede tener una
// cotizacion a medias, asi que ni se cierra sola ni roba el foco.
const ABRIO_EL_PANEL = new WeakMap();
const esPanelComun = (capa) => capa.classList.contains("panel") && capa.id !== "panel-mesa";

new MutationObserver((cambios) => {
  for (const { target: capa } of cambios) {
    if (!esPanelComun(capa) && !capa.classList.contains("modal")) continue;
    if (capa.hidden) {
      const antes = ABRIO_EL_PANEL.get(capa);
      ABRIO_EL_PANEL.delete(capa);
      const focoPerdido = document.activeElement === document.body || capa.contains(document.activeElement);
      if (antes?.isConnected && focoPerdido) antes.focus({ preventScroll: true });
      continue;
    }
    if (esPanelComun(capa)) {
      for (const otra of capasAbiertas()) if (otra !== capa && esPanelComun(otra)) otra.hidden = true;
    }
    if (!ABRIO_EL_PANEL.has(capa)) ABRIO_EL_PANEL.set(capa, document.activeElement);
    if (!capa.hasAttribute("tabindex")) capa.tabIndex = -1;
    if (!capa.contains(document.activeElement)) capa.focus({ preventScroll: true });
  }
}).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["hidden"] });

document.addEventListener("pointerdown", (evento) => {
  // Dentro de un panel, de un modal, de un dialogo o de la barra de arriba (sus botones
  // abren paneles), nada: cada uno se encarga.
  if (evento.target.closest?.(".panel, .modal, dialog, .barra")) return;
  const abiertos = capasAbiertas().filter(esPanelComun);
  if (abiertos.length && !capasAbiertas().some((c) => c.classList.contains("modal"))) {
    for (const capa of abiertos) capa.hidden = true;
  }
});

$("btn-reiniciar").addEventListener("click", async () => {
  await fetch("/api/conversacion/reiniciar", { method: "POST" });
  conversacion.innerHTML = "";
  callar();
  enReposo();
});

// --------------------------------------------------------------------------
// Arranque
// --------------------------------------------------------------------------

// --------------------------------------------------------------------------
// Bombillo de version
// --------------------------------------------------------------------------

/* Azul encendido: esta pagina es la ultima version publicada.
   Ambar parpadeando: el servidor ya desplego otra y tu navegador tiene la
   vieja en cache. Pulsando recarga saltandose la cache. */

const bombillo = $("bombillo");
const bombilloTexto = $("bombillo-texto");
const ledVersion = $("led-version");
const ledDatos = $("led-datos");

let versionCargada = null;
let avisoVersion = "";
let avisoDatos = "";

function actualizarTitulo() {
  bombillo.title = [avisoVersion, avisoDatos].filter(Boolean).join("\n");
}

async function vigilarVersion() {
  let datos;
  try {
    datos = await (await fetch("/api/version", { cache: "no-store" })).json();
  } catch {
    return;   // sin conexion no se puede saber; se deja como esta
  }

  if (versionCargada === null) {
    versionCargada = datos.completa;
    bombilloTexto.textContent = datos.version;
  }

  const alDia = datos.completa === versionCargada;
  ledVersion.classList.toggle("on", alDia);
  ledVersion.classList.toggle("desfasado", !alDia);
  bombillo.classList.toggle("recargable", !alDia);

  avisoVersion = alDia
    ? `Version ${datos.version} — la ultima publicada`
    : `Hay una version nueva (${datos.version}). Pulsa para recargar.`;
  actualizarTitulo();
}

async function vigilarDatos() {
  let salud;
  try {
    salud = await (await fetch("/api/fuentes/salud")).json();
  } catch {
    return;
  }

  const todasOk = salud.todas_ok;
  ledDatos.classList.toggle("on", todasOk);
  ledDatos.classList.toggle("fallo", salud.total > 0 && !todasOk);

  if (!salud.total) {
    avisoDatos = "Sin bases de datos configuradas";
  } else if (todasOk) {
    const detalle = salud.fuentes
      .map((f) => `${f.nombre}: ${f.latencia_ms} ms`)
      .join("\n");
    avisoDatos = `${salud.conectadas} de ${salud.total} bases conectadas\n${detalle}`;
  } else {
    const caidas = salud.fuentes.filter((f) => !f.ok)
      .map((f) => `${f.nombre}: ${f.mensaje}`)
      .join("\n");
    avisoDatos = `Bases con problema:\n${caidas}`;
  }
  actualizarTitulo();
}

bombillo.addEventListener("click", () => {
  if (bombillo.classList.contains("recargable")) location.reload();
});

// Cada minuto basta: es para enterarse de un despliegue, no para vigilar.
setInterval(() => { vigilarVersion(); vigilarDatos(); }, 60000);

let avisosIniciados = false;
let agendaRevisada = false;

async function cargarEstado() {
  try {
    const estado = await (await fetch("/api/estado")).json();

    $("titulo").textContent = estado.nombre;
    $("nombre-vivo").textContent = estado.nombre;
    document.title = estado.nombre;
    configurarAvatar(estado.asistente);

    // Las funciones de arriba son solo del super admin (rol "admin"). Esto es
    // comodidad, no seguridad: lo que importa -consumo, fuentes,
    // organizaciones- el servidor ya lo niega con un 403.
    const esSuperAdmin = estado.rol === "admin";
    for (const nodo of document.querySelectorAll("[data-super-admin]")) {
      nodo.hidden = !esSuperAdmin;
    }
    // Integraciones y avisos son de cada persona, no solo del super admin.
    $("btn-integraciones").hidden = false;
    $("btn-app-whatsapp").hidden = false;
    $("btn-app-correo").hidden = false;
    $("btn-app-calendario").hidden = false;
    if (!avisosIniciados) { avisosIniciados = true; iniciarAvisos((texto) => enviar(texto)); }
    // En la app de Android: los nombres de la agenda del teléfono para WhatsApp (una vez al día).
    if (!agendaRevisada) { agendaRevisada = true; sincronizarAgenda().catch(() => {}); }
    // Vuelta de Google: abrir el panel para que se vea la cuenta conectada.
    if (new URLSearchParams(location.search).get("integraciones")) {
      history.replaceState(null, "", location.pathname);
      abrirPanelIntegraciones();
    }
    $("btn-organizacion").hidden = !(esSuperAdmin && estado.es_admin_org);
    $("btn-salir").hidden = !estado.puede_salir;

    if (vieneDeUnPanel()) {
      $("nombre-usuario").textContent = estado.usuario;
      $("nombre-usuario").hidden = false;
      $("btn-volver").hidden = dentroDelMarcoDeUnPanel();
    }
    if (!sesionViva) {
      $("meta").textContent =
        `${estado.modelo} · ${estado.hechos_recordados} recuerdos`;
    }

    puntoEstado.className = `punto ${estado.clave_configurada ? "ok" : "problema"}`;

    const insignia = $("insignia-supabase");
    insignia.hidden = !(esSuperAdmin && estado.conectores?.supabase);
    if (estado.conectores?.supabase) {
      const lectura = estado.conectores.supabase_solo_lectura;
      insignia.textContent = lectura ? "Supabase · lectura" : "Supabase · escritura";
      insignia.classList.toggle("insignia-alerta", !lectura);
      insignia.title = estado.conectores.supabase_proyecto
        ? `Proyecto ${estado.conectores.supabase_proyecto}`
        : "Todos tus proyectos";
    }

    return estado;
  } catch {
    puntoEstado.className = "punto problema";
    return null;
  }
}

/* Los avisos importantes quedan en la conversación (memoria.agregar_aviso). Uno que llegó con el chat ya
   abierto se pone al tocarlo, cuando estructura.js ve que hay uno nuevo y al volver a la app. */
const avisosPuestos = new Set();
function ponerAviso(aviso) {
  if (!aviso?.id || !aviso.texto || avisosPuestos.has(aviso.id)) return;
  avisosPuestos.add(aviso.id);
  burbuja("jarvis aviso", aviso.texto);
}
let avisosPorTraer = false;
async function traerAvisos() {
  await conversacionPuesta;
  avisosPorTraer = ocupado;   // con una respuesta a medias, al terminarla
  if (ocupado) return;
  try {
    const { historial } = await (await fetch("/api/estado")).json();
    avisosPorTraer = ocupado;
    if (ocupado) return;
    for (const m of historial || []) if (m.aviso) ponerAviso({ id: m.aviso.id, texto: m.content });
    aLoUltimo();
  } catch { /* sin red: la próxima vez */ }
}
/** El aviso que se acaba de tocar, a la vista. Espera a la conversación: antes quedaría encima de todo. */
async function mostrarAvisoTocado(aviso) {
  await conversacionPuesta;
  ponerAviso(aviso);
  aLoUltimo(true);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) traerAvisos(); });

const conversacionPuesta = (async function iniciar() {
  vigilarVersion();
  vigilarDatos();
  const estado = await cargarEstado();

  if (estado && !estado.clave_configurada) {
    burbuja(
      "error",
      "Falta tu clave de OpenAI. Abre el archivo .env en la carpeta jarvis, " +
      "pon tu clave en OPENAI_API_KEY y reinicia el servidor."
    );
  }

  for (const mensaje of estado?.historial || []) {
    if (mensaje.adjuntos?.length) {
      // En voz el mensaje es solo el resumen; en texto trae la respuesta.
      if (!mensaje.content.startsWith("[Enviado al chat")) {
        burbuja("jarvis", mensaje.content);
      }
      burbujaDeAdjuntos(mensaje.adjuntos);
      continue;
    }
    if (mensaje.archivo) {
      burbujaDeArchivo(burbuja, mensaje.archivo, mensaje.mensaje || "");
      continue;
    }
    if (mensaje.aviso) { ponerAviso({ id: mensaje.aviso.id, texto: mensaje.content }); continue; }
    burbuja(mensaje.role === "user" ? "usuario" : "jarvis", mensaje.content || "");
  }
  aLoUltimo(true);
  requestAnimationFrame(() => aLoUltimo());   // despues de que cargue la letra, que cambia los altos

  enReposo();
})().catch((error) => console.error(error));

// La barra superior es sticky y su alto cambia con el ancho (los botones bajan
// de linea en pantallas angostas). Publicamos ese alto en --alto-barra para que
// la barra de entrada y los paneles arranquen justo debajo, sin taparse.
(function medirAltoBarra() {
  const barra = document.querySelector(".barra");
  if (!barra) return;
  const aplicar = () =>
    document.documentElement.style.setProperty("--alto-barra", barra.offsetHeight + "px");
  aplicar();
  window.addEventListener("resize", aplicar);
  if (window.ResizeObserver) new ResizeObserver(aplicar).observe(barra);
})();


// --------------------------------------------------------------------------
// Dentro de la estructura comun (/): el menu de arriba lo pone la estructura, que
// pide abrir los paneles y cuenta que tiene abierto la persona en las apps.
// --------------------------------------------------------------------------

const EMBEBIDO = window.self !== window.top;
const contextoApps = { texto: "", corto: "" };
const PANELES = {
  integraciones: "btn-integraciones", consumo: "btn-consumo", fuentes: "btn-fuentes",
  organizacion: "btn-organizacion", cuentas: "btn-cuentas", asistente: "btn-asistente", dispositivos: "btn-dispositivos",
  memoria: "btn-memoria", reiniciar: "btn-reiniciar",
};

let chipApps = null;
function pintarChipApps() {
  let chip = chipApps;
  if (!chip) {
    chip = chipApps = document.createElement("div");
    chip.className = "chip-apps";
    chip.innerHTML = '<span></span><button type="button" aria-label="No usar esto">×</button>';
    chip.querySelector("button").addEventListener("click", () => {
      contextoApps.texto = contextoApps.corto = "";
      pintarChipApps();
    });
    document.querySelector(".entrada")?.prepend(chip);
  }
  chip.hidden = !contextoApps.texto;
  aLoUltimo();   // la etiqueta ocupa su linea: lo ultimo sigue a la vista
  chip.querySelector("span").textContent = contextoApps.corto ? `Sobre: ${contextoApps.corto}` : "";
}

if (EMBEBIDO) {
  document.body.classList.add("embebido");
  window.addEventListener("message", (e) => {
    if (e.origin !== location.origin || e.source !== parent || !e.data) return;
    if (e.data.tipo === "abrir-panel" && PANELES[e.data.panel]) {
      document.getElementById(PANELES[e.data.panel])?.click();
    } else if (e.data.tipo === "cerrar-paneles") {
      // La mesa de cotizaciones no: puede tener una cotizacion a medias.
      for (const capa of capasAbiertas()) if (capa.id !== "panel-mesa") capa.hidden = true;
    } else if (e.data.tipo === "contexto") {
      contextoApps.texto = String(e.data.texto || "");
      contextoApps.corto = String(e.data.corto || "");
      pintarChipApps();
    } else if (e.data.tipo === "hablar") {
      // Se toco una notificacion (estructura.js): escuchando, y sabiendo de cual se habla.
      contextoApps.texto = String(e.data.texto || "");
      contextoApps.corto = String(e.data.corto || "");
      pintarChipApps();
      mostrarAvisoTocado(e.data.aviso);
      if (sesionViva) contarleElContexto();
      else abrirVozEnVivo({ sola: true });
    } else if (e.data.tipo === "avisos-nuevos") {
      traerAvisos();
    } else if (e.data.tipo === "seguir-aviso") {
      // Un botón de un aviso: el chat con ese aviso a la vista y, si trae una orden, mandada; si no
      // («Responder»), la caja lista para escribirle a Jarvis.
      contextoApps.texto = String(e.data.texto || "");
      contextoApps.corto = String(e.data.corto || "");
      pintarChipApps();
      mostrarAvisoTocado(e.data.aviso).then(() => {
        if (e.data.orden && !ocupado) enviar(String(e.data.orden));
        else if (e.data.orden) campo.value = String(e.data.orden);   // está contestando otra cosa: queda escrita
        else campo.focus();
      });
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); parent.postMessage({ tipo: "atajo-jarvis" }, location.origin); }
  });
}
