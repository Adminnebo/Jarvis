/* Panel de Integraciones: una tarjeta por app (Google, WhatsApp, Outlook), la de
   "Reloj y lentes" (los aparatos de la persona) y, si hay alguna conectada, la
   tarjeta "Avisos" con las reglas de "importante" y que hace la app al tocar
   un aviso. El horario laboral va con el calendario (Google, o el Outlook por Zernio). */

import { agendaNativa, enLaApp, olvidarAgenda, sincronizarAgenda } from "./agenda.js";
import {
  abrirAjustes, abrirAjustesDeLaMarca, activar, avisosNativos, contactoDelTelefono, desactivar, estado as estadoDeAvisos,
  desvinculados, haceCuanto, medidorDeLentes, medidorDelAparato, pedirBateria, probarAviso, resumenDelAparato,
} from "./notificaciones.js";
import { bloqueDeLentes } from "./lentes.js";
import { bloque as bloqueDeNotificacionesWeb } from "/push.js";
import { bloqueDelReloj } from "./reloj.js";
import { bloqueDeLaApp } from "./app-movil.js";
import { avisar, confirmar } from "/dialogo.js";

const $$ = (id) => document.getElementById(id);
const panel = $$("panel-integraciones");
const lista = $$("lista-integraciones");

const APPS = {
  gmail: {
    conectar: "Conectar Google", cambiar: "Cambiar de cuenta",
    ruta: "/integraciones/gmail/conectar", borrar: "/api/integraciones/gmail",
    adios: (c) => `¿Desconectar ${c}? Jarvis dejará de usar tu correo, calendario, Drive, tareas y contactos de Google.`,
    nota: "Al conectar, Google te muestra una casilla por cada cosa: márcalas todas para que Jarvis pueda usarlas.",
    // Si falta algo de lo que se puede dar, un boton para volver a pasar por Google y marcarlo.
    agregar: "Agregar permisos",
    // El horario va en la tarjeta de Outlook si está conectado; si no, aquí (si dio el calendario).
    extra: (app, apps) => app.calendario && !apps.some((a) => a.app === "outlook" && a.estado === "conectado" && a.calendario)
      ? formularioDeHorario() : null,
    avisoConectado: (app) => app.calendario === false
      ? "Jarvis todavía no puede ver tu calendario de Google: toca Agregar permisos y marca la casilla del calendario."
      : "",
  },
  whatsapp: {
    conectar: "Conectar WhatsApp", cambiar: "Cambiar número",
    ruta: "/integraciones/whatsapp/conectar", borrar: "/api/integraciones/whatsapp",
    adios: (c) => `¿Desconectar ${c}? Seguirás usando WhatsApp en tu teléfono, pero Jarvis dejará de leer y avisarte.`,
    // Con Zernio (plan B) se escanea con WhatsApp Business; con Evolution, desde "Dispositivos vinculados".
    nota: "Escanearás un código QR desde tu teléfono. Si pasas más de 14 días sin abrir WhatsApp, se desvincula y tendrás que conectarlo de nuevo.",
    extra: (app) => app.vincular ? bloqueDeAgenda() : null,
  },
  outlook: {
    conectar: "Conectar Outlook", cambiar: "Reconectar",
    ruta: "/integraciones/outlook/conectar", borrar: "/api/integraciones/outlook",
    adios: (c) => `¿Desconectar ${c}? Jarvis dejará de leer tu correo de Outlook.`,
    nota: "Entrarás con tu cuenta de Microsoft y aceptas los permisos. Si tu empresa usa Microsoft 365, puede que su administrador tenga que aprobar Jarvis la primera vez.",
    agregar: "Agregar permisos",
    // El horario es del calendario: solo si este Outlook lo trae.
    extra: (app) => app.calendario ? formularioDeHorario() : null,
  },
};

export async function abrirPanelIntegraciones() {
  panel.hidden = false;
  await pintar();
}

async function pintar() {
  const { apps } = await (await fetch("/api/integraciones")).json();
  lista.innerHTML = "";
  for (const app of apps) lista.appendChild(APPS[app.app] ? tarjetaApp(app, apps) : tarjetaBase(app));
  lista.appendChild(await tarjetaAparatos());
  if (apps.some((a) => a.estado === "conectado")) lista.appendChild(await tarjetaAvisos());
  if (!enLaApp()) lista.appendChild(tarjetaDeEsteDispositivo());
  else await agregarTarjetaDeLaApp();
}

/** «App de Jarvis» (solo en el APK): su versión y, si hay una nueva, «Actualizar la app»
    (app-movil.js). Con una versión nueva va arriba: ahí lleva la notificación. */
async function agregarTarjetaDeLaApp() {
  const tarjeta = tarjetaBase({
    nombre: "App de Jarvis",
    descripcion: "La app de este teléfono. Las versiones nuevas se instalan desde aquí, sin bajar archivos.",
  });
  try {
    const { caja, hayNueva } = await bloqueDeLaApp();
    tarjeta.appendChild(caja);
    if (hayNueva) lista.prepend(tarjeta);
    else lista.appendChild(tarjeta);
  } catch { /* sin la tarjeta: lo demás sigue */ }
}

