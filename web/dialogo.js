/* Los dialogos de Jarvis, en vez de confirm(), alert() y prompt() del navegador:
   se ven igual en todas las pantallas (tambien dentro de la app del telefono, donde
   el del navegador sale con la direccion del sitio de titulo), cierran con Escape o
   tocando fuera, ponen el foco en el boton y lo devuelven al cerrar (<dialog>).
   Trae su propio estilo: lo usan index.html y las apps, cada una con su hoja.

     if (!(await confirmar("¿Borrar la fuente?", { si: "Borrar", peligro: true }))) return;
     await avisar("No se pudo leer la agenda.");
     const nombre = await pedir("¿Cómo se llama la reunión?", { valor: "" });   // null = cancelo
*/

const ESTILO = `
.jd { padding: 0; border: 1px solid var(--borde, #2a2a30); border-radius: 14px; width: min(400px, calc(100vw - 32px));
  background: var(--superficie, #141417); color: var(--texto, #ececf0); box-shadow: 0 24px 60px rgba(0,0,0,.55);
  font: 14px/1.5 Inter, system-ui, -apple-system, "Segoe UI", sans-serif; }
.jd::backdrop { background: rgba(0,0,0,.55); }
.jd[open] { animation: jd-entra .16s cubic-bezier(.2,.8,.2,1); }
.jd[open]::backdrop { animation: jd-velo .16s ease-out; }
@keyframes jd-entra { from { opacity: 0; transform: translateY(6px) scale(.98); } }
@keyframes jd-velo { from { opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .jd[open], .jd[open]::backdrop { animation: none; } }
.jd form { margin: 0; padding: 20px 20px 16px; display: grid; gap: 16px; }
.jd p { margin: 0; white-space: pre-line; overflow-wrap: anywhere; }
.jd input { width: 100%; box-sizing: border-box; height: 38px; padding: 0 12px; border-radius: 8px; font: inherit;
  border: 1px solid var(--borde-fuerte, #34343b); background: var(--fondo, #0a0a0b); color: inherit; }
.jd input:focus { outline: none; border-color: var(--acento, #4da3ff); box-shadow: 0 0 0 3px rgba(77,163,255,.18); }
.jd menu { margin: 0; padding: 0; display: flex; justify-content: flex-end; gap: 8px; }
.jd button { height: 36px; padding: 0 16px; border-radius: 8px; font: 500 13.5px/1 Inter, system-ui, sans-serif; cursor: pointer;
  border: 1px solid var(--borde-fuerte, #34343b); background: transparent; color: inherit; transition: background .15s, transform .1s; }
.jd button:hover { background: rgba(255,255,255,.06); }
.jd button:active { transform: scale(.97); }
.jd button:focus-visible { outline: 2px solid var(--acento, #4da3ff); outline-offset: 2px; }
.jd button.jd-si { background: #ededf0; border-color: #ededf0; color: #0a0a0b; }
.jd button.jd-si:hover { background: #fff; }
.jd button.jd-peligro { background: #e5484d; border-color: #e5484d; color: #fff; }
.jd button.jd-peligro:hover { background: #f05a5f; }
/* iOS agranda la pagina al escribir en un campo de menos de 16px */
@supports (-webkit-touch-callout: none) { .jd input { font-size: 16px; } }
/* Agregar a inicio (agregar-inicio.js) */
.ai { display: grid; gap: 10px; justify-items: start; }
.ai-logo { border-radius: 14px; }
.jd p.ai-titulo { font-size: 16px; font-weight: 600; }
.jd p.ai-sub { color: var(--texto-suave, #9a9aa3); font-size: 13px; }
.ai ol { margin: 4px 0; padding-left: 20px; display: grid; gap: 8px; }
.ai-icono { width: 18px; height: 18px; fill: var(--acento, #4da3ff); vertical-align: -3px; }
/* El dibujo de donde tocar: la barra del navegador con Compartir resaltado -> la hoja */
.ai-dibujo { display: flex; align-items: center; gap: 10px; justify-self: stretch; justify-content: center;
  padding: 10px; border-radius: 12px; background: var(--fondo, #0a0a0b); border: 1px solid var(--borde, #2a2a30); }
.ai-pantalla { width: 92px; height: 150px; border-radius: 16px; border: 2px solid var(--borde-fuerte, #34343b);
  display: flex; flex-direction: column; overflow: hidden; background: #1b1b20; }
.ai-pantalla.tablet { width: 150px; height: 110px; border-radius: 10px; }
.ai-hoja-fondo { flex: 1; background: repeating-linear-gradient(180deg, transparent 0 14px, rgba(255,255,255,.04) 14px 20px); }
.ai-barra { display: flex; align-items: center; justify-content: space-around; gap: 2px; height: 26px; padding: 0 4px;
  background: #26262c; font-size: 11px; color: var(--texto-suave, #9a9aa3); }
.ai-barra .ai-tecla { display: grid; place-items: center; min-width: 14px; }
.ai-barra .ai-icono { width: 14px; height: 14px; vertical-align: 0; }
.ai-direccion { flex: 1; height: 14px; border-radius: 5px; background: #33333a; font-size: 8px; line-height: 14px; padding: 0 4px; overflow: hidden; }
.ai-ojo { border-radius: 6px; outline: 2px solid var(--acento, #4da3ff); outline-offset: 1px; animation: ai-late 1.6s ease-in-out infinite; }
@keyframes ai-late { 50% { outline-color: transparent; } }
@media (prefers-reduced-motion: reduce) { .ai-ojo { animation: none; } }
.ai-flecha { color: var(--texto-suave, #9a9aa3); font-size: 18px; }
.ai-hoja { display: grid; gap: 4px; padding: 6px; border-radius: 10px; background: #1b1b20; font-size: 11px; min-width: 118px; }
.ai-hoja span { padding: 4px 6px; border-radius: 6px; background: #26262c; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.ai-hoja .ai-icono { width: 14px; height: 14px; vertical-align: 0; }
`;

