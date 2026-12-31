/* Notificaciones del teléfono para los avisos importantes de WhatsApp (solo en el APK v6+).

   El plugin nativo Avisos (movil/, AvisosPlugin + Avisos) pone en la barra los avisos sin
   ver; se quitan solos al leer el chat (en el WhatsApp del teléfono o en Jarvis). Desde la
   v15 sin notificación fija (y desde la v16 una señal de Firebase la despierta al momento): revisa cada 15 min, pone alarmas para lo que tiene hora y, con
   la app abierta, queda conectado a /api/avisos/telefono. Aquí: encenderlo y apagarlo desde
   Integraciones, y abrir lo tocado en una notificación (estructura.js). */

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
  if (a.alarmas_exactas === false) partes.push("alarmas a la hora ⚠️");
  partes.push(`micrófono ${si(a.microfono)}`);
  return partes.join(" · ");
}

// ---------------------------------------------------------------- medidor de reloj y lentes

/** «17 dic 9:05» en la hora de quien mira. */
export function fechaCorta(iso) {
  const d = new Date(iso || "");
  if (Number.isNaN(d.getTime())) return iso || "";
  return d.toLocaleString("es", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

const DESDE = { aparato: "desde el propio aparato", app: "desde Integraciones", cuentas: "desde Cuentas (superadmin)" };

/** «Reloj desvinculado desde el reloj · 17 dic 9:05» (dispositivos_historial). */
export function textoDelHistorial(e) {
  const tipo = e.tipo === "lentes" ? "Lentes" : "Reloj";
  const desde = e.origen === "aparato" ? `desde ${e.tipo === "lentes" ? "los lentes" : "el reloj"}` : DESDE[e.origen] || "";
  return `${tipo} «${e.nombre}» ${e.accion}${e.accion === "desvinculado" ? ` ${desde}` : ""} · ${fechaCorta(e.cuando)}`;
}

/** 🟢 conectado (contacto hace menos de 10 min) · 🟡 sin contacto hace X. El reloj solo habla
    con Jarvis cuando se usa: 🟡 no siempre es un problema, 🔴 (desvinculado) sí. */
export function medidorDelAparato(d) {
  const tipo = d.tipo === "lentes" ? "Lentes" : "Reloj";
  const version = d.version_nombre ? ` · Jarvis ${d.version_nombre}` : "";
  const contacto = d.conectado ? "🟢 conectado" : d.minutos == null ? "🟡 todavía sin contacto" : `🟡 sin contacto ${haceCuanto(d.minutos)}`;
  return `${tipo} «${d.nombre}» · vinculado ✅ · ${contacto}${version}`;
}

/** 🔴 para los que ya no están: el último desvinculo de cada aparato que no sigue en la lista. */
export function desvinculados(historial, vinculados) {
  const siguen = new Set((vinculados || []).map((d) => d.id));
  const vistos = new Set();
  const salida = [];
  for (const e of historial || []) {
    if (vistos.has(e.dispositivo_id)) continue;
    vistos.add(e.dispositivo_id);
    if (e.accion === "desvinculado" && !siguen.has(e.dispositivo_id)) salida.push(`🔴 ${textoDelHistorial(e)}`);
  }
  return salida;
}

/** Los lentes vistos desde el teléfono (reporte de la app v15). "" si ese teléfono no dijo nada. */
export function medidorDeLentes(a) {
  if (!a || !("lentes_registro" in a || "lentes_cerca" in a)) return "";
  if (a.lentes_registro !== "registrado") {
    return a.lentes_registro ? "Lentes: 🔴 sin conectar a Jarvis (Integraciones › Lentes › Conectar)" : "";
  }
  if (a.lentes_voz) return "Lentes: vinculados ✅ · 🟢 hablando con Jarvis ahora";
  if (a.lentes_cerca) return `Lentes: vinculados ✅ · 🟢 conectados al teléfono (${haceCuanto(a.minutos)})`;
  const visto = a.lentes_minutos != null ? `vistos por última vez ${haceCuanto(a.lentes_minutos)}` : "no conectados al teléfono";
  return `Lentes: vinculados ✅ · 🟡 ${visto}`;
}

/** Al tocar una notificación: el aviso queda visto y se abre lo suyo. Solo en el marco de arriba.
    tipo (v15): lo que salió por una alarma del teléfono (recordatorio, reunion, al_dia) llega sin id.
    accion (v17): el botón tocado en un aviso contado por Jarvis (avisos_texto.ACCIONES) o "responder". */
export function alTocarUnAviso(abrirChat) {
  const avisos = avisosNativos();
  if (!avisos || window.top !== window) return;
  avisos.addListener("abrir", ({ aviso, jid, tipo, accion }) => {
    if (aviso) fetch(`/api/avisos/${encodeURIComponent(aviso)}/visto`, { method: "POST" }).catch(() => {});
    abrirChat(jid || null, aviso || null, tipo || null, accion || null);   // aviso «jv…»: lo de Jarvis (entrega.py), no un chat
  });
}