function tarjetaBase(app) {
  const tarjeta = document.createElement("div");
  tarjeta.className = "fuente integracion";
  const cabecera = document.createElement("div");
  cabecera.className = "fuente-cabecera";
  const titulo = document.createElement("div");
  titulo.className = "fuente-titulo";
  titulo.textContent = app.nombre;
  cabecera.append(titulo);
  const descripcion = document.createElement("div");
  descripcion.className = "fuente-destino";
  descripcion.textContent = app.descripcion;
  tarjeta.append(cabecera, descripcion);
  return tarjeta;
}

/** Lo que la persona dio en Google: una línea por cosa, con ✓ o con "falta". */
function listaDePermisos(permisos) {
  const caja = document.createElement("ul");
  caja.className = "integracion-permisos";
  for (const p of permisos) {
    const fila = document.createElement("li");
    fila.className = p.concedido ? "si" : "no";
    fila.textContent = `${p.concedido ? "✓" : "—"} ${p.nombre}${p.concedido ? "" : " (sin permiso)"}`;
    caja.appendChild(fila);
  }
  return caja;
}

function textoDeEstado(app) {
  if (!app.disponible) return "No disponible todavía.";
  if (app.estado === "conectado") return `Conectado como ${app.cuenta}`;
  if (app.estado === "desconectado" && app.error) return `Desconectado: ${app.error} Vuelve a conectar.`;
  return "Sin conectar.";
}

function tarjetaApp(app, apps) {
  const datos = APPS[app.app];
  const tarjeta = tarjetaBase(app);
  const estado = document.createElement("p");
  estado.className = "integracion-estado" + (app.estado === "conectado" ? " ok" : "");
  estado.textContent = textoDeEstado(app);
  tarjeta.appendChild(estado);

  const aviso = app.estado === "conectado" && datos.avisoConectado ? datos.avisoConectado(app) : "";
  if (aviso) {
    const nota = document.createElement("p");
    nota.className = "fuente-destino";
    nota.textContent = aviso;
    tarjeta.appendChild(nota);
  }
  if (app.estado === "conectado" && app.permisos) tarjeta.appendChild(listaDePermisos(app.permisos));
  if (datos.nota && app.disponible && app.estado !== "conectado") {
    const nota = document.createElement("p");
    nota.className = "fuente-destino";
    nota.textContent = datos.nota;
    tarjeta.appendChild(nota);
  }

  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  if (app.disponible && app.vincular) {
    // WhatsApp por Evolution: se vincula aquí mismo con un QR (o un código), sin salir de Jarvis.
    const conectar = document.createElement("button");
    conectar.className = app.estado === "conectado" ? "boton-mini" : "boton-mini primario";
    conectar.textContent = app.estado === "conectado" ? datos.cambiar : datos.conectar;
    conectar.addEventListener("click", () => {
      acciones.hidden = true;
      tarjeta.appendChild(bloqueDeVinculo(() => { acciones.hidden = false; }));
    });
    acciones.appendChild(conectar);
  } else if (app.disponible) {
    const conectar = document.createElement("a");
    conectar.className = app.estado === "conectado" ? "boton-mini" : "boton-mini primario";
    conectar.href = datos.ruta;
    // Fuera del marco: Google y Microsoft no abren su inicio de sesion dentro de un iframe
    // (Google da un 403), y en la app eso lo manda al navegador, donde si se puede.
    conectar.target = "_top";
    conectar.textContent = app.estado === "conectado" ? datos.cambiar : datos.conectar;
    const falta = app.estado === "conectado" && datos.agregar && app.permisos?.some((p) => !p.concedido);
    if (falta) {
      // Mismo camino que conectar: Google vuelve a mostrar las casillas, con las que ya dio marcadas.
      const agregar = conectar.cloneNode();
      agregar.textContent = datos.agregar;
      acciones.appendChild(agregar);
    }
    acciones.appendChild(conectar);
  }
  if (app.estado === "conectado") {
    const desconectar = document.createElement("button");
    desconectar.className = "boton-mini peligro";
    desconectar.textContent = "Desconectar";
    desconectar.addEventListener("click", async () => {
      if (!(await confirmar(datos.adios(app.cuenta), { si: "Desconectar", peligro: true }))) return;
      await fetch(datos.borrar, { method: "DELETE" });
      pintar();
    });
    acciones.appendChild(desconectar);
  }
  tarjeta.appendChild(acciones);
  const extra = datos.extra && app.estado === "conectado" ? datos.extra(app, apps) : null;
  if (extra) tarjeta.appendChild(extra);
  return tarjeta;
}

/* Vincular WhatsApp: muestra el QR que da Evolution (se renueva solo) o, si la
   persona está en el mismo teléfono, un código de 8 letras para "Vincular con
   número de teléfono". Sondea cada 3 s hasta que queda conectado. */
