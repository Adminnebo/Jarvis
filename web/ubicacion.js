/* La ubicación aproximada para los recordatorios con lugar (backend/recordatorios.py).

   Solo si la persona encendió «Compartir mi ubicación» en Recordatorios › Ajustes:
   - en el APK (plugin nativo Ubicacion, movil/): permiso de ubicación aproximada y un trabajo
     de Android que la manda cada 15 minutos, también con la app cerrada si dio «Permitir siempre»;
   - en el navegador (o un APK viejo sin el plugin): la del navegador, al abrir Jarvis y cada
     10 minutos mientras está a la vista.
   El servidor guarda solo la última, redondeada, y responde 409 si el interruptor está apagado. */

const RUTA = "/api/recordatorios-ubicacion";
const CADA_MS = 10 * 60 * 1000;
const CLAVE_ULTIMA = "jarvis-ubicacion-ultima";

// Como en agenda.js: Capacitor solo atiende los plugins que pide el marco principal.
function capacitor() {
  let C = window.Capacitor;
  try {
    if (window.top !== window && window.top.Capacitor) C = window.top.Capacitor;
  } catch { /* otro origen: el propio */ }
  return C;
}

export function nativa() {
  const C = capacitor();
  return C?.isNativePlatform?.() ? C.Plugins?.Ubicacion || null : null;
}

function geoDelNavegador() {
  try { return window.top.navigator.geolocation || navigator.geolocation; } catch { return navigator.geolocation; }
}

/** {lat, lon, precision} o error con un mensaje para la persona. */
export async function posicion() {
  const plugin = nativa();
  if (plugin) {
    const p = await plugin.actual();
    return { lat: p.lat, lon: p.lon, precision: p.precision, fuente: "telefono" };
  }
  const geo = geoDelNavegador();
  if (!geo) throw new Error("Este navegador no da la ubicación.");
  return new Promise((resolver, fallar) => {
    geo.getCurrentPosition(
      (p) => resolver({ lat: p.coords.latitude, lon: p.coords.longitude, precision: p.coords.accuracy, fuente: "navegador" }),
      (e) => fallar(new Error(e.code === 1 ? "No diste permiso de ubicación." : "No se pudo saber dónde estás.")),
      { enableHighAccuracy: false, maximumAge: 5 * 60 * 1000, timeout: 20000 });
  });
}

/** Manda la ubicación de ahora. true si quedó guardada; false si el interruptor está apagado. */
export async function enviar() {
  const p = await posicion();
  const r = await fetch(RUTA, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(p) });
  if (r.status === 409) return false;
  if (!r.ok) throw new Error("No se pudo guardar la ubicación.");
  localStorage.setItem(CLAVE_ULTIMA, String(Date.now()));
  return true;
}

/** Enciende o apaga lo del teléfono para que coincida con el interruptor. Devuelve el estado nativo. */
export async function sincronizarNativa(compartir, { siempre = false } = {}) {
  const plugin = nativa();
  if (!plugin) return null;
  if (compartir) return plugin.encender({ base: location.origin, siempre });
  return plugin.apagar();
}

let reloj = null;

/** La llama la estructura (/) al abrir: si está encendido, manda y sigue mandando mientras se vea. */
export async function iniciar() {
  let compartir = false;
  try {
    const r = await fetch("/api/recordatorios-ajustes");
    if (!r.ok) return;
    compartir = !!(await r.json()).ajustes?.compartir_ubicacion;
  } catch { return; }
  if (!compartir) {
    // Apagado desde otro aparato: el trabajo del teléfono también se apaga.
    if (nativa()) sincronizarNativa(false).catch(() => {});
    return;
  }
  if (nativa()) {
    sincronizarNativa(true).catch(() => {});
  }
  const tocar = () => {
    if (document.visibilityState !== "visible") return;
    const ultima = Number(localStorage.getItem(CLAVE_ULTIMA) || 0);
    if (Date.now() - ultima < CADA_MS - 30000) return;
    enviar().catch(() => {});
  };
  tocar();
  clearInterval(reloj);
  reloj = setInterval(tocar, CADA_MS);
  document.addEventListener("visibilitychange", tocar);
}
