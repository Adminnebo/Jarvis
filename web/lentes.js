/* Los lentes Ray-Ban Meta dentro de la app de Jarvis (solo en el APK v7 o más nuevo).

   El plugin nativo Lentes (movil/, lentes/LentesPlugin) hace lo que hacía la app aparte
   Jarvis Lentes: conectar los lentes con Meta AI y llevar la voz en vivo por ellos (su
   micrófono y sus parlantes, y su cámara cuando Jarvis pide una foto). La voz entra a
   /api/voz/vivo con la sesión de la app, así que es la cuenta de la persona.

   Aquí: los pasos de «Conectar lentes» en Integraciones y una sesión con la misma forma
   que la de voz.js, para que «Voz en vivo» hable por los lentes cuando están conectados. */
import { avisar, confirmar } from "/dialogo.js";

// Como en agenda.js: Capacitor solo atiende los plugins que pide el marco principal.
function capacitor() {
  let C = window.Capacitor;
  try {
    if (window.top !== window && window.top.Capacitor) C = window.top.Capacitor;
  } catch { /* otro origen: el propio */ }
  return C;
}

export function lentesNativos() {
  const C = capacitor();
  return C?.isNativePlatform?.() ? C.Plugins?.Lentes || null : null;
}

/** El estado de los lentes en este teléfono, o null fuera de la app (o en una vieja). */
export async function estadoDeLentes(opciones = {}) {
  const lentes = lentesNativos();
  if (!lentes) return null;
  try {
    return await lentes.estado(opciones);
  } catch {
    return null;
  }
}

/** Si «Voz en vivo» debe ir por los lentes: conectados con Meta AI en este teléfono. */
export async function vozPorLentes() {
  const e = await estadoDeLentes({ rapido: true });
  return !!(e?.soportado && e.permisos && e.registro === "registrado");
}

/**
 * Una conversación por los lentes, con los mismos avisos que crearSesionDeVoz (voz.js).
 * Jarvis guarda solo lo dicho en el historial (`guardaSola`): la página no lo repite.
 */
export function crearSesionDeLentes(eventos) {
  const lentes = lentesNativos();
  let escucha = null;
  let cerrada = false;
  let parcial = "";   // lo que Jarvis va diciendo en este turno
  let porDonde = "";  // «Por los lentes» o «Por el teléfono», para el estado

  function terminarTurno(texto) {
    if (!parcial && texto) eventos.onRespuestaParcial?.(texto);
    eventos.onRespuestaCompleta?.(texto || parcial);
    parcial = "";
  }

  function alEvento(e) {
    if (cerrada) return;
    switch (e.tipo) {
      case "estado":
        if (/^Escuchando/.test(e.texto)) eventos.onEstado?.("escuchando", porDonde || e.texto);
        else eventos.onEstado?.("conectando", e.texto);
        break;
      case "destino":
        porDonde = e.lentes ? "Por los lentes. Habla cuando quieras." : "Sin lentes cerca: por el teléfono. Habla cuando quieras.";
        break;
      case "dicho":
        if (e.quien === "tu") {
          if (e.final && e.texto) eventos.onUsuario?.(e.texto);
        } else if (e.final) {
          terminarTurno(e.texto);
        } else if (e.texto) {
          parcial += e.texto;
          eventos.onRespuestaParcial?.(e.texto);
        }
        break;
      case "finTurno":
        if (parcial) terminarTurno(parcial);
        break;
      case "adjuntos":
        if (Array.isArray(e.lista) && e.lista.length) eventos.onAdjuntos?.(e.lista);
        break;
      case "foto":
        if (e.jpeg) eventos.onFoto?.(`data:image/jpeg;base64,${e.jpeg}`, e.telefono);
        break;
      case "fallo":
        eventos.onError?.(e.texto);
        break;
      case "fin":
        cerrada = true;
        escucha?.remove?.();
        eventos.onCierre?.();
        break;
      default:
        break;   // notas de diagnóstico: van al log del teléfono
    }
  }

  return {
    guardaSola: true,
    porLentes: true,
    async conectar() {
      escucha = await lentes.addListener("voz", alEvento);
      try {
        await lentes.iniciar({ base: location.origin });
      } catch (error) {
        escucha?.remove?.();
        throw error;
      }
      return { modelo: "Lentes" };
    },
    cerrar() {
      if (cerrada) return;
      cerrada = true;
      lentes.terminar().catch(() => {});
      escucha?.remove?.();
    },
  };
}

// --- «Conectar lentes» en Integraciones ---

const MODO_DESARROLLADOR = "En Meta AI: Ajustes › Información de la app, toca 5 veces el número de versión "
  + "y activa «Modo desarrollador». Sin eso Jarvis no puede usar la cámara de los lentes.";

