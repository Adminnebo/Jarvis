/* Pestaña «Cuentas»: solo superadmins (JARVIS_SUPERADMINS). Lista quién tiene acceso a
   Jarvis y deja forzar el cambio de clave, quitar el acceso, cerrar sesiones y quitar
   aparatos. Nunca muestra ni pone claves: el servidor ni las tiene en claro.
   Lo controla el servidor (403 a cualquier otro); esconder el botón es comodidad. */

import { avisar, confirmar } from "./dialogo.js";
import {
  desvinculados, haceCuanto, medidorDeLentes, medidorDelAparato, resumenDelAparato, textoDelHistorial,
} from "./notificaciones.js";

const $$ = (id) => document.getElementById(id);
const panel = $$("panel-cuentas");
let datos = null;

const ACCIONES = {
  forzar_cambio: "Forzó el cambio de clave",
  forzar_cambio_organizacion: "Forzó el cambio de clave a la organización",
  quitar_obligacion: "Canceló el cambio de clave",
  quitar_regla_organizacion: "Quitó la regla de la organización",
  desactivar: "Quitó el acceso",
  activar: "Devolvió el acceso",
  cerrar_sesiones: "Cerró las sesiones",
  quitar_dispositivo: "Quitó un aparato",
  clave_creada: "Creó su clave de Jarvis",
};

function fecha(texto) {
  if (!texto) return "nunca";
  const d = new Date(texto);
  if (Number.isNaN(d.getTime())) return texto;
  return d.toLocaleString("es", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function minuscula(texto) {
  return texto.charAt(0).toLowerCase() + texto.slice(1);
}

function el(etiqueta, clase, texto) {
  const nodo = document.createElement(etiqueta);
  if (clase) nodo.className = clase;
  if (texto !== undefined) nodo.textContent = texto;
  return nodo;
}

function chip(texto, tipo = "") {
  return el("span", `chip ${tipo}`.trim(), texto);
}

function boton(texto, alTocar, { peligro = false } = {}) {
  const b = el("button", `boton-mini${peligro ? " peligro" : ""}`, texto);
  b.type = "button";
  b.addEventListener("click", async () => {
    b.disabled = true;
    try { await alTocar(); } finally { b.disabled = false; }
  });
  return b;
}

async function pedirAlServidor(ruta, metodo = "POST") {
  const r = await fetch(ruta, { method: metodo });
  const cuerpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    await avisar(cuerpo.error || `No se pudo (error ${r.status}).`);
    return null;
  }
  return cuerpo;
}

export async function abrirPanelCuentas() {
  panel.hidden = false;
  await refrescar();
}

async function refrescar() {
  const lista = $$("cuentas-lista");
  const r = await fetch("/api/cuentas");
  const cuerpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    for (const id of ["cuentas-aviso", "cuentas-organizaciones", "cuentas-servidor", "cuentas-auditoria"]) $$(id).replaceChildren();
    lista.replaceChildren(el("p", "vacio", cuerpo.tu_id
      ? `Solo para superadmins. Tu id es ${cuerpo.tu_id}: para entrar aquí tiene que estar en JARVIS_SUPERADMINS.`
      : cuerpo.error || "No se pudo cargar."));
    return;
  }
  datos = cuerpo;
  pintarAviso();
  pintarOrganizaciones();
  pintarCuentas();
  pintarServidor();
  pintarAuditoria();
}

function pintarAviso() {
  const caja = $$("cuentas-aviso");
  caja.replaceChildren();
  if (!datos.encendido) {
    caja.append(el("p", "fuente-estado mal", "JARVIS_CLAVES_PROPIAS está apagado en el servidor: ninguna de estas marcas se aplica ahora."));
  }
  if (!datos.directorio_ok) {
    caja.append(el("p", "fuente-estado", "No se pudo leer el directorio de los paneles: la lista muestra solo a quienes ya entraron."));
  }
}

