/* Botones de una barra de escribir, en el telefono. Lo usan el chat de Jarvis (app.js) y
   WhatsApp (apps/whatsapp.js). */

/** Un boton de la barra de escribir que no le quita el foco a la caja: al tocarlo el teclado se
    queda abierto, como en WhatsApp. En el telefono actua al levantar el dedo y no espera el
    `click`: si la caja perdia el foco, el teclado se cerraba, volvia la barra de abajo, el boton
    cambiaba de sitio y el mensaje se quedaba sin enviar. */
export function tocarSinCerrarElTeclado(boton, alTocar) {
  boton.addEventListener("mousedown", (e) => e.preventDefault());
  boton.addEventListener("touchend", (e) => {
    const dedo = e.changedTouches[0];
    if (!e.cancelable || e.touches.length || !boton.contains(document.elementFromPoint(dedo.clientX, dedo.clientY))) return;
    e.preventDefault();   // sin el `click` de despues: no se envia dos veces
    alTocar(e);
  });
  boton.addEventListener("click", alTocar);   // raton, teclado fisico y lector de pantalla
}