function bloqueDeVinculo(alCerrar) {
  const bloque = document.createElement("div");
  bloque.className = "vinculo";
  bloque.innerHTML = `
    <p class="vinculo-mensaje" role="status">Preparando…</p>
    <img class="vinculo-qr" alt="Código QR para vincular WhatsApp" hidden>
    <p class="vinculo-codigo" hidden></p>
    <ol class="vinculo-pasos fuente-destino">
      <li>Abre WhatsApp en tu teléfono.</li>
      <li>Toca <b>⋮</b> (o Ajustes) → <b>Dispositivos vinculados</b> → <b>Vincular un dispositivo</b>.</li>
      <li class="vinculo-paso-qr">Apunta la cámara a este código.</li>
      <li class="vinculo-paso-codigo" hidden>Toca <b>Vincular con número de teléfono</b> y escribe el código.</li>
    </ol>
    <form class="integracion-reglas vinculo-numero" hidden>
      <label><span>Tu número de WhatsApp</span><input name="numero" inputmode="tel" placeholder="809 555 1234"></label>
      <div class="fuente-acciones"><button class="boton-mini" type="submit">Pedir código</button></div>
    </form>
    <div class="fuente-acciones">
      <button type="button" class="boton-mini vinculo-cambiar">Estoy en este teléfono: usar un código</button>
      <button type="button" class="boton-mini vinculo-cancelar">Cancelar</button>
    </div>`;
  const $ = (sel) => bloque.querySelector(sel);
  let temporizador = null;
  let vivo = true;

  const cerrar = () => {
    vivo = false;
    clearTimeout(temporizador);
    bloque.remove();
    alCerrar();
  };

  function mostrar(datos) {
    if (!vivo) return;
    if (datos.error) {
      $(".vinculo-mensaje").textContent = datos.error;
      $(".vinculo-mensaje").classList.add("integracion-mensaje", "mal");
      return;
    }
    if (datos.estado === "conectado") {
      vivo = false;
      clearTimeout(temporizador);
      $(".vinculo-mensaje").textContent = `Listo: conectado como ${datos.cuenta}.`;
      setTimeout(pintar, 1200);
      return;
    }
    if (datos.estado === "sin_conectar") return;
    const conCodigo = Boolean(datos.codigo);
    $(".vinculo-mensaje").classList.remove("integracion-mensaje", "mal");
    $(".vinculo-mensaje").textContent = conCodigo ? "Tu código para vincular:" : "Escanea este código con WhatsApp:";
    $(".vinculo-qr").hidden = conCodigo || !datos.qr;
    if (datos.qr && !conCodigo) $(".vinculo-qr").src = datos.qr;
    $(".vinculo-codigo").hidden = !conCodigo;
    if (conCodigo) $(".vinculo-codigo").textContent = datos.codigo.replace(/^(.{4})(.{4})$/, "$1-$2");
    $(".vinculo-paso-qr").hidden = conCodigo;
    $(".vinculo-paso-codigo").hidden = !conCodigo;
  }

  async function pedir(metodo, cuerpo) {
    try {
      const r = await fetch("/api/integraciones/whatsapp/vincular", metodo === "POST"
        ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(cuerpo) }
        : {});
      return await r.json();
    } catch {
      return { error: "Sin conexión con Jarvis. Reintentando…" };
    }
  }

  async function sondear() {
    if (!vivo) return;
    mostrar(await pedir("GET"));
    if (vivo) temporizador = setTimeout(sondear, 3000);
  }

  $(".vinculo-cancelar").addEventListener("click", cerrar);
  $(".vinculo-cambiar").addEventListener("click", () => {
    $(".vinculo-cambiar").hidden = true;
    $(".vinculo-numero").hidden = false;
    $(".vinculo-numero").numero.focus();
  });
  $(".vinculo-numero").addEventListener("submit", async (evento) => {
    evento.preventDefault();
    clearTimeout(temporizador);
    $(".vinculo-mensaje").textContent = "Pidiendo el código…";
    const datos = await pedir("POST", { numero: $(".vinculo-numero").numero.value });
    mostrar(datos);
    if (!datos.error) { $(".vinculo-numero").hidden = true; temporizador = setTimeout(sondear, 3000); }
  });

  pedir("POST", {}).then((datos) => {
    mostrar(datos);
    if (!datos.error) temporizador = setTimeout(sondear, 3000);
  });
  return bloque;
}

/* Reloj y lentes: cada aparato es de la persona (su memoria, sus integraciones, su
   gasto). El reloj se vincula con un código de 6 letras que canjea una vez; los lentes
   se conectan aquí mismo desde la app del teléfono (lentes.js) y usan su sesión. */
const APARATOS = { reloj: "Reloj", lentes: "Lentes" };