function pintarOrganizaciones() {
  const caja = $$("cuentas-organizaciones");
  caja.replaceChildren();
  for (const org of datos.organizaciones) {
    if (!org.id) continue;   // sin organización: no hay a quién aplicarle una regla
    const tarjeta = el("div", "fuente cuentas-org");
    const cabecera = el("div", "fuente-cabecera");
    cabecera.append(el("div", "fuente-titulo", org.nombre));
    const etiquetas = el("div", "fuente-etiquetas");
    if (org.regla_desde) etiquetas.append(chip(`Clave propia obligatoria desde ${fecha(org.regla_desde)}`, "chip-alerta"));
    cabecera.append(etiquetas);
    const resumen = el("div", "fuente-destino",
      `${org.cuentas} ${org.cuentas === 1 ? "cuenta" : "cuentas"} · ${org.con_clave} con clave propia · ` +
      `${org.pendientes} ${org.pendientes === 1 ? "debe" : "deben"} crearla`);
    const acciones = el("div", "fuente-acciones");
    acciones.append(boton("Forzar cambio de clave a toda la organización", async () => {
      const ok = await confirmar(
        `Todas las cuentas activas de ${org.nombre} (menos los superadmins) tendrán que crear una clave nueva de Jarvis la próxima vez que entren. ` +
        "Sus sesiones abiertas se cierran ahora. Quien entre por primera vez después también la tendrá que crear.\n\n" +
        "Los relojes y lentes vinculados siguen funcionando.", { si: "Forzar a todos", peligro: true });
      if (!ok) return;
      const r = await pedirAlServidor(`/api/cuentas/organizacion/${encodeURIComponent(org.id)}/forzar-cambio`);
      if (r) { await avisar(`Listo: ${r.marcadas} cuentas deben crear su clave.`); await refrescar(); }
    }, { peligro: true }));
    if (org.regla_desde) {
      acciones.append(boton("Quitar la regla", async () => {
        const ok = await confirmar(
          `Quienes de ${org.nombre} todavía no crearon su clave vuelven a entrar con la del panel, como antes. ` +
          "Quienes ya la crearon la siguen usando.", { si: "Quitar la regla" });
        if (!ok) return;
        if (await pedirAlServidor(`/api/cuentas/organizacion/${encodeURIComponent(org.id)}/quitar-regla`)) await refrescar();
      }));
    }
    tarjeta.append(cabecera, resumen, acciones);
    caja.append(tarjeta);
  }
}

function coincide(cuenta, texto) {
  if (!texto) return true;
  return `${cuenta.nombre} ${cuenta.email || ""} ${cuenta.organizacion}`.toLowerCase().includes(texto);
}

function pintarCuentas() {
  const lista = $$("cuentas-lista");
  lista.replaceChildren();
  const texto = $$("cuentas-buscar").value.trim().toLowerCase();
  const visibles = datos.cuentas.filter((c) => coincide(c, texto));
  if (!visibles.length) {
    lista.append(el("p", "vacio", texto ? "Nadie coincide con la búsqueda." : "Todavía no hay cuentas."));
    return;
  }
  for (const cuenta of visibles) lista.append(tarjetaDeCuenta(cuenta));
}

