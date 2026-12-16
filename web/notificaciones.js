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

/** Al tocar una notificación: el aviso queda visto y se abre el chat. Solo en el marco de arriba. */
export function alTocarUnAviso(abrirChat) {
  const avisos = avisosNativos();
  if (!avisos || window.top !== window) return;
  avisos.addListener("abrir", ({ aviso, jid }) => {
    if (aviso) fetch(`/api/avisos/${encodeURIComponent(aviso)}/visto`, { method: "POST" }).catch(() => {});
    abrirChat(jid || null, aviso || null);   // aviso «jv…»: lo de Jarvis (entrega.py), no un chat
  });
}