/**
 * El bloque de los lentes dentro de la tarjeta «Reloj y lentes». Fuera de la app explica
 * dónde se hace; dentro, va paso por paso hasta dejarlos conectados.
 */
export function bloqueDeLentes(enLaApp) {
  const caja = document.createElement("div");
  caja.className = "agenda-telefono lentes";
  const titulo = document.createElement("p");
  titulo.className = "integracion-estado";
  const texto = document.createElement("p");
  texto.className = "fuente-destino";
  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  caja.append(titulo, texto, acciones);

  function boton(nombre, alTocar, clase = "") {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `boton-mini ${clase}`.trim();
    b.textContent = nombre;
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        await alTocar();
      } catch (error) {
        await avisar(error?.message || "No se pudo.");
      } finally {
        b.disabled = false;
        refrescar();
      }
    });
    acciones.appendChild(b);
  }

  function pintar(estado, explicacion, ok = false) {
    titulo.textContent = `Lentes: ${estado}`;
    titulo.classList.toggle("ok", ok);
    texto.textContent = explicacion;
    acciones.innerHTML = "";
  }

  async function refrescar() {
    const lentes = lentesNativos();
    if (!lentes) {
      pintar("se conectan desde el teléfono", enLaApp
        ? "Para conectar tus lentes Ray-Ban Meta, instala la última versión de la app de Jarvis (v7 o más nueva)."
        : "Abre Jarvis en la app de tu teléfono Android y toca «Conectar lentes» aquí mismo, en Integraciones. En iPhone no hay app de Jarvis: los lentes se conectan desde un Android.");
      return;
    }
    pintar("revisando…", "");
    const e = await estadoDeLentes();
    if (!e) {
      pintar("sin respuesta", "La app no contestó. Cierra Jarvis y ábrelo otra vez.");
      return;
    }
    if (!e.soportado) {
      pintar("no disponibles", "Los lentes necesitan Android 12 o más nuevo en este teléfono.");
      return;
    }
    if (!e.permisos) {
      pintar("paso 1 de 3", "Jarvis necesita el micrófono y «Dispositivos cercanos» para oírte y hablarte por los lentes. "
        + "La cámara del teléfono es opcional (fotos cuando no tienes los lentes).");
      boton("Dar permisos", () => lentes.pedirPermisos());
      return;
    }
    if (!e.metaAi) {
      pintar("falta Meta AI", "Instala la app Meta AI y empareja tus lentes en ella. Después vuelve aquí.");
      boton("Instalar Meta AI", () => lentes.instalarMetaAi());
      return;
    }
    if (e.registro === "conectando") {
      pintar("conectando…", "Termina en Meta AI y vuelve a Jarvis.");
      boton("Revisar otra vez", async () => {});
      return;
    }
    if (e.registro !== "registrado") {
      pintar("paso 2 de 3", "Se abre Meta AI: acepta que Jarvis use tus lentes y vuelve sola a Jarvis. "
        + "Los lentes tienen que estar emparejados en Meta AI.");
      boton("Conectar lentes", () => lentes.conectar());
      return;
    }
    if (e.camaraLentes === false) {
      pintar("paso 3 de 3", `Falta que Meta AI le dé a Jarvis la cámara de los lentes, para las fotos. ${MODO_DESARROLLADOR}`);
      boton("Dar permiso de cámara", async () => {
        const r = await lentes.permisoCamara();
        if (!r?.concedido) await avisar(`Meta AI no dio el permiso. ${MODO_DESARROLLADOR}`);
      });
      boton("Desconectar", () => lentes.desconectar(), "peligro");
      return;
    }
    const cerca = Array.isArray(e.lentesCerca) && e.lentesCerca.length
      ? `Conectados ahora: ${e.lentesCerca.join(", ")}.`
      : "Ahora no están cerca: enciéndelos y revisa que el Bluetooth del teléfono tenga «Llamadas» activado para los lentes.";
    pintar("conectados", `Toca «Voz en vivo» en Jarvis y habla: te escucha y te contesta por los lentes, `
      + `y les toma una foto cuando le pides que mire algo. ${cerca}`, true);
    boton("Revisar", async () => {});
    boton("Desconectar lentes", async () => {
      if (!(await confirmar("¿Desconectar los lentes de Jarvis? Para volver a usarlos hay que conectarlos otra vez.", { si: "Desconectar", peligro: true }))) return;
      await lentes.desconectar();
    }, "peligro");
  }

  refrescar();
  // Al volver de Meta AI o de los ajustes de Android, el estado puede haber cambiado.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && caja.isConnected) refrescar();
  });
  return caja;
}
