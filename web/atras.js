/* El boton atras del telefono, dentro de la app de Android. MainActivity le pregunta a la
   pagina antes de salir (window.jarvisAtras en estructura.js): se cierra lo que este encima,
   de lo mas chico a lo mas grande. Cada vista (marco) sabe cerrar lo suyo. */

/** Cierra el dialogo abierto que esta encima, como lo haria Escape. Devuelve si habia uno. */
export function cerrarDialogo(doc = document) {
  const dialogo = [...doc.querySelectorAll("dialog[open]")].at(-1);
  if (!dialogo) return false;
  if (dialogo.dispatchEvent(new Event("cancel", { cancelable: true }))) dialogo.close();
  return true;
}

/** La primera capa visible de la lista [id, comoCerrarla] se cierra. */
export function cerrarCapa(capas) {
  for (const [id, cerrar] of capas) {
    const capa = document.getElementById(id);
    if (!capa || capa.hidden) continue;
    if (cerrar) cerrar(); else capa.hidden = true;
    return true;
  }
  return false;
}

/** Lo que se cerro habia puesto una entrada en el historial del navegador: deja de contar. */
export function soltarHistorial() {
  try { history.replaceState(null, "", location.href); } catch { /* sin historial */ }
}