async function tarjetaAparatos() {
  const tarjeta = tarjetaBase({
    nombre: "Reloj y lentes",
    descripcion: "Habla con Jarvis desde tu reloj o tus lentes con tu misma cuenta: tus correos, "
      + "tu WhatsApp, tu calendario y tu memoria. Lo que gasten se anota a tu nombre.",
  });
  let aparatos = [];
  let historial = [];     // vínculos y desvínculos (quién y cuándo): para el 🔴 de los que ya no están
  let publicada = null;   // la última versión de la app del reloj que publica Jarvis
  let telefono = null;    // lo que dijo el teléfono (app v15+), con los lentes
  await Promise.all([
    fetch("/api/dispositivos").then((r) => r.json()).then((d) => { aparatos = d.dispositivos || []; historial = d.historial || []; })
      .catch(() => { /* sin red: la tarjeta sale igual, sin la lista */ }),
    fetch("/api/reloj/version").then((r) => (r.ok ? r.json() : null)).then((v) => { publicada = v; })
      .catch(() => {}),
    contactoDelTelefono().then((c) => { telefono = c; }).catch(() => {}),
  ]);
  // Relojes con una versión más vieja que la publicada (los de antes de la 2.3 no dicen cuál).
  const viejos = publicada
    ? aparatos.filter((a) => a.tipo === "reloj" && !(a.version_code >= publicada.versionCode))
    : [];

  const estado = document.createElement("p");
  estado.className = "integracion-estado" + (aparatos.length ? " ok" : "");
  estado.textContent = aparatos.length
    ? `${aparatos.length === 1 ? "Un aparato vinculado" : `${aparatos.length} aparatos vinculados`}.`
    : "Reloj: ninguno vinculado.";
  tarjeta.appendChild(estado);

  // 🔴 los que se desvincularon (y desde dónde), y los lentes vistos desde el teléfono.
  const extra = [...desvinculados(historial, aparatos), medidorDeLentes(telefono?.aparatos?.[0])].filter(Boolean);
  if (extra.length) {
    const nota = document.createElement("p");
    nota.className = "fuente-estado";
    extra.forEach((linea, i) => { if (i) nota.append(document.createElement("br")); nota.append(linea); });
    tarjeta.appendChild(nota);
  }
  if (aparatos.some((a) => a.tipo === "reloj" && !a.conectado)) {
    const ayuda = document.createElement("p");
    ayuda.className = "fuente-destino";
    ayuda.textContent = "El reloj solo habla con Jarvis cuando lo usas: «sin contacto» no siempre es un problema. Si no responde, ábrelo y toca para reconectar; no hace falta desvincularlo.";
    tarjeta.appendChild(ayuda);
  }

  for (const a of aparatos) {
    const fila = document.createElement("div");
    fila.className = "fuente-acciones aparato";
    const texto = document.createElement("span");
    texto.className = "fuente-destino";
    // Medidor: vinculado ✅ · 🟢 conectado (contacto hace < 10 min) o 🟡 sin contacto hace X.
    let texto_ = medidorDelAparato(a);
    if (a.tipo === "reloj" && !a.version_nombre) texto_ += " · versión anterior a la 2.3";
    if (viejos.includes(a)) texto_ += ` (hay la ${publicada.versionName})`;
    if (a.ultimo_uso) texto_ += ` · último contacto ${new Date(a.ultimo_uso).toLocaleString("es")}`;
    texto.textContent = texto_;
    const quitar = document.createElement("button");
    quitar.className = "boton-mini peligro";
    quitar.textContent = "Desvincular";
    quitar.addEventListener("click", async () => {
      if (!(await confirmar(`¿Desvincular ${a.nombre}? Dejará de poder hablar con Jarvis hasta que lo vincules otra vez.`, { si: "Desvincular", peligro: true }))) return;
      await fetch(`/api/dispositivos/${encodeURIComponent(a.id)}`, { method: "DELETE" });
      pintar();
    });
    fila.append(texto, quitar);
    tarjeta.appendChild(fila);
  }

  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  for (const tipo of ["reloj"]) {
    const vincular = document.createElement("button");
    vincular.className = "boton-mini";
    const etiqueta = `Vincular ${APARATOS[tipo].toLowerCase()}`;
    vincular.textContent = etiqueta;
    vincular.addEventListener("click", () => {
      if (vincular.disabled) return;
      codigoPedidoEn[tipo] = Date.now();
      acciones.hidden = true;
      tarjeta.appendChild(bloqueDeCodigo(tipo, () => {
        acciones.hidden = false;
        esperarParaPedirOtra(vincular, tipo, etiqueta);
      }));
    });
    esperarParaPedirOtra(vincular, tipo, etiqueta);
    acciones.appendChild(vincular);
  }
  tarjeta.appendChild(acciones);
  // El reloj se instala desde aquí (en la app v8+): por Wi-Fi y ya vinculado. Y se actualiza
  // (app v13+) con la versión que publica Jarvis, sin un APK nuevo del teléfono.
  tarjeta.appendChild(bloqueDelReloj(enLaApp(), () => pintar(), { publicada, viejos }));
  // Los lentes, paso por paso desde aquí (en la app); sin códigos.
  tarjeta.appendChild(bloqueDeLentes(enLaApp()));
  return tarjeta;
}

/* «Vincular reloj» no se puede volver a tocar hasta 10 s después de la última vez
   (antes, dos toques seguidos daban dos códigos y el primero dejaba de servir). Y si
   se toca otra vez, el servidor devuelve el mismo código mientras siga vigente. */
const ESPERA_CODIGO_MS = 10_000;
const codigoPedidoEn = {};

function esperarParaPedirOtra(boton, tipo, etiqueta) {
  const quedan = () => ESPERA_CODIGO_MS - (Date.now() - (codigoPedidoEn[tipo] || 0));
  if (quedan() <= 0) { boton.disabled = false; boton.textContent = etiqueta; return; }
  boton.disabled = true;
  const tic = () => {
    const ms = quedan();
    if (!boton.isConnected || ms <= 0) {
      clearInterval(espera);
      boton.disabled = false;
      boton.textContent = etiqueta;
      return;
    }
    boton.textContent = `${etiqueta} (${Math.ceil(ms / 1000)} s)`;
  };
  const espera = setInterval(tic, 250);
  tic();
}