function tarjetaDeCuenta(c) {
  const tarjeta = el("div", `fuente${c.activa ? "" : " inactiva"}`);
  const cabecera = el("div", "fuente-cabecera");
  cabecera.append(el("div", "fuente-titulo", c.nombre || c.email || c.id));
  const etiquetas = el("div", "fuente-etiquetas");
  etiquetas.append(chip(c.rol, "chip-tipo"));
  etiquetas.append(c.activa ? chip("Activa", "chip-ok") : chip("Sin acceso", "chip-alerta"));
  if (c.debe_cambiar) etiquetas.append(chip("Debe crear su clave", "chip-alerta"));
  else if (c.tiene_clave_propia) etiquetas.append(chip("Clave propia", "chip-ok"));
  else etiquetas.append(chip(c.origen === "panel" ? "Clave del panel" : "Clave inicial"));
  if (c.con_permiso === false) etiquetas.append(chip("Sin permiso en el panel", "chip-apagado"));
  cabecera.append(etiquetas);

  const destino = el("div", "fuente-destino", [c.email, c.organizacion, c.origen].filter(Boolean).join(" · "));
  const detalle = el("div", "fuente-estado",
    `Último acceso: ${fecha(c.ultimo_acceso)}` + (c.clave_cambiada ? ` · Clave creada: ${fecha(c.clave_cambiada)}` : ""));

  const aparatos = el("div", "cuentas-aparatos");
  for (const d of c.dispositivos) {
    const fila = el("div", "cuentas-aparato");
    fila.append(el("span", "", medidorDelAparato(d)));
    fila.append(boton("Quitar", async () => {
      const ok = await confirmar(`¿Quitar «${d.nombre}» de ${c.nombre}? El aparato deja de funcionar y habrá que vincularlo de nuevo.`,
        { si: "Quitar", peligro: true });
      if (!ok) return;
      if (await pedirAlServidor(`/api/cuentas/${encodeURIComponent(c.id)}/dispositivos/${encodeURIComponent(d.id)}`, "DELETE")) await refrescar();
    }, { peligro: true }));
    aparatos.append(fila);
  }

  const acciones = el("div", "fuente-acciones");
  const ruta = (accion) => `/api/cuentas/${encodeURIComponent(c.id)}/${accion}`;
  if (c.debe_cambiar) {
    acciones.append(boton("Cancelar el cambio", async () => {
      const ok = await confirmar(c.tiene_clave_propia
        ? `${c.nombre} vuelve a entrar con su clave de Jarvis de antes.`
        : `${c.nombre} vuelve a entrar con la clave del panel, como antes.`, { si: "Cancelar el cambio" });
      if (ok && await pedirAlServidor(ruta("quitar-obligacion"))) await refrescar();
    }));
  } else {
    acciones.append(boton("Forzar cambio de clave", async () => {
      const ok = await confirmar(`${c.nombre} tendrá que crear una clave nueva de Jarvis al entrar. Sus sesiones abiertas se cierran ahora. ` +
        "Nadie de Nebo la ve ni la puede poner.", { si: "Forzar cambio", peligro: true });
      if (ok && await pedirAlServidor(ruta("forzar-cambio"))) await refrescar();
    }, { peligro: true }));
  }
  acciones.append(boton("Cerrar sesiones", async () => {
    const ok = await confirmar(`Se cierran las sesiones de ${c.nombre} en todos sus navegadores y paneles. Los aparatos siguen.`,
      { si: "Cerrar sesiones" });
    if (ok && await pedirAlServidor(ruta("cerrar-sesiones"))) await refrescar();
  }));
  if (c.activa && c.id !== datos.yo) {
    acciones.append(boton("Quitar acceso", async () => {
      const ok = await confirmar(`${c.nombre} deja de poder usar Jarvis (navegador, panel, reloj y lentes) hasta que se lo devuelvas. ` +
        "No toca su cuenta del panel.", { si: "Quitar acceso", peligro: true });
      if (ok && await pedirAlServidor(ruta("desactivar"))) await refrescar();
    }, { peligro: true }));
  } else if (!c.activa) {
    acciones.append(boton("Devolver acceso", async () => {
      if (await pedirAlServidor(ruta("activar"))) await refrescar();
    }));
  }

  const telefono = lineasDelTelefono(c.telefono);
  if (c.telefono?.alerta) etiquetas.append(chip("Teléfono sin contacto", "chip-alerta"));
  // Lentes (por el teléfono), 🔴 lo desvinculado y lo último que pasó con los aparatos.
  const lentes = medidorDeLentes(c.telefono?.aparatos?.[0]);
  if (lentes) telefono.append(el("br"), lentes);
  for (const linea of desvinculados(c.historial_aparatos, c.dispositivos)) telefono.append(el("br"), linea);
  const ultimo = (c.historial_aparatos || [])[0];
  if (ultimo && ultimo.accion === "vinculado") telefono.append(el("br"), `Último cambio: ${textoDelHistorial(ultimo)}`);

  tarjeta.append(cabecera, destino, detalle, telefono);
  if (c.dispositivos.length) tarjeta.append(aparatos);
  tarjeta.append(acciones);
  return tarjeta;
}

