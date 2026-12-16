/* Instalar Jarvis en el reloj (Wear OS) desde Integraciones, sin Play Store ni computadora
   (solo en el APK v8 o más nuevo).

   El plugin nativo Reloj (movil/, reloj/RelojPlugin) hace por Wi-Fi lo mismo que
   `adb pair` + `adb install` desde una computadora: se empareja con el código de 6 números
   que muestra el reloj, instala la app que viene dentro del APK del teléfono, le da el
   micrófono y la abre con un código de vinculación de esta cuenta, así que el reloj queda
   listo con la cuenta de la persona sin escribir nada en él.

   Actualizar (APK v13+, plugin con `puedeActualizar`): Jarvis publica la última versión de
   la app del reloj (/api/reloj/version, backend/reloj_version.py) y el teléfono la baja y la
   instala por el mismo camino, sin APK nuevo del teléfono. Desde la 2.3 el reloj también se
   actualiza solo (Jarvis › «Actualizar» en el reloj). */
import { avisar } from "/dialogo.js";

function capacitor() {
  let C = window.Capacitor;
  try {
    if (window.top !== window && window.top.Capacitor) C = window.top.Capacitor;
  } catch { /* otro origen: el propio */ }
  return C;
}

export function relojNativo() {
  const C = capacitor();
  return C?.isNativePlatform?.() ? C.Plugins?.Reloj || null : null;
}

const PASOS_DEL_RELOJ = `
  <ol class="vinculo-pasos fuente-destino">
    <li><b>Modo desarrollador</b> (una sola vez): en el reloj, <b>Ajustes › Acerca del reloj › Información de software</b>
      y toca 5 veces <b>Versión de software</b> (Samsung). En Pixel Watch y otros: <b>Ajustes › Sistema › Acerca de</b>
      y toca 7 veces <b>Número de compilación</b>.</li>
    <li>En el reloj, <b>Ajustes › Opciones de desarrollador</b>: activa <b>Depuración ADB</b> y después
      <b>Depuración inalámbrica</b> (o <i>Depurar por Wi‑Fi</i>).</li>
    <li>Dentro de Depuración inalámbrica toca <b>Vincular nuevo dispositivo</b>. Deja esa pantalla abierta.</li>
    <li>Escribe aquí el <b>código de 6 números</b> que muestra el reloj y toca <b>Instalar</b>.</li>
  </ol>`;

const PASOS_ACTUALIZAR = `
  <ol class="vinculo-pasos fuente-destino">
    <li>En el reloj, <b>Ajustes › Opciones de desarrollador</b>: enciende <b>Depuración inalámbrica</b>
      (al instalar Jarvis quedó apagada para ahorrar batería).</li>
    <li>Toca <b>Actualizar</b> aquí. Si este teléfono nunca se emparejó con el reloj, entra en
      <b>Vincular nuevo dispositivo</b> en el reloj y escribe también el código de 6 números.</li>
  </ol>
  <p class="fuente-destino">Más fácil, si el reloj ya tiene la 2.3 o más nueva: abre Jarvis en el reloj y toca
    <b>Actualizar</b>.</p>`;

/**
 * El bloque «Instalar en el reloj» de la tarjeta Reloj y lentes. `alTerminar` repinta la
 * tarjeta (para que aparezca el reloj recién vinculado).
 */