function bloqueDeCodigo(tipo, alCerrar) {
  const bloque = document.createElement("div");
  bloque.className = "vinculo";
  bloque.innerHTML = `
    <p class="vinculo-mensaje" role="status">Pidiendo un código…</p>
    <p class="vinculo-codigo" hidden></p>
    <ol class="vinculo-pasos fuente-destino">
      <li>${tipo === "lentes"
        ? "Abre la app <b>Jarvis Lentes</b> en el teléfono de los lentes y toca <b>Vincular</b>."
        : "Abre Jarvis en el reloj y toca <b>Código</b>."}</li>
      <li>Escribe este código. Sirve una sola vez.</li>
    </ol>
    <div class="fuente-acciones">
      <button type="button" class="boton-mini vinculo-listo">Ya lo vinculé</button>
      <button type="button" class="boton-mini vinculo-cancelar">Cancelar</button>
    </div>`;
  const $ = (sel) => bloque.querySelector(sel);
  let reloj = null;
  const cerrar = () => { clearInterval(reloj); bloque.remove(); alCerrar(); };
  $(".vinculo-cancelar").addEventListener("click", cerrar);
  $(".vinculo-listo").addEventListener("click", () => { clearInterval(reloj); pintar(); });

  (async () => {
    try {
      const r = await fetch("/api/dispositivos/codigo", {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ tipo }),
      });
      const datos = await r.json();
      if (!r.ok) throw new Error(datos.error || "No se pudo pedir el código.");
      let restantes = datos.vence_en;
      $(".vinculo-codigo").textContent = datos.codigo;
      $(".vinculo-codigo").hidden = false;
      const contar = () => {
        if (!bloque.isConnected) { clearInterval(reloj); return; }
        const m = Math.floor(restantes / 60), s = String(restantes % 60).padStart(2, "0");
        $(".vinculo-mensaje").textContent = restantes > 0 ? `Tu código (vence en ${m}:${s}):` : "El código venció. Cancela y pide otro.";
        if (restantes <= 0) { clearInterval(reloj); $(".vinculo-codigo").hidden = true; }
        restantes -= 1;
      };
      contar();
      reloj = setInterval(contar, 1000);
    } catch (error) {
      $(".vinculo-mensaje").textContent = error.message || "Sin conexión con Jarvis.";
      $(".vinculo-mensaje").classList.add("integracion-mensaje", "mal");
    }
  })();
  return bloque;
}

async function tarjetaAvisos() {
  const tarjeta = tarjetaBase({
    nombre: "Avisos",
    descripcion: "Jarvis revisa tus correos y chats nuevos y te avisa de lo que escribas aquí y de lo serio de tu trabajo: clientes detenidos, problemas, plazos y posibles engaños. Si no escribes nada, solo de lo serio.",
  });
  tarjeta.appendChild(await formularioDeReglas());
  tarjeta.appendChild(enLaApp() ? bloqueDeNotificaciones() : bloqueDelTelefonoDesdeAfuera());
  return tarjeta;
}

/** «Último contacto del teléfono: hace 3 min» (avisos_telefono.py) y, por cada teléfono con la
    app v15+, cómo tiene los permisos. Con más de 1 h sin contacto, en rojo: el ahorro de
    batería lo está frenando y los avisos no le llegan. */
function pintarContacto(c, nodo) {
  nodo.replaceChildren();
  nodo.className = "fuente-estado";
  if (!c?.ultimo && !c?.aparatos?.length) {
    nodo.textContent = "Último contacto del teléfono: todavía ninguno. Abre la app de Jarvis en tu teléfono con las notificaciones encendidas.";
    return;
  }
  let linea = `Último contacto del teléfono: ${c.ultimo ? haceCuanto(c.minutos) : "todavía ninguno"}`;
  if (c.alerta) {
    nodo.classList.add("mal");
    linea += ". Hace más de 3 horas que tu teléfono no revisa: el ahorro de batería lo está frenando y los avisos pueden tardar. Abre Jarvis en el teléfono y sigue los pasos de batería.";
  } else {
    linea += ".";
  }
  nodo.append(linea);
  if (!c.aparatos?.length) {
    nodo.append(document.createElement("br"), "Permisos del teléfono: sin datos (app vieja: actualízala a la v15).");
  }
  for (const a of c.aparatos || []) {
    nodo.append(document.createElement("br"), `${resumenDelAparato(a)} · revisado ${haceCuanto(a.minutos)}`);
  }
}

/** Fuera del APK (la computadora): solo saber del teléfono y probarlo. Oculto si nunca hubo teléfono. */
function bloqueDelTelefonoDesdeAfuera() {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono";
  caja.hidden = true;
  const linea = document.createElement("p");
  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  caja.append(linea, acciones);
  contactoDelTelefono().then((c) => {
    if (!c?.ultimo && !c?.aparatos?.length) return;
    pintarContacto(c, linea);
    acciones.appendChild(botonDeProbar());
    caja.hidden = false;
  }).catch(() => { /* sin dato: sin bloque */ });
  return caja;
}

