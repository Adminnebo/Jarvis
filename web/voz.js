/* Modo voz en vivo (OpenAI Realtime sobre WebRTC).

   El audio va directo del microfono a OpenAI y vuelve como audio, sin pasar
   por nuestro servidor. Lo unico que pedimos al backend es la credencial
   efimera y la ejecucion de las herramientas locales.

   Las herramientas de Supabase no aparecen aqui: OpenAI las resuelve contra
   el MCP en sus propios servidores. */

/* Puerta local de microfono.

   El detector de OpenAI solo mide energia: un portazo la supera igual que una
   voz, y `interrupt_response` es todo o nada. Subir el umbral no distingue —
   solo obliga a gritar.

   Asi que filtramos aqui, antes de que el audio salga de la maquina. Mientras
   Jarvis habla el microfono queda cerrado y solo se abre si el nivel se
   mantiene alto durante varios ciclos seguidos: un golpe o una tos duran un
   instante, una persona hablando no. Cuando Jarvis calla, el microfono queda
   siempre abierto para no perder ni una silaba. */

function crearPuerta(flujo, pista, ajustes, alMedir, alCambiar) {
  const umbral = ajustes?.umbral ?? 0.045;
  const sostenido = ajustes?.sostenido_ms ?? 220;

  const contexto = new (window.AudioContext || window.webkitAudioContext)();
  contexto.resume?.().catch(() => {});   // iOS lo crea suspendido despues de un await: sin esto el nivel daba 0
  const analizador = contexto.createAnalyser();
  analizador.fftSize = 512;
  contexto.createMediaStreamSource(flujo).connect(analizador);

  const muestras = new Float32Array(analizador.fftSize);
  let jarvisHablando = false;
  let vozDesde = 0;
  let cerradoDesde = 0;

  // Solo para la traza: cuando cambia, y por que.
  let abierto = true;
  function avisarCambio(motivo) {
    if (!pista || pista.enabled === abierto) return;
    abierto = pista.enabled;
    alCambiar?.(abierto, motivo);
  }

  // Si algo va mal y nadie avisa de que Jarvis termino, el microfono se
  // quedaria cerrado para siempre y pareceria que dejo de oir. Pasado este
  // tiempo se reabre por las malas.
  const MAXIMO_CERRADO = 25000;

  function volumen() {
    analizador.getFloatTimeDomainData(muestras);
    let suma = 0;
    for (const valor of muestras) suma += valor * valor;
    return Math.sqrt(suma / muestras.length);
  }

  const reloj = setInterval(() => {
    if (!pista) return;

    const nivel = volumen();
    // El medidor sirve para calibrar: se ve si el ruido de fondo roza el
    // umbral y hay que subirlo, o si tu voz no llega y hay que bajarlo.
    alMedir?.(nivel, umbral, pista.enabled);

    if (!jarvisHablando) {
      pista.enabled = true;
      vozDesde = 0;
      cerradoDesde = 0;
      return;
    }

    // Red de seguridad: nunca dejar el microfono cerrado indefinidamente.
    if (cerradoDesde && performance.now() - cerradoDesde > MAXIMO_CERRADO) {
      jarvisHablando = false;
      pista.enabled = true;
      vozDesde = 0;
      cerradoDesde = 0;
      return;
    }

    if (nivel >= umbral) {
      if (!vozDesde) vozDesde = performance.now();
      // Sostenido el tiempo suficiente: es alguien hablando, dejalo pasar.
      if (performance.now() - vozDesde >= sostenido) pista.enabled = true;
    } else {
      vozDesde = 0;
      pista.enabled = false;
    }
    avisarCambio("voz encima de Jarvis");
  }, 40);

  return {
    jarvisEmpiezaAHablar() {
      // Solo actua en el cambio de estado. Antes se llamaba en cada fragmento
      // de voz —varias veces por segundo— y cada llamada reiniciaba el
      // contador, asi que nunca se acumulaban los milisegundos necesarios
      // para interrumpirlo.
      if (jarvisHablando) return;
      jarvisHablando = true;
      vozDesde = 0;
      cerradoDesde = performance.now();
      pista.enabled = false;
      avisarCambio("Jarvis habla");
    },
    jarvisTermina(motivo = "Jarvis termina") {
      jarvisHablando = false;
      vozDesde = 0;
      cerradoDesde = 0;
      if (pista) pista.enabled = true;
      avisarCambio(motivo);
    },
    cerrar() {
      clearInterval(reloj);
      contexto.close().catch(() => {});
    },
  };
}