export function bloqueDelReloj(enLaApp, alTerminar, { publicada = null, viejos = [] } = {}) {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono reloj";
  const titulo = document.createElement("p");
  titulo.className = "integracion-estado";
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const cuerpo = document.createElement("div");
  caja.append(titulo, texto, cuerpo);

  function pintar(estado, explicacion, ok = false, que = "Instalar en el reloj") {
    titulo.textContent = `${que}: ${estado}`;
    titulo.classList.toggle("ok", ok);
    texto.textContent = explicacion;
    cuerpo.innerHTML = "";
  }

  function boton(nombre, alTocar, clase = "") {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `boton-mini ${clase}`.trim();
    b.textContent = nombre;
    b.addEventListener("click", alTocar);
    return b;
  }

  // «Tu reloj tiene la 2.2, hay la 2.3»: uno o varios relojes viejos de esta persona.
  function queTiene() {
    if (!viejos.length || !publicada) return "";
    const uno = viejos[0];
    const tiene = viejos.length > 1 ? `Tus relojes tienen una versión anterior`
      : `Tu reloj «${uno.nombre}» tiene ${uno.version_nombre ? `la ${uno.version_nombre}` : "una versión anterior a la 2.3"}`;
    return `${tiene}; ya está la ${publicada.versionName}.${publicada.notas ? ` ${publicada.notas}` : ""}`;
  }

  async function inicio() {
    const reloj = relojNativo();
    if (!reloj && viejos.length) {
      pintar(`hay la ${publicada.versionName}`, `${queTiene()} Para actualizarlo abre Jarvis en el reloj y toca `
        + "«Actualizar» (desde la 2.3), o hazlo desde la app de Jarvis de tu teléfono Android (Integraciones › Reloj y lentes).", false, "Actualizar el reloj");
      return;
    }
    if (!reloj) {
      pintar("desde el teléfono", enLaApp
        ? "Para instalar Jarvis en tu reloj desde aquí, instala la última versión de la app de Jarvis (v8 o más nueva)."
        : "Abre Jarvis en la app de tu teléfono Android: desde ahí se instala la app del reloj con un toque. En iPhone no se puede: el reloj es Wear OS.");
      return;
    }
    let e = null;
    try { e = await reloj.estado(); } catch { /* sin respuesta */ }
    if (!e?.soportado) {
      pintar("no disponible", "Hace falta Android 10 o más nuevo en este teléfono.");
      return;
    }
    const acciones = document.createElement("div");
    acciones.className = "fuente-acciones";
    if (viejos.length && e.puedeActualizar) {
      pintar(`hay la ${publicada.versionName}`, `${queTiene()} Actualízalo por Wi‑Fi desde aquí, o en el reloj: `
        + "abre Jarvis y toca «Actualizar» (desde la 2.3).", false, "Actualizar el reloj");
      acciones.appendChild(boton("Actualizar reloj", () => formulario(e, true)));
      acciones.appendChild(boton("Instalar en otro reloj", () => formulario(e)));
      cuerpo.appendChild(acciones);
      return;
    }
    if (viejos.length) {
      // APK del teléfono v12 o anterior: solo instala la versión que trae dentro.
      pintar(`hay la ${publicada.versionName}`, `${queTiene()} Para actualizarlo desde aquí, instala una sola vez la `
        + "app de Jarvis del teléfono v13 o más nueva: desde esa, el reloj se actualiza sin bajar otra app del teléfono.", false, "Actualizar el reloj");
      acciones.appendChild(boton("Instalar en el reloj", () => formulario(e)));
      cuerpo.appendChild(acciones);
      return;
    }
    const ultima = e.puedeActualizar && publicada ? publicada.versionName : e.version;
    pintar("listo para instalar", `Instala Jarvis${ultima ? ` v${ultima}` : ""} en tu reloj Wear OS (Galaxy Watch 4 o más `
      + "nuevo, Pixel Watch…) por Wi‑Fi y queda vinculado con tu cuenta. El teléfono y el reloj tienen que estar en el mismo Wi‑Fi.");
    acciones.appendChild(boton("Instalar en el reloj", () => formulario(e)));
    cuerpo.appendChild(acciones);
  }

  function formulario(e, actualizar = false) {
    pintar("paso a paso", e.wifi === false
      ? "⚠️ Este teléfono no está en Wi‑Fi. Conéctalo al mismo Wi‑Fi que el reloj."
      : "Hazlo con el reloj en la mano (mejor si está cargando).", false, actualizar ? "Actualizar el reloj" : undefined);
    const form = document.createElement("form");
    form.className = "vinculo";
    form.innerHTML = `${actualizar ? PASOS_ACTUALIZAR : PASOS_DEL_RELOJ}
      <label class="fuente-destino">Código del reloj
        <input name="codigo" inputmode="numeric" autocomplete="off" maxlength="7" placeholder="123456"
          style="font: 600 22px ui-monospace, monospace; letter-spacing: 3px; width: 9em">
      </label>
      <details class="fuente-destino">
        <summary>¿No lo encuentra? Escribir la dirección</summary>
        <p>En la pantalla del código, el reloj muestra una dirección (IP y puerto). La de afuera, en
          «Depuración inalámbrica», es otra con otro puerto.</p>
        <label>Dirección para vincular <input name="emparejar" placeholder="192.168.1.50:37123" autocomplete="off"></label>
        <label>Dirección de la depuración <input name="conectar" placeholder="192.168.1.50:41255" autocomplete="off"></label>
      </details>
      ${actualizar ? "" : `<p class="fuente-destino">¿Ya lo emparejaste antes desde este teléfono? Deja el código vacío: con la
        depuración inalámbrica encendida en el reloj basta.</p>`}
      <div class="fuente-acciones">
        <button type="submit" class="boton-mini">${actualizar ? "Actualizar" : "Instalar"}</button>
        <button type="button" class="boton-mini reloj-cancelar">Cancelar</button>
      </div>`;
    form.querySelector(".reloj-cancelar").addEventListener("click", inicio);
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const datos = new FormData(form);
      instalar({
        codigo: String(datos.get("codigo") || "").replace(/\D/g, ""),
        emparejar: String(datos.get("emparejar") || "").trim(),
        conectar: String(datos.get("conectar") || "").trim(),
        actualizar,
      });
    });
    cuerpo.appendChild(form);
    if (!actualizar) form.querySelector("input[name=codigo]").focus();
  }

  async function instalar({ codigo, emparejar, conectar, actualizar = false }) {
    const reloj = relojNativo();
    if (codigo && codigo.length !== 6) {
      await avisar("El código del reloj tiene 6 números.");
      return;
    }
    pintar(actualizar ? "actualizando…" : "instalando…", actualizar ? "Preparando…" : "Pidiendo el código de tu cuenta…",
      false, actualizar ? "Actualizar el reloj" : undefined);
    const progreso = document.createElement("p");
    progreso.className = "integracion-mensaje";
    progreso.setAttribute("role", "status");
    cuerpo.appendChild(progreso);
    let escucha = null;
    try {
      // El código de vinculación de esta cuenta: la app del reloj lo canjea sola al abrirse.
      // Al actualizar no: el reloj sigue vinculado (la app conserva su acceso).
      let vinculo = "";
      if (!actualizar) try {
        const r = await fetch("/api/dispositivos/codigo", {
          method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ tipo: "reloj" }),
        });
        if (r.ok) vinculo = (await r.json()).codigo || "";
      } catch { /* se instala igual; se vincula a mano */ }
      escucha = await reloj.addListener("progreso", (p) => {
        texto.textContent = p.texto || "";
      });
      const r = await reloj.instalar({
        codigo: codigo || undefined,
        emparejar: emparejar || undefined,
        conectar: conectar || undefined,
        vinculo: vinculo || undefined,
        // APK v13+: baja de Jarvis la versión más nueva del reloj (el v12 ignora esto).
        base: location.origin,
        actualizar,
      });
      if (actualizar) {
        pintar("listo", r.yaEstaba
          ? `El ${r.modelo} ya tenía Jarvis${r.version ? ` v${r.version}` : ""}. No hacía falta actualizar.`
          : r.reinstalada
            ? `Jarvis${r.version ? ` v${r.version}` : ""} quedó en el ${r.modelo}, pero hubo que reinstalarlo (tenía otra firma): `
              + "vincúlalo otra vez con «Vincular reloj» aquí arriba."
            : `Listo: el ${r.modelo} tiene Jarvis${r.version ? ` v${r.version}` : ""} y sigue con tu cuenta. `
              + "La depuración del reloj quedó apagada. Desde ahora el reloj también se puede actualizar solo.", true,
          "Actualizar el reloj");
        const acciones = document.createElement("div");
        acciones.className = "fuente-acciones";
        acciones.appendChild(boton("Listo", () => alTerminar?.()));
        cuerpo.appendChild(acciones);
        return;
      }
      pintar("listo", r.vinculado
        ? `Jarvis${r.version ? ` v${r.version}` : ""} quedó instalado en el ${r.modelo} y se abrió con tu cuenta. `
          + "Ya puedes hablarle. La depuración del reloj quedó apagada; el modo desarrollador lo puedes dejar."
        : `Jarvis quedó instalado en el ${r.modelo}. Falta vincularlo: toca «Vincular reloj» aquí arriba y escribe `
          + "el código en el reloj (Jarvis › Código).", true);
      const acciones = document.createElement("div");
      acciones.className = "fuente-acciones";
      acciones.appendChild(boton("Listo", () => alTerminar?.()));
      cuerpo.appendChild(acciones);
      // Que aparezca el reloj vinculado en la lista.
      if (r.vinculado) setTimeout(() => { if (caja.isConnected) alTerminar?.(); }, 6000);
    } catch (error) {
      pintar("no se pudo", error?.message || "No se pudo instalar en el reloj.", false,
        actualizar ? "Actualizar el reloj" : undefined);
      const acciones = document.createElement("div");
      acciones.className = "fuente-acciones";
      acciones.appendChild(boton("Intentar otra vez", () => formulario({}, actualizar)));
      acciones.appendChild(boton("Cancelar", inicio));
      cuerpo.appendChild(acciones);
    } finally {
      escucha?.remove?.();
    }
  }

  inicio();
  return caja;
}