function botonDeProbar() {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "boton-mini";
  b.textContent = "Probar aviso";
  b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      await probarAviso();
      // v16+ (Firebase): en segundos también con la app cerrada. Antes: hasta 15 min.
      b.textContent = "Enviada: llega en segundos (con la app cerrada en una versión vieja, hasta 15 min)";
    } catch {
      b.textContent = "No se pudo enviar: prueba otra vez";
    } finally {
      setTimeout(() => { b.disabled = false; b.textContent = "Probar aviso"; }, 20000);
    }
  });
  return b;
}

/** Lo que hace falta en cada marca para que el ahorro de batería no corte los avisos. */
const GUIA_DE_MARCA = {
  xiaomi: {
    texto: "En Xiaomi, Redmi y POCO hacen falta dos cosas más: «Autoinicio» encendido para Jarvis y, en «Ahorro de batería», elegir «Sin restricciones».",
    botones: [["Autoinicio", "autoinicio"], ["Ahorro de batería", "bateria"]],
    si_no_abre: "No se pudo abrir esa pantalla directo: en los ajustes de Jarvis busca «Autoinicio» y «Ahorro de batería» › «Sin restricciones».",
  },
  samsung: {
    texto: "En Samsung: Ajustes › Batería › Límites de uso en segundo plano › «Apps que nunca se suspenden» › agrega Jarvis. Y en Ajustes › Apps › Jarvis › Batería, elige «Sin restricciones».",
    botones: [["Abrir Batería", "nunca"]],
    si_no_abre: "No se pudo abrir la pantalla de Batería directo: en los ajustes de Jarvis entra a «Batería» y elige «Sin restricciones».",
  },
  otra: {
    texto: "Si igual dejan de llegar: Ajustes › Apps › Jarvis › Batería › «Sin restricciones» (y, si tu teléfono lo tiene, «Inicio automático»).",
    botones: [],
  },
};

/** Fuera del APK: notificaciones Web Push (iPhone con la app de inicio, navegadores) y
    «Agregar a inicio» (push.js, agregar-inicio.js). Se esconde si no hay nada que ofrecer. */
function tarjetaDeEsteDispositivo() {
  const tarjeta = tarjetaBase({
    nombre: "Este dispositivo",
    descripcion: "Notificaciones de Jarvis aquí (chats de WhatsApp importantes, «Al día» y recordatorios) y Jarvis como app en tu pantalla de inicio.",
  });
  const bloque = bloqueDeNotificacionesWeb();
  tarjeta.appendChild(bloque);
  // El bloque decide si hay algo que ofrecer (lo sabe despues de preguntar al servidor).
  new MutationObserver(() => { tarjeta.hidden = bloque.hidden; }).observe(bloque, { attributes: true, attributeFilter: ["hidden"] });
  return tarjeta;
}

/** Notificaciones en este teléfono (solo dentro del APK; v6 o más nueva). */
function bloqueDeNotificaciones() {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono";
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const contacto = document.createElement("p");
  contacto.hidden = true;
  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  caja.append(texto, contacto, acciones);

  function boton(nombre, alTocar, clase = "") {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `boton-mini ${clase}`.trim();
    b.textContent = nombre;
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await alTocar(); } finally { b.disabled = false; refrescar(); }
    });
    acciones.appendChild(b);
  }

  async function refrescar() {
    acciones.innerHTML = "";
    if (!avisosNativos()) {
      texto.textContent = "Para recibir estos avisos como notificaciones en el teléfono, instala la última versión de la app (v6 o más nueva).";
      return;
    }
    let e = null;
    try { e = await estadoDeAvisos(); } catch { /* sin estado: como apagado */ }
    contactoDelTelefono().then((c) => { pintarContacto(c, contacto); contacto.hidden = false; })
      .catch(() => { contacto.hidden = true; });
    if (!e?.activo) {
      texto.textContent = "Notificaciones en este teléfono: apagadas. Al encenderlas, los chats y correos importantes te llegan como notificación.";
      boton("Activar notificaciones", async () => {
        try {
          await activar();
        } catch (error) {
          await avisar(error?.code === "SIN_PERMISO"
            ? "Jarvis no tiene permiso para mostrar notificaciones. Dáselo en Ajustes > Apps > Jarvis > Notificaciones."
            : "No se pudieron activar las notificaciones.");
        }
      });
      return;
    }
    // v15+: sin notificación fija. Revisa cada 15 min y pone alarmas para lo que tiene hora.
    const v15 = Boolean(e.marca);
    const partes = [v15
      ? `Notificaciones en este teléfono: encendidas, sin notificación fija. Recordatorios, reuniones y el «Al día» salen a su hora; ${e.alMomento
        ? "los chats y correos importantes, al momento."
        : "los chats y correos importantes, en la próxima revisión (cada 15 min; con el teléfono quieto puede tardar más, y llegan al tomarlo)."}`
      : `Notificaciones en este teléfono: encendidas (${e.conectado ? "conectadas ahora" : "reconectando"}).`];
    if (v15 && e.revisadoHaceMin >= 0) partes.push(`Última revisión: ${haceCuanto(e.revisadoHaceMin)}.`);
    if (v15 && e.alarmasExactas === false) {
      partes.push("Android no deja poner alarmas a la hora justa: los recordatorios pueden salir unos minutos tarde (Ajustes de la app › Alarmas y recordatorios).");
    }
    if (!e.permiso || e.notificacionesApp === false) {
      partes.push("Android tiene bloqueadas las notificaciones de Jarvis: toca «Ajustes de la app» › Notificaciones y actívalas.");
    } else if (e.canalJarvis === false) {
      partes.push("Está apagado el tipo «Resúmenes y recordatorios de Jarvis» (ahí llega el «Al día»): actívalo en «Ajustes de la app» › Notificaciones.");
    }
    if (!e.bateria) partes.push("Para que el teléfono no las frene, toca «Batería sin restricciones» y acepta.");
    else partes.push("Batería sin restricciones: lista.");
    const guia = GUIA_DE_MARCA[e.marca] || (v15 ? GUIA_DE_MARCA.otra : null);
    if (guia) partes.push(guia.texto);
    else partes.push("En Xiaomi, además, en «Ajustes de la app» activa «Autoinicio» y en Ahorro de batería elige «Sin restricciones».");
    texto.textContent = partes.join(" ");
    if (!e.bateria) boton("Batería sin restricciones", pedirBateria);
    for (const [nombre, que] of guia?.botones || []) {
      boton(nombre, async () => {
        const r = await abrirAjustesDeLaMarca(que);
        if (r?.pantalla === "app" && guia.si_no_abre) await avisar(guia.si_no_abre);
      });
    }
    boton("Ajustes de la app", abrirAjustes);
    acciones.appendChild(botonDeProbar());
    boton("Apagar notificaciones", desactivar, "peligro");
  }
  refrescar();
  // Al volver de los ajustes de Android, el estado puede haber cambiado.
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && caja.isConnected) refrescar(); });
  return caja;
}