/* Espera a tener los candidatos ICE que OpenAI necesita.

   OpenAI contesta en ice-lite y solo le sirve un candidato alcanzable desde
   fuera: el srflx que da el STUN. Llega a las pocas decenas de milisegundos,
   pero Chrome no declara el gathering "complete" hasta que la conexion ya esta
   hecha, asi que esperar a eso agotaba siempre el tope: tres segundos de
   silencio en cada arranque. Ahora se sigue en cuanto hay uno, con un margen
   corto para que entre el de la otra interfaz si la hay.

   Hay que crearla ANTES de setLocalDescription: los candidatos empiezan a
   llegar ahi y uno perdido volveria a costar el tope entero. */
function esperarCandidatos(conexion, tope = 3000, margen = 150) {
  if (conexion.iceGatheringState === "complete") return Promise.resolve();

  return new Promise((listo) => {
    let reloj = setTimeout(terminar, tope);

    function terminar() {
      conexion.removeEventListener("icegatheringstatechange", alCambiar);
      conexion.removeEventListener("icecandidate", alCandidato);
      clearTimeout(reloj);
      listo();
    }
    function alCambiar() {
      if (conexion.iceGatheringState === "complete") terminar();
    }
    function alCandidato(evento) {
      if (!evento.candidate) return terminar();   // fin de candidatos
      if (evento.candidate.type === "srflx" || evento.candidate.type === "relay") {
        clearTimeout(reloj);
        reloj = setTimeout(terminar, margen);
      }
    }
    conexion.addEventListener("icegatheringstatechange", alCambiar);
    conexion.addEventListener("icecandidate", alCandidato);
  });
}


/* `opciones` es para usarla fuera de la app de Jarvis (el widget de los paneles de
   JH): `base` es el origen de Jarvis, `cabeceras()` las que van en cada llamada
   (el token del panel) y `consulta` lo que se agrega al negociar (panel y contexto).
   Sin opciones todo va como siempre: rutas relativas y la cookie. */
/* «Apágate», «Jarvis, apaga la voz por favor»: la frase entera, no «apaga el bot» ni «¿se apaga solo?». El modelo tambien
   tiene su herramienta (apagar_voz) para otras maneras de decirlo; esto es para que nunca dependa de el. */
export function pideApagarse(texto) {
  const t = String(texto || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z ]+/g, " ").replace(/\s+/g, " ").trim();
  return /^(ok |okay |bueno |listo |gracias |eso es todo |ya |oye |jarvis |por favor )*(puedes )?(apagate|apagarte|desconectate|apaga (la|tu) voz( en vivo)?|apaga (el|tu) microfono)( ya| ahora| por favor| gracias| jarvis)*$/.test(t);
}

