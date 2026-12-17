/* Notificaciones del teléfono para los avisos importantes de WhatsApp (solo en el APK v6+).

   El plugin nativo Avisos (movil/, AvisosPlugin + AvisosServicio) queda conectado a
   /api/avisos/telefono y pone en la barra los avisos de WhatsApp sin ver; se quitan solos
   al leer el chat (en el WhatsApp del teléfono o en Jarvis). Aquí: encenderlo y apagarlo
   desde Integraciones, y abrir el chat al tocar una notificación (estructura.js). */

// Como en agenda.js: Capacitor solo atiende los plugins que pide el marco principal.
function capacitor() {
  let C = window.Capacitor;
  try {
    if (window.top !== window && window.top.Capacitor) C = window.top.Capacitor;
  } catch { /* otro origen: el propio */ }
  return C;
}

export function avisosNativos() {
  const C = capacitor();
  return C?.isNativePlatform?.() ? C.Plugins?.Avisos || null : null;
}

export async function estado() {
  const avisos = avisosNativos();
  return avisos ? avisos.estado() : null;
}

export async function activar() {
  return avisosNativos().activar({ base: location.origin });
}

export async function desactivar() {
  return avisosNativos().desactivar();
}

export function pedirBateria() {
  return avisosNativos()?.bateria();
}

export function abrirAjustes() {
  return avisosNativos()?.ajustes();
}

/** v15+: la pantalla de la marca (Xiaomi: «autoinicio» | «bateria»; Samsung: «nunca»).
    {pantalla: "marca"} si abrió esa, {pantalla: "app"} si tuvo que abrir los ajustes de Jarvis. */
export async function abrirAjustesDeLaMarca(que) {
  const avisos = avisosNativos();
  if (!avisos) return null;
  try {
    return await avisos.ajustesDeLaMarca({ que });
  } catch {
    await avisos.ajustes();   // APK anterior a la v15: sin ese método
    return { pantalla: "app" };
  }
}

/** Cuándo se supo por última vez del teléfono de esta persona (y qué dijo de sus permisos). */
export async function contactoDelTelefono() {
  const r = await fetch("/api/avisos/telefono/contacto");
  if (!r.ok) throw new Error(`contacto ${r.status}`);
  return r.json();
}

/** «Probar aviso»: una notificación de prueba solo a mi teléfono. */
export async function probarAviso() {
  const r = await fetch("/api/avisos/telefono/probar", { method: "POST" });
  if (!r.ok) throw new Error(`probar ${r.status}`);
  return r.json();
}

/** «hace 3 min», «hace 2 h», «hace 3 días». */
export function haceCuanto(minutos) {
  if (minutos == null) return "nunca";
  if (minutos < 1) return "hace menos de un minuto";
  if (minutos < 60) return `hace ${minutos} min`;
  const horas = Math.floor(minutos / 60);
  if (horas < 48) return `hace ${horas} h`;
  return `hace ${Math.floor(horas / 24)} días`;
}

const MARCAS = { samsung: "Samsung", xiaomi: "Xiaomi", google: "Google", motorola: "Motorola", oneplus: "OnePlus", oppo: "OPPO", realme: "realme", vivo: "vivo", huawei: "Huawei", honor: "HONOR" };

/** «Samsung SM-S942B» con lo que dijo el aparato. */
export function nombreDelAparato(a) {
  const marca = MARCAS[String(a?.fabricante || "").toLowerCase()] || a?.fabricante || "";
  return [marca, a?.modelo].filter(Boolean).join(" ") || "Teléfono";
}

/** Lo que un aparato (APK v15+) dijo de sus permisos, en una línea:
    «Samsung SM-S942B · app 15 · notificaciones ✅ · batería ⚠️ · micrófono ✅». */
export function resumenDelAparato(a) {
  if (!a) return "";
  const si = (valor) => (valor === true ? "✅" : valor === false ? "⚠️" : "?");
  const partes = [nombreDelAparato(a)];
  if (a.version) partes.push(`app ${a.version}`);
  if (a.avisos === false) partes.push("avisos apagados ⚠️");
  let notificaciones = si(a.notificaciones);
  if (a.notificaciones && a.canal_jarvis === false) notificaciones = "⚠️ (Al día apagado)";
  partes.push(`notificaciones ${notificaciones}`);
  partes.push(`batería ${si(a.bateria)}`);
  partes.push(`micrófono ${si(a.microfono)}`);
  return partes.join(" · ");
}