async function formularioDeReglas() {
  const reglas = await (await fetch("/api/avisos/reglas")).json();
  const form = document.createElement("form");
  form.className = "integracion-reglas";
  form.innerHTML = `
    <label><span>¿De qué quieres que te avise?</span>
      <textarea name="reglas" rows="4" maxlength="2000"
        placeholder="Ej.: clientes que piden cotización o reclaman, pagos y transferencias, cualquier cosa de JH o de bancos. Nada de publicidad, newsletters ni saludos."></textarea></label>
    <label data-dedica hidden><span>¿A qué te dedicas?</span>
      <textarea name="dedica" rows="2" maxlength="300"
        placeholder="Ej.: gerente de ventas; llevo los clientes grandes y apruebo los descuentos."></textarea>
      <small class="integracion-casilla-ayuda">Para que Jarvis te aconseje según tu trabajo. También usa lo que le has pedido recordar.</small></label>
    <label class="casilla"><input type="checkbox" name="activo"> Avisarme</label>
    <label><span>Al tocar un aviso de un chat o un correo</span>
      <select name="al_tocar"><option value="voz">Abrir Jarvis escuchando</option>
        <option value="abrir">Abrir el chat o el correo</option></select></label>
    <label data-completos hidden><span>Si nadie contesta un correo importante, recordármelo</span>
      <select name="seguimiento_horas"><option value="0">No recordar</option><option value="2">A las 2 horas</option>
        <option value="4">A las 4 horas</option><option value="8">A las 8 horas</option>
        <option value="24">Al día siguiente</option></select>
      <small class="integracion-casilla-ayuda">Una sola vez por correo y dentro de tu horario laboral.</small></label>
    <label class="casilla" data-grabar hidden><input type="checkbox" name="grabar"> Grabar siempre mis reuniones de Meet</label>
    <small class="integracion-casilla-ayuda" data-grabar hidden>El bot de Jarvis entra solo a las reuniones de tu calendario que tengan Meet. Apagado, el aviso de 15 minutos te pregunta si grabar.</small>
    <div class="fuente-acciones"><button class="boton-mini" type="submit">Guardar</button>
      <span class="integracion-mensaje" role="status"></span></div>`;
  form.reglas.value = reglas.reglas || "";
  form.dedica.value = reglas.dedica || "";
  form.al_tocar.value = reglas.al_tocar;
  form.activo.checked = reglas.activo;
  form.seguimiento_horas.value = String(reglas.seguimiento_horas);
  form.querySelector("[data-completos]").hidden = form.querySelector("[data-dedica]").hidden = !reglas.completos;
  // "Grabar siempre" se guarda solo, al marcarlo (no espera al botón Guardar).
  const preferencias = await fetch("/api/reuniones/preferencias");
  const pref = preferencias.ok ? await preferencias.json() : null;
  if (pref?.disponible) {
    form.grabar.checked = pref.grabar_siempre;
    form.querySelectorAll("[data-grabar]").forEach((e) => { e.hidden = false; });
    form.grabar.addEventListener("change", () => fetch("/api/reuniones/preferencias", {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ grabar_siempre: form.grabar.checked }),
    }));
  }
  form.addEventListener("submit", async (evento) => {
    evento.preventDefault();
    const mensaje = form.querySelector(".integracion-mensaje");
    const r = await fetch("/api/avisos/reglas", {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ reglas: form.reglas.value, activo: form.activo.checked, al_tocar: form.al_tocar.value,
        ...(reglas.completos ? { seguimiento_horas: Number(form.seguimiento_horas.value), dedica: form.dedica.value } : {}) }),
    });
    const datos = await r.json();
    mensaje.textContent = r.ok ? "Guardado." : datos.error;
    mensaje.classList.toggle("mal", !r.ok);
  });
  return form;
}

