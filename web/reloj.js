/* Instalar Jarvis en el reloj (Wear OS) desde Integraciones, sin Play Store ni computadora
   (solo en el APK v8 o más nuevo).

   El plugin nativo Reloj (movil/, reloj/RelojPlugin) hace por Wi-Fi lo mismo que
   `adb pair` + `adb install` desde una computadora: se empareja con el código de 6 números
   que muestra el reloj, instala la app que viene dentro del APK del teléfono, le da el
   micrófono y la abre con un código de vinculación de esta cuenta, así que el reloj queda
   listo con la cuenta de la persona sin escribir nada en él. */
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

/**
 * El bloque «Instalar en el reloj» de la tarjeta Reloj y lentes. `alTerminar` repinta la
 * tarjeta (para que aparezca el reloj recién vinculado).
 */
export function bloqueDelReloj(enLaApp, alTerminar) {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono reloj";
  const titulo = document.createElement("p");
  titulo.className = "integracion-estado";
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const cuerpo = document.createElement("div");
  caja.append(titulo, texto, cuerpo);

  function pintar(estado, explicacion, ok = false) {
    titulo.textContent = `Instalar en el reloj: ${estado}`;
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

  async function inicio() {
    const reloj = relojNativo();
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
    pintar("listo para instalar", `Instala Jarvis${e.version ? ` v${e.version}` : ""} en tu reloj Wear OS (Galaxy Watch 4 o más `
      + "nuevo, Pixel Watch…) por Wi‑Fi y queda vinculado con tu cuenta. El teléfono y el reloj tienen que estar en el mismo Wi‑Fi.");
    const acciones = document.createElement("div");
    acciones.className = "fuente-acciones";
    acciones.appendChild(boton("Instalar en el reloj", () => formulario(e)));
    cuerpo.appendChild(acciones);
  }

  function formulario(e) {
    pintar("paso a paso", e.wifi === false
      ? "⚠️ Este teléfono no está en Wi‑Fi. Conéctalo al mismo Wi‑Fi que el reloj."
      : "Hazlo con el reloj en la mano (mejor si está cargando).");
    const form = document.createElement("form");
    form.className = "vinculo";
    form.innerHTML = `${PASOS_DEL_RELOJ}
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
      <p class="fuente-destino">¿Ya lo emparejaste antes desde este teléfono? Deja el código vacío: con la
        depuración inalámbrica encendida en el reloj basta.</p>
      <div class="fuente-acciones">
        <button type="submit" class="boton-mini">Instalar</button>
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
      });
    });
    cuerpo.appendChild(form);
    form.querySelector("input[name=codigo]").focus();
  }

  async function instalar({ codigo, emparejar, conectar }) {
    const reloj = relojNativo();
    if (codigo && codigo.length !== 6) {
      await avisar("El código del reloj tiene 6 números.");
      return;
    }
    pintar("instalando…", "Pidiendo el código de tu cuenta…");
    const progreso = document.createElement("p");
    progreso.className = "integracion-mensaje";
    progreso.setAttribute("role", "status");
    cuerpo.appendChild(progreso);
    let escucha = null;
    try {
      // El código de vinculación de esta cuenta: la app del reloj lo canjea sola al abrirse.
      let vinculo = "";
      try {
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
      });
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
      pintar("no se pudo", error?.message || "No se pudo instalar en el reloj.");
      const acciones = document.createElement("div");
      acciones.className = "fuente-acciones";
      acciones.appendChild(boton("Intentar otra vez", () => formulario({})));
      acciones.appendChild(boton("Cancelar", inicio));
      cuerpo.appendChild(acciones);
    } finally {
      escucha?.remove?.();
    }
  }

  inicio();
  return caja;
}
