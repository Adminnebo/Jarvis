/* El orden de la conversacion en la voz en vivo.

   OpenAI avisa que empezaste a hablar enseguida, pero la transcripcion de lo que
   dijiste llega tarde: casi siempre cuando Jarvis ya empezo a contestar. Antes la
   burbuja se creaba al llegar el texto y tu frase quedaba DEBAJO de la respuesta.

   Ahora, al empezar a hablar, se pone una burbuja tuya con tres puntos (por el
   item_id de OpenAI) y la respuesta cae debajo; cuando llega el texto se llena esa
   misma burbuja. Si no se dijo nada (ruido) o la transcripcion falla, se quita.

   El historial va en el mismo orden que la pantalla: cada burbuja reserva su turno
   al aparecer y los turnos se guardan de a uno, en orden. Una frase que todavia no
   tiene texto detiene a las que vienen detras, con tope de tiempo para que nada se
   pierda. Por los lentes no hay item_id: ahi todo sigue como antes (la burbuja sale
   al llegar el texto). */

export function crearOrdenEnVivo({
  crearBurbuja,               // (clase, texto) -> nodo, ya en la conversacion
  guardar,                    // (role, content, adjuntos?) -> Promise
  alCambiar = () => {},       // la burbuja cambio de alto (para seguir abajo)
  esperaTrasCallar = 15000,   // cuanto se espera la transcripcion despues de que callas
  esperaMaxima = 90000,       // por si nunca llega el aviso de que callaste
} = {}) {
  const pendientes = new Map();   // item_id -> { nodo, turno, reloj }
  const cola = [];                // turnos en el orden de la pantalla
  let cadena = Promise.resolve();

  // ---- turnos del historial ----

  function reservar() {
    const turno = { listo: false, datos: null };
    cola.push(turno);
    return turno;
  }

  function completar(turno, datos) {
    if (!turno || turno.listo) return;
    turno.listo = true;
    turno.datos = datos;
    while (cola.length && cola[0].listo) {
      const { datos: listo } = cola.shift();
      if (listo) cadena = cadena.then(() => guardar(...listo)).catch(() => {});
    }
  }

  // ---- lo que dice la persona ----

  function empieza(itemId) {
    if (!itemId || pendientes.has(itemId)) return;
    const nodo = crearBurbuja("usuario pendiente", "");
    nodo.setAttribute("aria-label", "Te está escuchando");
    for (let i = 0; i < 3; i++) nodo.appendChild(document.createElement("span"));
    const entrada = { nodo, turno: reservar(), reloj: null };
    entrada.reloj = setTimeout(() => descartar(itemId), esperaMaxima);
    pendientes.set(itemId, entrada);
  }

  function calla(itemId) {
    const entrada = pendientes.get(itemId);
    if (!entrada) return;
    clearTimeout(entrada.reloj);
    entrada.reloj = setTimeout(() => descartar(itemId), esperaTrasCallar);
  }

  function usuario(texto, itemId) {
    const entrada = itemId ? pendientes.get(itemId) : null;
    if (!entrada) {
      // Sin lugar reservado (los lentes, o llego tarde): abajo, como siempre.
      crearBurbuja("usuario", texto);
      completar(reservar(), ["user", texto]);
      return;
    }
    clearTimeout(entrada.reloj);
    pendientes.delete(itemId);
    entrada.nodo.classList.remove("pendiente");
    entrada.nodo.removeAttribute("aria-label");
    entrada.nodo.textContent = texto;
    alCambiar();
    completar(entrada.turno, ["user", texto]);
  }

  function descartar(itemId) {
    const entrada = pendientes.get(itemId);
    if (!entrada) return;
    clearTimeout(entrada.reloj);
    pendientes.delete(itemId);
    entrada.nodo.remove();
    completar(entrada.turno, null);
  }

  /* Al cortar la voz: las frases sin texto se quitan y se guarda lo que quedo. */
  function cerrar() {
    for (const itemId of [...pendientes.keys()]) descartar(itemId);
    for (const turno of [...cola]) if (!turno.listo) completar(turno, null);
  }

  return { reservar, completar, empieza, calla, usuario, descartar, cerrar,
           get pendientes() { return pendientes.size; } };
}
