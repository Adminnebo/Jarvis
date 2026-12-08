/* La agenda del teléfono para los chats de WhatsApp (solo dentro del APK de Android).

   WhatsApp vinculado solo trae el nombre que cada contacto se puso; el nombre con que la
   persona lo guardó está en su teléfono. Dentro de la app, al abrir Jarvis (como mucho
   una vez al día), se lee la agenda con el plugin nativo Agenda (movil/, AgendaPlugin) y
   se manda a /api/apps/whatsapp/agenda: solo nombre y número. La primera vez se pregunta;
   si dice que no, no se vuelve a preguntar (se puede hacer desde Integraciones). */

const PERMISO = "jarvis_agenda_permiso";     // "si" | "no"
const ULTIMA = "jarvis_agenda_ultima";       // ms de la última sincronización
const CADA_MS = 24 * 3600 * 1000;

export function agendaNativa() {
  const C = window.Capacitor;
  return C?.isNativePlatform?.() ? C.Plugins?.Agenda || null : null;
}

const PREGUNTA = "¿Usar los nombres de tu agenda en WhatsApp?\n\n" +
  "Jarvis guardará solo el nombre y el número de tus contactos, para mostrar y buscar a cada uno " +
  "como lo tienes guardado. Puedes borrarlos cuando quieras en Integraciones.";

async function tieneWhatsApp() {
  try {
    return (await (await fetch("/api/apps/whatsapp/estado")).json()).conectado === true;
  } catch (_) {
    return false;
  }
}

/** Sincroniza si toca. Con forzar (botón de Integraciones) no mira la fecha ni el "no". */
export async function sincronizarAgenda({ forzar = false } = {}) {
  const agenda = agendaNativa();
  if (!agenda) return null;
  if (!forzar) {
    if (localStorage.getItem(PERMISO) === "no") return null;
    if (Date.now() - Number(localStorage.getItem(ULTIMA) || 0) < CADA_MS) return null;
    if (!(await tieneWhatsApp())) return null;
    if (localStorage.getItem(PERMISO) !== "si") {
      const si = confirm(PREGUNTA);
      localStorage.setItem(PERMISO, si ? "si" : "no");
      if (!si) return null;
    }
  }
  const { contactos } = await agenda.leer();      // aquí Android pide el permiso de Contactos
  if (!contactos?.length) return null;
  const r = await fetch("/api/apps/whatsapp/agenda", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ contactos }),
  });
  if (!r.ok) return null;
  localStorage.setItem(PERMISO, "si");
  localStorage.setItem(ULTIMA, String(Date.now()));
  return r.json();
}

export function olvidarAgenda() {
  localStorage.removeItem(ULTIMA);
  localStorage.setItem(PERMISO, "no");
}