/** Cómo tiene el teléfono los permisos (APK v15+) y cuándo se supo de él (avisos_telefono.py):
    «Samsung SM-S942B · app 15 · notificaciones ✅ · batería ⚠️ · micrófono ✅ · conectado hace 3 min». */
function lineasDelTelefono(t) {
  const caja = el("div", `fuente-estado${t?.alerta ? " mal" : ""}`);
  if (!t) {
    caja.textContent = "Teléfono: sin datos (nunca se conectó o app vieja)";
    return caja;
  }
  const contacto = t.ultimo ? `conectado ${haceCuanto(t.minutos)}` : "sin contacto todavía";
  if (!t.aparatos?.length) {
    caja.textContent = `Teléfono: sin datos (app vieja)${t.version ? ` · app ${t.version}` : ""} · ${contacto}`;
    return caja;
  }
  t.aparatos.forEach((a, i) => {
    if (i) caja.append(el("br"));
    caja.append(`${resumenDelAparato(a)} · ${i === 0 ? contacto : `revisado ${haceCuanto(a.minutos)}`}`);
  });
  return caja;
}

function pintarServidor() {
  const caja = $$("cuentas-servidor");
  caja.replaceChildren();
  if (!datos.servidor.length) return;
  caja.append(el("h3", "", "Claves del servidor"));
  caja.append(el("p", "vacio", "Entran con una clave de las variables del servidor (JARVIS_PASSWORD…). Se manejan allí, no aquí."));
  for (const s of datos.servidor) {
    const fila = el("div", "fuente cuentas-servidor-fila");
    const cabecera = el("div", "fuente-cabecera");
    cabecera.append(el("div", "fuente-titulo", s.nombre));
    const etiquetas = el("div", "fuente-etiquetas");
    etiquetas.append(chip(s.puente ? "puente" : s.rol === "admin" ? "administra" : "usuario", "chip-tipo"));
    if (s.dispositivos.length) etiquetas.append(chip(`${s.dispositivos.length} aparatos`));
    cabecera.append(etiquetas);
    fila.append(cabecera);
    caja.append(fila);
  }
}

function pintarAuditoria() {
  const caja = $$("cuentas-auditoria");
  caja.replaceChildren();
  if (!datos.auditoria.length) {
    caja.append(el("p", "vacio", "Todavía no hay cambios."));
    return;
  }
  const tabla = el("div", "cuentas-auditoria");
  for (const a of datos.auditoria) {
    const fila = el("div", "cuentas-registro");
    fila.append(el("span", "cuentas-registro-fecha", fecha(a.cuando)));
    const texto = el("span", "");
    const objetivo = a.objetivo_nombre && a.objetivo_nombre !== a.actor_nombre ? ` · ${a.objetivo_nombre}` : "";
    texto.append(el("strong", "", a.actor_nombre || "?"), document.createTextNode(` ${minuscula(ACCIONES[a.accion] || a.accion)}${objetivo}`));
    if (a.detalle) texto.append(el("span", "cuentas-registro-detalle", a.detalle));
    fila.append(texto);
    tabla.append(fila);
  }
  caja.append(tabla);
}

$$("cuentas-buscar").addEventListener("input", () => { if (datos) pintarCuentas(); });
$$("btn-refrescar-cuentas").addEventListener("click", refrescar);
$$("btn-cerrar-cuentas").addEventListener("click", () => { panel.hidden = true; });