const NOMBRES_DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];

function formularioDeHorario() {
  const form = document.createElement("form");
  form.className = "integracion-reglas";
  form.innerHTML = `
    <span class="fuente-destino">Horario laboral (para buscar huecos libres en tu calendario)</span>
    <div class="integracion-dias">${NOMBRES_DIAS.map((d, i) =>
      `<label class="casilla"><input type="checkbox" name="dia" value="${i + 1}"> ${d}</label>`).join("")}</div>
    <label><span>Entrada</span><input name="inicio" type="time" required></label>
    <label><span>Salida</span><input name="fin" type="time" required></label>
    <div class="fuente-acciones"><button class="boton-mini" type="submit">Guardar horario</button>
      <span class="integracion-mensaje" role="status"></span></div>`;
  fetch("/api/integraciones/outlook/horario").then((r) => r.json()).then((h) => {
    form.inicio.value = h.inicio;
    form.fin.value = h.fin;
    form.dataset.zona = h.zona;
    for (const casilla of form.querySelectorAll('input[name="dia"]')) {
      casilla.checked = h.dias.includes(Number(casilla.value));
    }
  });
  form.addEventListener("submit", async (evento) => {
    evento.preventDefault();
    const mensaje = form.querySelector(".integracion-mensaje");
    const dias = [...form.querySelectorAll('input[name="dia"]:checked')].map((c) => Number(c.value));
    const r = await fetch("/api/integraciones/outlook/horario", {
      method: "PUT", headers: { "content-type": "application/json" },
      body: JSON.stringify({ inicio: form.inicio.value, fin: form.fin.value, dias,
                             zona: form.dataset.zona || "America/Santo_Domingo" }),
    });
    const datos = await r.json();
    mensaje.textContent = r.ok ? "Guardado." : datos.error;
    mensaje.classList.toggle("mal", !r.ok);
  });
  return form;
}

/* Los nombres de la agenda del teléfono (web/agenda.js): cuántos hay, sincronizar desde la
   app de Android y borrarlos. Sin agenda, los chats usan el nombre que cada uno se puso. */
function bloqueDeAgenda() {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono";
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  caja.append(texto, acciones);

  async function refrescar() {
    let datos = { contactos: 0 };
    try { datos = await (await fetch("/api/apps/whatsapp/agenda")).json(); } catch (_) { /* queda en 0 */ }
    const cuando = datos.actualizado ? new Date(datos.actualizado * 1000).toLocaleString("es-DO", { dateStyle: "medium", timeStyle: "short" }) : "";
    texto.textContent = datos.contactos
      ? `Agenda del teléfono: ${datos.contactos} contactos (actualizada ${cuando}). Los chats usan esos nombres; los que no tienes guardados salen con «~».`
      : agendaNativa()
        ? "Los chats usan el nombre que cada contacto se puso en WhatsApp. Toca «Vincular contactos» para ver los nombres con que los tienes guardados en el teléfono."
        : enLaApp()
          ? "Esta versión de la app no puede leer los contactos del teléfono: instala la última (v5 o más nueva)."
          : "Los chats usan el nombre que cada contacto se puso en WhatsApp. Para usar los de tu teléfono, abre Jarvis desde la app de Android.";
    acciones.innerHTML = "";
    if (agendaNativa()) {
      const sincronizar = document.createElement("button");
      sincronizar.className = "boton-mini";
      sincronizar.textContent = datos.contactos ? "Actualizar contactos" : "Vincular contactos";
      sincronizar.addEventListener("click", async () => {
        sincronizar.disabled = true;
        sincronizar.textContent = "Leyendo los contactos…";
        try {
          const r = await sincronizarAgenda({ forzar: true });
          if (!r) await avisar("No se pudo leer la agenda. Revisa que Jarvis tenga permiso de Contactos.");
        } catch (error) {
          await avisar(error?.code === "SIN_PERMISO"
            ? "Jarvis no tiene permiso para leer tus contactos. Dáselo en Ajustes > Apps > Jarvis > Permisos > Contactos."
            : error?.code === "SIN_RESPUESTA" ? "El teléfono no respondió al leer la agenda. Cierra y abre Jarvis, y prueba otra vez."
            : error?.code === "VACIA" ? "El teléfono devolvió la agenda vacía. En Xiaomi: Ajustes > Apps > Administrar apps > Jarvis > Permisos de la app, y permite Contactos (y «Leer contactos» en Otros permisos, si aparece)."
              : "No se pudo leer la agenda.");
        }
        refrescar();
      });
      acciones.appendChild(sincronizar);
    }
    if (datos.contactos) {
      const borrar = document.createElement("button");
      borrar.className = "boton-mini peligro";
      borrar.textContent = "Desvincular contactos";
      borrar.addEventListener("click", async () => {
        if (!(await confirmar("¿Borrar de Jarvis los contactos de tu agenda? Los chats volverán a usar el nombre que cada uno se puso.", { si: "Borrar contactos", peligro: true }))) return;
        await fetch("/api/apps/whatsapp/agenda", { method: "DELETE" });
        olvidarAgenda();
        refrescar();
      });
      acciones.appendChild(borrar);
    }
  }
  refrescar();
  return caja;
}