export function crearSesionDeVoz(eventos, opciones = {}) {
  const base = opciones.base || "";
  function api(ruta, init = {}) {
    const cabeceras = { ...(opciones.cabeceras ? opciones.cabeceras() : {}), ...(init.headers || {}) };
    return fetch(base + ruta, { ...init, headers: cabeceras });
  }
  let conexion = null;
  let canal = null;
  let pista = null;
  let audio = null;
  let puerta = null;
  let cerrada = false;

  /* Modo reunion (opciones.reunion() devuelve true): Jarvis oye toda la conversacion de la sala, pero solo
     contesta cuando lo llaman por su nombre. El detector de turnos deja de pedir respuesta solo
     (create_response: false) y aqui, al llegar la transcripcion, se pide si dice «Jarvis». Lo que se dijo sin
     llamarlo queda en la conversacion: lo usa cuando le piden algo («agrega lo que dijeron»). Lo escrito y las
     herramientas piden su respuesta como siempre. */
  let turnoDelServidor = null;
  const enReunion = () => { try { return !!opciones.reunion?.(); } catch { return false; } };
  function aplicarReunion() {
    if (!turnoDelServidor || !canal || canal.readyState !== "open") return;
    const quiere = !enReunion();
    if ((turnoDelServidor.create_response !== false) === quiere) return;
    paso("modo reunion", quiere ? "no" : "si");
    enviar({ type: "session.update", session: { type: "realtime",
      audio: { input: { turn_detection: { ...turnoDelServidor, create_response: quiere } } } } });
  }
  const LLAMADO = /\b(j|y|ch|h|ll)ar(v|b)is?\b/;
  // Despues de llamarlo, la charla sigue sin repetir su nombre un rato (cada respuesta lo alarga).
  const SIGUE_LA_CHARLA_MS = 40000;
  let charlaHasta = 0;
  const loLlaman = (t) => LLAMADO.test(String(t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase());

  function avisar(nombre, ...argumentos) {
    return eventos[nombre]?.(...argumentos);
  }

  /* Traza para diagnosticar. El audio va directo a OpenAI, asi que el
     servidor no ve cuando se detecto voz, cuando se corto una respuesta ni
     por que un turno quedo sin contestar. Aqui se anota lo que pasa por
     dentro y se manda al log cada pocos segundos. No cambia nada de la
     conversacion. */
  const traza = [];
  const trazaDesde = performance.now();

  function paso(e, d = "") {
    traza.push({ t: (performance.now() - trazaDesde) / 1000, e, d: String(d ?? "") });
    if (traza.length > 200) traza.shift();
  }

  function mandarTraza(alCerrar = false) {
    if (!traza.length) return;
    api("/api/voz/traza", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pasos: traza.splice(0) }),
      keepalive: alCerrar && !base,   // con otro origen hay preflight y keepalive no siempre lo admite
    }).catch(() => {});   // diagnosticar nunca debe estorbar la conversacion
  }

  const relojTraza = setInterval(mandarTraza, 5000);

  const PASOS = {
    "input_audio_buffer.speech_started": "habla empieza",
    "input_audio_buffer.speech_stopped": "habla termina",
    "response.created": "respuesta creada",
    "output_audio_buffer.started": "audio empieza",
    "output_audio_buffer.stopped": "audio termina",
    "output_audio_buffer.cleared": "audio cortado",
  };

  function trazar(evento) {
    if (PASOS[evento.type]) return paso(PASOS[evento.type]);
    if (evento.type === "error") return paso("error", evento.error?.message);
    if (evento.type !== "response.done") return;
    // Como acabo y que traia: es lo que dice si Jarvis contesto, si lo
    // cortaron o si no dijo nada.
    const respuesta = evento.response || {};
    const motivo = respuesta.status_details?.reason || respuesta.status_details?.type;
    const partes = (respuesta.output || []).map((item) => {
      if (item.type === "function_call") return `llama ${item.name}`;
      const dicho = (item.content || []).map((c) => c.transcript || c.text || "").join(" ").trim();
      return dicho ? `dice ${dicho.length} letras` : `${item.type} vacio`;
    });
    paso("respuesta fin",
         `${respuesta.status || "?"}${motivo ? ": " + motivo : ""} · ${partes.join(", ") || "sin nada"}`);
  }

  function enviar(mensaje) {
    if (canal?.readyState === "open") canal.send(JSON.stringify(mensaje));
  }

  /* Una sola respuesta puede estar viva a la vez. Pedir otra antes de que
     termine devuelve "Conversation already has an active response in
     progress" y el turno se pierde.

     Pasaba siempre que Jarvis usaba una herramienta: el aviso de que la
     herramienta acabo llega ANTES de que la respuesta se cierre, y con dos
     herramientas en el mismo turno se pedia dos veces. Aqui se anota que hace
     falta una respuesta y se lanza cuando de verdad se puede. */

  let respuestaActiva = false;
  let herramientasEnCurso = 0;
  let respuestaPendiente = false;
  let respuestaPedida = 0;       // entre pedirla y que OpenAI diga que empezo hay un hueco: no es silencio

  function pedirRespuesta() {
    if (apagando) return;
    respuestaPendiente = true;
    intentarResponder();
  }

  function intentarResponder() {
    if (!respuestaPendiente || respuestaActiva || herramientasEnCurso > 0) return;
    respuestaPendiente = false;
    paso("pide respuesta");
    respuestaPedida = performance.now();
    enviar({ type: "response.create" });
  }

  async function conectar() {
    avisar("onEstado", "conectando", "Conectando...");

    // El microfono se pide PRIMERO, dentro del gesto del click. Safari exige que
    // getUserMedia corra con la activacion del usuario fresca; si antes hay un
    // await (como el del token) la pierde y lo rechaza con "The request is not
    // allowed by the user agent or the platform in the current context". Por eso
    // va antes del fetch, aunque asi se pida el permiso aunque la sesion falle.
    // El navegador limpia el audio antes de enviarlo; OpenAI vuelve a filtrarlo
    // con noise_reduction. Las dos capas suman en un sitio ruidoso.
    const microfono = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });

    let datos;
    try {
      const respuesta = await api("/api/voz/config");
      datos = await respuesta.json();
      if (!respuesta.ok) throw new Error(datos.error || "No pude abrir la sesion de voz");
    } catch (error) {
      // Sin sesion no vamos a usar el microfono: se suelta para que el navegador
      // apague el indicador de grabacion.
      microfono.getTracks().forEach((t) => t.stop());
      throw error;
    }
    modeloEnUso = datos.modelo;

    pista = microfono.getAudioTracks()[0];
    puerta = crearPuerta(microfono, pista, datos.puerta,
                         (nivel, umbral, abierto) =>
                           avisar("onNivel", nivel, umbral, abierto),
                         (abierto, motivo) =>
                           paso(abierto ? "micro abre" : "micro cierra", motivo));

    // OpenAI contesta en modo ice-lite: no hace chequeos de conectividad por
    // su cuenta, asi que el navegador tiene que aportar candidatos validos.
    // Sin STUN solo junta candidatos de red local y la conexion no se
    // establece: la pantalla se quedaba en "Conectando..." para siempre.
    conexion = new RTCPeerConnection({
      iceServers: [{ urls: ["stun:stun.l.google.com:19302"] }],
    });

    audio = new Audio();
    audio.autoplay = true;
    conexion.ontrack = (evento) => {
      audio.srcObject = evento.streams[0];
    };

    conexion.addTrack(pista, microfono);

    canal = conexion.createDataChannel("oai-events");
    canal.addEventListener("message", (mensaje) => manejar(JSON.parse(mensaje.data)));
    canal.addEventListener("open", () => {
      paso("canal abierto");
      vigilarSalida(true);
      avisar("onEstado", "listo", "Te escucho");
    });

    // Sin esto, un ICE que no cuaja deja la pantalla en "Conectando..." sin
    // decir nada. Mejor avisar que quedarse mudo.
    conexion.oniceconnectionstatechange = () => {
      const e = conexion.iceConnectionState;
      if (e === "checking") avisar("onEstado", "conectando", "Enlazando audio...");
      if (e === "failed") {
        avisar("onError",
          "No se pudo establecer el audio con OpenAI. " +
          "Suele ser la red: prueba con otra wifi o con datos del telefono.");
        cerrar();
      }
    };

    conexion.onconnectionstatechange = () => {
      if (["failed", "disconnected"].includes(conexion.connectionState) && !cerrada) {
        avisar("onError", "Se perdio la conexion de voz.");
        cerrar();
      }
    };

    const oferta = await conexion.createOffer();
    // Hay que esperar a tener los candidatos: `oferta.sdp` es la version de
    // antes de recolectarlos, y OpenAI necesita que vengan dentro. Enviando
    // esa version la negociacion respondia bien pero nunca conectaba.
    const candidatos = esperarCandidatos(conexion);
    await conexion.setLocalDescription(oferta);
    await candidatos;

    // El intercambio va por nuestro servidor: llamar a api.openai.com desde
    // aqui lo bloquea CORS salvo en localhost, y ademas expondria la clave.
    const sdp = await api("/api/voz/sdp" + (opciones.consulta ? "?" + new URLSearchParams({ ...opciones.consulta(), apagar: 1 }) : "?apagar=1"), {
      method: "POST",
      body: conexion.localDescription.sdp,
      headers: { "Content-Type": "application/sdp" },
    });

    if (!sdp.ok) {
      const detalle = await sdp.json().catch(() => ({}));
      throw new Error(detalle.error || `No se pudo negociar la conexion (${sdp.status})`);
    }

    await conexion.setRemoteDescription({ type: "answer", sdp: await sdp.text() });
    sesionDesde = performance.now();
    return datos;
  }

  async function manejar(evento) {
    try { trazar(evento); } catch { /* la traza nunca corta la conversacion */ }
    switch (evento.type) {
      case "session.created":
      case "session.updated":
        turnoDelServidor = evento.session?.audio?.input?.turn_detection || turnoDelServidor;
        aplicarReunion();
        break;

      // --- Lo que dice el usuario ---
      case "input_audio_buffer.speech_started":
        // El item_id empareja este inicio con su transcripcion (la presentacion lo usa para saber
        // si algo se dijo despues de un momento dado, p. ej. «cancela» durante una cuenta regresiva).
        avisar("onEstado", "escuchando", "Te escucho...", evento.item_id);
        // La pantalla reserva aqui el lugar de la frase (una burbuja con puntos): la
        // transcripcion llega tarde, cuando la respuesta ya empezo, y sin esto lo dicho
        // quedaba debajo de lo que contesto Jarvis.
        avisar("onUsuarioEmpieza", evento.item_id);
        anotarDicho("usuario", "", evento.item_id);
        break;

      case "input_audio_buffer.speech_stopped":
        avisar("onUsuarioCalla", evento.item_id);
        break;

      case "conversation.item.input_audio_transcription.failed":
        avisar("onUsuarioDescartado", evento.item_id);
        break;

      case "conversation.item.input_audio_transcription.completed":
        anotarDicho("usuario", evento.transcript?.trim(), evento.item_id);
        if (evento.transcript?.trim()) avisar("onUsuario", evento.transcript.trim(), evento.item_id);
        else avisar("onUsuarioDescartado", evento.item_id);   // ruido: no se dijo nada
        // La transcripcion se cobra aparte, por duracion, y su uso solo llega
        // aqui. El modelo lo pone el servidor, que es quien lo eligio.
        anotarConsumo(evento.usage, "transcripcion");
        if (pideApagarse(evento.transcript)) apagar(true);
        else if (enReunion() && turnoDelServidor?.create_response === false && evento.transcript?.trim()
                 && (loLlaman(evento.transcript) || Date.now() < charlaHasta)) {
          charlaHasta = Date.now() + SIGUE_LA_CHARLA_MS;
          pedirRespuesta();
        }
        break;

      // --- Lo que responde Jarvis ---
      case "output_audio_buffer.started":
        puerta?.jarvisEmpiezaAHablar();
        marcarSonando(true);
        break;

      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        puerta?.jarvisTermina("termino el audio");
        marcarSonando(false);
        break;

      case "response.output_audio_transcript.delta":
        // Respaldo por si el navegador no emite los eventos del buffer.
        puerta?.jarvisEmpiezaAHablar();
        avisar("onRespuestaParcial", evento.delta);
        break;

      case "response.output_audio_transcript.done":
        avisar("onRespuestaCompleta", evento.transcript || "");
        anotarDicho("jarvis", evento.transcript);
        break;

      case "response.output_item.added":
        if (evento.item?.type === "mcp_call") {
          avisar("onHerramienta", `${evento.item.server_label || "MCP"}`);
        }
        break;

      case "response.created":
        respuestaActiva = true;
        respuestaPedida = 0;
        break;

      case "response.output_item.done":
        if (evento.item?.type === "function_call") resolverFuncion(evento.item);
        break;

      case "response.done":
        respuestaActiva = false;
        if (enReunion()) charlaHasta = Date.now() + SIGUE_LA_CHARLA_MS;
        puerta?.jarvisTermina("termino la respuesta");
        avisar("onEstado", "listo", "Te escucho");
        // El uso solo llega aqui: en voz no pasa por nuestro servidor.
        anotarConsumo(evento.response?.usage);
        // Si mientras tanto acabo una herramienta, ahora si toca responder.
        intentarResponder();
        avisar("onRespuestaFin", evento.response?.status || "");
        break;

      case "error":
        // Un error deja la respuesta cerrada; si no lo reflejamos, el resto
        // de la sesion se queda esperando a una respuesta que ya no existe.
        respuestaActiva = false;
        respuestaPedida = 0;
        avisar("onError", evento.error?.message || "Error en la sesion de voz.");
        intentarResponder();
        break;
    }
  }

  /* El gasto de la voz solo se ve aqui: el audio va directo entre el
     navegador y OpenAI, asi que el servidor no puede contarlo por su cuenta.
     Se le reenvia cada uso y, al cerrar, cuanto duro la sesion, que es lo que
     permite calcular el costo por minuto. */

  let modeloEnUso = null;
  let sesionDesde = null;

  function anotarConsumo(uso, modo = "voz") {
    if (!uso) return;
    const cuerpo = modo === "voz" ? { modelo: modeloEnUso, uso } : { modo, uso };
    api("/api/consumo/voz", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cuerpo),
    }).catch(() => {});   // contabilizar nunca debe estorbar la conversacion
  }

  function anotarSesion() {
    if (!sesionDesde) return;
    const segundos = (performance.now() - sesionDesde) / 1000;
    sesionDesde = null;
    if (segundos < 1) return;
    // keepalive para que salga aunque se cierre la pestana justo despues.
    api("/api/consumo/voz", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ modelo: modeloEnUso, segundos_sesion: segundos }),
      keepalive: !base,
    }).catch(() => {});
  }

  const ESPERA_HERRAMIENTA = 25000;

  /* Si Jarvis se esta oyendo. El audio se genera mas rapido de lo que suena: la
     respuesta ya termino y en los parlantes todavia va la frase. */
  let sonando = false;
  const esperas = new Set();

  function marcarSonando(si) {
    sonando = si;
    avisar("onAudio", si);
    [...esperas].forEach((e) => (si ? e.empezo() : e.hecho()));
  }

  /* Hasta que Jarvis deje de sonar. Si todavia no suena se le da un momento por
     si el audio arranca tarde; con tope, por si el navegador no avisa. */
  function hastaQueCalle(tope = 45000) {
    return new Promise((listo) => {
      let reloj = null;
      const espera = {
        hecho() { clearTimeout(reloj); esperas.delete(espera); listo(); },
        empezo() { clearTimeout(reloj); reloj = setTimeout(espera.hecho, tope); },
      };
      esperas.add(espera);
      reloj = setTimeout(espera.hecho, sonando ? tope : 600);
    });
  }

  /* Antes de irse a otra ventana: que diga entera su frase («Vamos a KPIs»). La respuesta puede no haber empezado todavia,
     por eso se pide medio segundo seguido sin nada. Con tope: si algo se enreda, se va igual. */
  async function alCallar(tope = 9000) {
    const hasta = performance.now() + tope;
    for (let desde = 0; !cerrada && performance.now() < hasta;) {
      const pedida = respuestaPedida && performance.now() - respuestaPedida < 3000;
      if (ocupada() || pedida) desde = 0;
      else if (!desde) desde = performance.now();
      else if (performance.now() - desde >= 500) return;
      await new Promise((r) => setTimeout(r, 50));
    }
  }

  /* «Apágate»: se deja de escuchar ya y se cierra cuando la respuesta en curso termina, porque su consumo solo llega con
     ese final. `cortar` es que lo pidio con sus palabras: lo que Jarvis fuera a contestar sobra. */
  let apagando = false;
  async function apagar(cortar) {
    if (apagando || cerrada) return;
    apagando = true;
    paso("se apaga a pedido");
    silenciar(true);
    const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
    const tope = performance.now() + 2000;
    if (cortar) {
      // La respuesta a «apágate» puede arrancar un momento despues que su transcripcion.
      for (let k = 0; k < 6 && !respuestaActiva && !cerrada; k++) await esperar(50);
      callar();
    }
    while (respuestaActiva && !cerrada && performance.now() < tope) await esperar(50);
    if (!cortar && sonando) await hastaQueCalle(6000);
    if (!cerrada) cerrar();
  }

  /* Al pasar a otra ventana del panel el navegador recarga y la voz se corta: se deja apuntado para que la ventana nueva la
     retome sola. Solo si se va por un enlace o porque la pagina la lleva (no al cerrar la pestaña ni al recargar). */
  let yendose = 0;
  function dejarVoz() {
    if (cerrada || apagando) return;
    // Con lo ultimo que se hablo: la voz de alla es una sesion nueva y sin esto no sabria de que venian hablando.
    const cuerpo = { panel: opciones.consulta?.().panel || "", turnos: dichos.filter((d) => d.texto).slice(-8).map(({ quien, texto }) => ({ quien, texto })) };
    api("/api/voz/sigue", { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) }).catch(() => {});
  }
  // Lo hablado en esta sesion. La persona reserva su lugar al empezar a hablar: su transcripcion llega cuando Jarvis ya contesta.
  const dichos = [];
  function anotarDicho(quien, texto, id) {
    const lugar = id && dichos.find((d) => d.id === id);
    if (lugar) lugar.texto = String(texto || "").slice(0, 600);
    else dichos.push({ quien, id, texto: String(texto || "").slice(0, 600) });
    if (dichos.length > 24) dichos.shift();
  }
  // Se avisa apenas empieza a irse: al salir (pagehide) ya no da tiempo al permiso de CORS y el aviso se perdia. Si al salir
  // ese permiso ya esta, se repite para que cuente desde ahi.
  function irse() {
    if (Date.now() - yendose < 1000) return;
    yendose = Date.now();
    dejarVoz();
  }
  function alTocarEnlace(e) {
    const a = !e.defaultPrevented && !e.button && !e.ctrlKey && !e.metaKey && !e.shiftKey && e.composedPath?.().find((n) => n?.tagName === "A" && n.href);
    if (!a || !/^https?:/.test(a.href) || (a.target && !/^_(self|top|parent)$/.test(a.target)) || a.hasAttribute("download")) return;
    if (a.href.split("#")[0] !== location.href.split("#")[0]) irse();
  }
  function alNavegar(e) {
    if (e.navigationType !== "reload" && !e.destination?.sameDocument && e.downloadRequest == null) irse();
  }
  function alSalir() {
    if (yendose && Date.now() - yendose < 15000) dejarVoz();
  }
  function vigilarSalida(si) {
    if (!base || typeof window === "undefined") return;   // la app de Jarvis no cambia de ventana
    const f = si ? "addEventListener" : "removeEventListener";
    window[f]("click", alTocarEnlace);
    window[f]("pagehide", alSalir, true);
    window.navigation?.[f]?.("navigate", alNavegar);
  }

  async function resolverFuncion(item) {
    if (item.name === "apagar_voz") return apagar(false);
    avisar("onHerramienta", item.name);
    herramientasEnCurso++;
    const inicio = performance.now();

    let resultado;
    try {
      // Con tiempo limite: si una base no responde y esperasemos para siempre,
      // el turno nunca se cerraria y Jarvis se quedaria mudo.
      const corte = AbortSignal.timeout(ESPERA_HERRAMIENTA);
      const respuesta = await api("/api/herramienta", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nombre: item.name, argumentos: item.arguments || "{}" }),
        signal: corte,
      });
      const datos = await respuesta.json();
      resultado = datos.resultado;
      // Lo que la herramienta manda al chat va a la pantalla, no al modelo.
      // Con esperar_voz (mover la presentacion) se espera a que termine la
      // frase: si no, la pantalla cambia mientras todavia habla de la anterior.
      if (datos.adjuntos?.some((a) => a?.esperar_voz)) await hastaQueCalle();
      // Si la pagina tarda un momento en aplicar la orden (cambiar un supuesto y recalcular), se
      // espera (como mucho 3 s): asi el modelo ya tiene la pantalla nueva cuando responde.
      // La pagina puede devolver lo que paso de verdad (el ERP: «no encontre ese producto», «hay 3
      // clientes asi»): eso va al modelo en vez del texto generico del servidor. Manejar el ERP
      // (navegar, cargar, pintar) tarda mas, por eso espera hasta 6 s.
      if (datos.adjuntos?.length) {
        const tope = datos.adjuntos.some((a) => a?.tipo === "pantalla") ? 6000 : 3000;
        const devuelto = await Promise.race([Promise.resolve(avisar("onAdjuntos", datos.adjuntos)).catch(() => {}),
          new Promise((r) => setTimeout(r, tope))]);
        if (typeof devuelto === "string" && devuelto.trim()) resultado = devuelto;
      }
      // Si la mesa de cotizaciones esta en pantalla, el modelo lo sabe y no
      // lee la tabla en voz alta.
      if (datos.mesa && typeof resultado === "string") resultado += eventos.onMesa?.(item.name) || "";
    } catch (error) {
      resultado = error.name === "TimeoutError"
        ? `La consulta ${item.name} tardo demasiado. Dilo y ofrece reintentar.`
        : `Error al ejecutar ${item.name}: ${error.message}`;
    } finally {
      // Pase lo que pase hay que devolver algo y soltar el contador, o el
      // turno se queda colgado.
      try {
        enviar({
          type: "conversation.item.create",
          item: {
            type: "function_call_output",
            call_id: item.call_id,
            output: resultado ?? `Error desconocido en ${item.name}.`,
          },
        });
      } finally {
        avisar("onHerramientaLista", item.name);
        paso("herramienta vuelve", `${item.name} ${Math.round(performance.now() - inicio)} ms`);
        herramientasEnCurso--;
        pedirRespuesta();
      }
    }
  }

  function escribir(texto) {
    anotarDicho("usuario", texto);
    enviar({
      type: "conversation.item.create",
      item: {
        type: "message",
        role: "user",
        content: [{ type: "input_text", text: texto }],
      },
    });
    pedirRespuesta();
  }

  /* Le cuenta algo al modelo sin pedirle que hable: lo que se cambio a mano
     en la pantalla. Lo tiene en cuenta en la proxima respuesta. */
  /* Con `clave` (p. ej. "pantalla"), el dato reemplaza al anterior de la misma clave: el viejo se
     borra de la conversacion. Si no, cada pantalla se iba sumando y la sesion engordaba en cada
     turno (de 28k a 51k tokens en 2 minutos en el ERP). */
  const contextosPorClave = new Map();
  let contextosCreados = 0;
  function contexto(texto, clave) {
    const id = clave ? `ctx_${String(clave).replace(/[^a-z0-9]/gi, "").slice(0, 12)}_${Date.now().toString(36)}${(contextosCreados++).toString(36)}`.slice(0, 32) : undefined;
    enviar({
      type: "conversation.item.create",
      item: {
        ...(id ? { id } : {}),
        type: "message",
        role: "system",
        content: [{ type: "input_text", text: texto }],
      },
    });
    if (!clave) return;
    const anterior = contextosPorClave.get(clave);
    if (anterior) enviar({ type: "conversation.item.delete", item_id: anterior });
    contextosPorClave.set(clave, id);
  }

  /* Cuantos caracteres caben en un mensaje del canal de datos.

     El tope lo negocian el navegador y OpenAI al conectar. 0 es "sin tope
     conocido". Se reservan unos bytes para el sobre JSON que envuelve la
     imagen. */
  function espacioParaImagen() {
    const tope = conexion?.sctp?.maxMessageSize;
    return tope && Number.isFinite(tope) ? tope - 512 : 0;
  }

  /* Mete una imagen en la conversacion. A proposito no pide respuesta:
     adjuntar no es preguntar, y Jarvis describiendo cada foto sin que nadie
     se lo pida estorba. La pregunta llega despues, hablada o escrita, y el
     modelo ya tiene la imagen delante. */
  function adjuntarImagen(urlDeDatos) {
    if (canal?.readyState !== "open") {
      throw new Error("La voz en vivo todavia no esta conectada.");
    }
    canal.send(JSON.stringify({
      type: "conversation.item.create",
      item: {
        type: "message",
        role: "user",
        content: [{ type: "input_image", image_url: urlDeDatos }],
      },
    }));
  }

  /* Que Jarvis se calle ya: corta la respuesta y lo que falta por sonar. */
  function callar() {
    respuestaPendiente = false;
    if (respuestaActiva) enviar({ type: "response.cancel" });
    enviar({ type: "output_audio_buffer.clear" });
  }

  /* Si se le puede hablar sin pisar una respuesta (decir algo por la presentacion). */
  function ocupada() {
    return respuestaActiva || respuestaPendiente || herramientasEnCurso > 0 || sonando;
  }

  function silenciar(silencio) {
    if (pista) pista.enabled = !silencio;
  }

  function cerrar() {
    cerrada = true;
    vigilarSalida(false);
    anotarSesion();
    paso("sesion cerrada");
    clearInterval(relojTraza);
    mandarTraza(true);
    puerta?.cerrar();
    pista?.stop();
    canal?.close();
    conexion?.close();
    if (audio) audio.srcObject = null;
    conexion = canal = pista = audio = puerta = null;
    [...esperas].forEach((e) => e.hecho());
    avisar("onCierre");
  }

  return { conectar, cerrar, escribir, contexto, silenciar, callar, alCallar, ocupada, adjuntarImagen, espacioParaImagen,
    reunion: aplicarReunion };
}
