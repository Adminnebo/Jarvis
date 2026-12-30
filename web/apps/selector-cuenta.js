/* El selector de cuenta de arriba, igual en Correo y en Calendario: cambiar entre las cuentas
   de la persona sin abrir el menu lateral. Con una sola cuenta no sale. */

const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/** opciones: [{ id, nombre, titulo?, marca?, numero?, falla? }] (marca: la letra que llevan sus eventos). */
export function pintarSelector(caja, opciones, elegida, alElegir) {
  const tenia = caja.contains(document.activeElement) ? document.activeElement.dataset.cuenta : null;
  caja.hidden = opciones.length < 2;
  caja.innerHTML = "";
  if (caja.hidden) return;
  for (const o of opciones) {
    const boton = document.createElement("button");
    boton.type = "button";
    boton.dataset.cuenta = o.id;
    boton.setAttribute("aria-pressed", String(o.id === elegida));
    if (o.titulo) boton.title = o.titulo;
    const numero = o.numero ? (o.numero > 99 ? "99+" : o.numero) : "";
    boton.innerHTML = `${o.marca ? `<i class="marca-cuenta" aria-hidden="true">${esc(o.marca)}</i>` : ""}<span>${esc(o.nombre)}</span>${numero ? `<span class="n">${numero}</span>` : ""}${o.falla ? '<span class="falla" aria-hidden="true">!</span>' : ""}`;
    if (o.numero) boton.setAttribute("aria-label", `${o.nombre}, ${o.numero} sin leer`);
    else if (o.falla) boton.setAttribute("aria-label", `${o.nombre}, no se pudo leer`);
    boton.addEventListener("click", () => alElegir(o.id));
    caja.appendChild(boton);
    if (o.id === tenia) boton.focus();
  }
}