function prepararEstilo() {
  if (document.querySelector("style[data-dialogo-jarvis]")) return;
  const estilo = document.createElement("style");
  estilo.dataset.dialogoJarvis = "";
  estilo.textContent = ESTILO;
  document.head.appendChild(estilo);
}

/** Abre el dialogo y resuelve con el boton tocado: "si", "no" (o Escape / tocar fuera). */
function abrir({ texto, si, no, peligro = false, campo = null, contenido = null }) {
  prepararEstilo();
  const dialogo = document.createElement("dialog");
  dialogo.className = "jd";
  dialogo.innerHTML = `<form method="dialog"><p></p>${campo ? "<input>" : ""}<menu></menu></form>`;
  if (contenido) dialogo.querySelector("p").replaceWith(contenido);
  else dialogo.querySelector("p").textContent = texto;
  const entrada = dialogo.querySelector("input");
  if (entrada) {
    entrada.value = campo.valor ?? "";
    if (campo.tipo) entrada.type = campo.tipo;
    entrada.setAttribute("aria-label", texto);
  }
  const botones = dialogo.querySelector("menu");
  if (no) {
    const b = document.createElement("button");
    b.value = "no";
    b.type = "submit";
    b.textContent = no;
    botones.appendChild(b);
  }
  const aceptar = document.createElement("button");
  aceptar.value = "si";
  aceptar.type = "submit";
  aceptar.className = peligro ? "jd-peligro" : "jd-si";
  aceptar.textContent = si;
  botones.appendChild(aceptar);
  // Tocar el fondo (fuera de la caja) es cancelar.
  dialogo.addEventListener("click", (e) => { if (e.target === dialogo) dialogo.close("no"); });
  document.body.appendChild(dialogo);
  return new Promise((resolver) => {
    dialogo.addEventListener("close", () => {
      const valor = entrada ? entrada.value : null;
      dialogo.remove();
      resolver({ boton: dialogo.returnValue || "no", valor });
    }, { once: true });
    dialogo.showModal();
    // Con campo, el foco va al campo; si no, a la accion (Enter la confirma). En las de
    // peligro, a Cancelar: un Enter distraido no borra nada.
    (entrada || (peligro && botones.firstElementChild) || aceptar).focus();
    if (entrada) entrada.select();
  });
}

export async function confirmar(texto, { si = "Aceptar", no = "Cancelar", peligro = false } = {}) {
  return (await abrir({ texto, si, no, peligro })).boton === "si";
}

export async function avisar(texto, { boton = "Entendido" } = {}) {
  await abrir({ texto, si: boton });
}

/** Un contenido armado (un nodo) con un solo boton para cerrar. */
export async function mostrar(nodo, { boton = "Entendido" } = {}) {
  await abrir({ contenido: nodo, si: boton });
}

/** Un contenido armado con dos botones (o uno, sin «no»). true si toco «si». */
export async function elegir(nodo, { si = "Aceptar", no = null } = {}) {
  return (await abrir({ contenido: nodo, si, no })).boton === "si";
}

/** El texto escrito, o null si cancelo. */
export async function pedir(texto, { valor = "", si = "Aceptar", no = "Cancelar", tipo = "" } = {}) {
  const r = await abrir({ texto, si, no, campo: { valor, tipo } });
  return r.boton === "si" ? r.valor : null;
}
