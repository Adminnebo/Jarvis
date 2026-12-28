package com.neboai.jarvis.lentes.voz

import com.neboai.jarvis.BuildConfig
import com.neboai.jarvis.lentes.Cuenta
import com.neboai.jarvis.lentes.camara.CamaraLentes
import com.neboai.jarvis.lentes.camara.CamaraTelefono
import com.neboai.jarvis.lentes.camara.Foto
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import com.neboai.jarvis.lentes.camara.FotoFallida
import android.util.Base64
import com.neboai.jarvis.lentes.audio.AltavozEnVivo
import com.neboai.jarvis.lentes.audio.AnalisisDeBanda
import com.neboai.jarvis.lentes.audio.Ganancia
import com.neboai.jarvis.lentes.audio.LentesNoDisponibles
import com.neboai.jarvis.lentes.audio.MicLentes
import com.neboai.jarvis.lentes.audio.MicNoAbre
import com.neboai.jarvis.lentes.audio.RuteoLentes
import com.neboai.jarvis.lentes.audio.TASA
import com.neboai.jarvis.lentes.audio.TASA_SALIDA
import android.content.Context
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.net.InetAddress
import java.net.Socket
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.net.SocketFactory
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/** Lo que la sesion va contando para que la pantalla lo muestre. */
sealed interface Voz {
    /** Estado de la sesion, para la linea grande. Reemplaza al anterior. */
    data class Estado(val texto: String) : Voz
    /** Dato de diagnostico, para el registro. Se acumula. */
    data class Nota(val texto: String) : Voz
    data class Fallo(val texto: String) : Voz

    /**
     * Un pedazo de transcripcion, tal como el modelo la va soltando.
     * [quien] es "tu" o "jarvis". Llega en fragmentos, no en frases.
     *
     * Con [final] en cierto, [fragmento] es la frase entera y sustituye a los
     * trozos que ya llegaron; si no, se pega detras del ultimo.
     */
    data class Dicho(val quien: String, val fragmento: String, val final: Boolean = false) : Voz

    /** El modelo termino de hablar. Cierra las lineas abiertas del dialogo. */
    data object FinTurno : Voz

    /**
     * Una foto de los lentes que se acaba de subir al puente, para que la
     * pantalla la muestre. Es la prueba visible de que la camara respondio a
     * Jarvis, mientras la lectura de imagenes no este conectada.
     */
    class Foto(val jpeg: ByteArray, val ancho: Int, val alto: Int, val ms: Long, val delTelefono: Boolean = false) : Voz

    /** Por donde va la sesion: los lentes, o el telefono (sin lentes o por eleccion). */
    data class Destino(val lentes: Boolean) : Voz

    /** Una imagen que Jarvis manda al chat (la foto de un producto), por su URL. */
    data class ImagenJarvis(val url: String, val titulo: String?, val detalle: String?) : Voz

    /** Los archivos de una herramienta como JSON, en el formato del chat de la web. */
    data class Adjuntos(val json: String) : Voz

    /** Un PDF que Jarvis manda al chat (ficha tecnica, cotizacion), por su URL. */
    data class DocumentoJarvis(val url: String, val titulo: String?, val tipo: String, val detalle: String?) : Voz
}

/**
 * Sockets sin Nagle.
 *
 * Java arranca con TCP_NODELAY apagado, o sea que el sistema puede retener un
 * paquete chico esperando juntarlo con el siguiente. Mandamos un lote de audio
 * cada 32 ms: esa espera, cuando ocurre, es latencia pura encima de la voz y no
 * compra nada, porque el flujo ya es continuo.
 */
private object SocketsSinEspera : SocketFactory() {
    private val base: SocketFactory = getDefault()
    private fun Socket.afinar(): Socket = apply { tcpNoDelay = true }
    override fun createSocket(): Socket = base.createSocket().afinar()
    override fun createSocket(host: String?, puerto: Int): Socket =
        base.createSocket(host, puerto).afinar()
    override fun createSocket(host: String?, puerto: Int, local: InetAddress?, puertoLocal: Int): Socket =
        base.createSocket(host, puerto, local, puertoLocal).afinar()
    override fun createSocket(host: InetAddress?, puerto: Int): Socket =
        base.createSocket(host, puerto).afinar()
    override fun createSocket(host: InetAddress?, puerto: Int, local: InetAddress?, puertoLocal: Int): Socket =
        base.createSocket(host, puerto, local, puertoLocal).afinar()
}

/**
 * La sesion de voz en vivo: microfono de los lentes -> Jarvis -> el modelo ->
 * altavoces de los lentes, con el cerebro y las herramientas de Jarvis.
 *
 * El audio no habla con el modelo directamente desde aqui: sube a Jarvis
 * (/api/voz/vivo, con la sesion de la app: ver [Cuenta]), que guarda la API key
 * y ejecuta las herramientas con la cuenta de quien la abrio. Antes eso lo hacia
 * un puente con una cuenta para todos. La app solo mueve PCM crudo, y eso es a proposito: es lo
 * que nos deja ser duenos de `AudioRecord` y `AudioTrack` y forzarlos al enlace
 * SCO. Con WebRTC la libreria elige el dispositivo por su cuenta y esa pelea no
 * se puede ganar desde fuera.
 *
 * Protocolo con Jarvis, por WebSocket (el mismo que hablaba el puente):
 * - binario que sube: PCM 16-bit mono 16 kHz (lo que graba `MicLentes`)
 * - binario que baja: PCM 16-bit mono 24 kHz (lo que sintetiza el modelo)
 * - texto: JSON de control — `listo`, `interrumpir`, `fin`, `error`, `aviso`, `adjuntos`
 */
class SesionEnVivo(private val contexto: Context) {

    private val cliente = OkHttpClient.Builder()
        // Un WebSocket de voz esta callado a ratos largos: con el readTimeout
        // normal OkHttp lo mataria a mitad de conversacion. El ping mantiene
        // viva la conexion a traves del proxy de Railway.
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .socketFactory(SocketsSinEspera)
        .build()

    /**
     * Corre la sesion hasta que se cierre o hasta que se cancele la corrutina.
     * Cancelarla es la forma de colgar: el `finally` devuelve el audio del
     * telefono a donde estaba.
     *
     * [fotoAlMomento] elige como sale la foto de los lentes: pausando el
     * microfono para dispararla en el instante (true), o del video, al
     * momento pero con el atraso que traiga el enlace (false).
     */
    suspend fun correr(
        fotoAlMomento: Boolean = true,
        soloTelefono: Boolean = false,
        alEvento: (Voz) -> Unit,
    ) = coroutineScope {
        val ruteo = RuteoLentes(contexto)
        // Sin lentes emparejados (o si se pidio solo telefono), la sesion va
        // por el telefono: su microfono, su altavoz y su camara.
        val hayLentes = !soloTelefono && ruteo.hayLentes()
        val cookie = Cuenta.cookie()
        if (cookie == null) {
            alEvento(Voz.Fallo(Cuenta.SIN_SESION))
            return@coroutineScope
        }

        val altavoz = AltavozEnVivo()
        val camara = CamaraLentes(contexto)
        // Las fotos se sacan en corrutinas de esta misma sesion: si se cuelga,
        // una foto a medio sacar se cancela con todo lo demas.
        val alcanceSesion = this
        var ws: WebSocket? = null

        try {
            // Antes del enlace de audio y no despues: Meta pide que la camara
            // este agregada a la sesion de los lentes antes de abrir HFP, o el
            // audio puede fallar sin avisar. Con tope, porque si los lentes no
            // contestan no vale la pena retrasar la voz: la foto lo reintenta
            // cuando se pida.
            if (hayLentes && CamaraLentes.iniciado()) {
                alEvento(Voz.Estado("Preparando la camara de los lentes..."))
                // preparar() devuelve null si quedo lista; el "" la distingue
                // del null que devuelve withTimeoutOrNull al acabarse el tope.
                val motivo = withTimeoutOrNull(PREPARAR_CAMARA_MS) { camara.preparar() ?: "" }
                    ?: "no respondio a tiempo"
                alEvento(Voz.Nota(if (motivo.isEmpty()) "camara: lista" else "camara: $motivo"))
            }
            // El destino del audio se sabe antes de abrirlo, y con el la URL
            // que el puente usa para decirle al modelo desde donde le hablan:
            // sin lentes va por el telefono, y con lentes van los lentes o
            // nada, porque `abrirSegunModo` lanza LentesNoDisponibles en vez de
            // caer al telefono en silencio. Adelantarlo es lo que deja conectar
            // el WebSocket mientras el enlace de audio se levanta, en vez de
            // uno detras del otro.
            var conLentes = hayLentes
            val url = Cuenta.urlWebSocketVoz(telefono = !conLentes)

            val listo = CompletableDeferred<Boolean>()
            val fin = CompletableDeferred<String>()
            val ultimaActividad = AtomicLong(System.currentTimeMillis())

            // Cronometro de la latencia percibida: desde el ultimo lote en que
            // se te oyo hasta el primer audio de vuelta. Es el numero que se
            // siente al hablar, y el unico que sirve para decidir si un ajuste
            // mejoro algo o solo lo movio de sitio.
            val tUltimaVoz = AtomicLong(0)
            val esperandoRespuesta = AtomicBoolean(false)

            // Cierto mientras Jarvis esta soltando audio. El microfono de unos
            // lentes la oye a ella tanto como a ti, asi que sin esto cualquier
            // trozo de su propia voz reiniciaba el cronometro y el registro se
            // llenaba de "respuesta en 1 ms" que no median nada.
            val hablando = AtomicBoolean(false)

            // El bombeo del microfono se para y se vuelve a arrancar alrededor
            // de la foto al momento, asi que es una variable y no un val.
            var bombeo: Job? = null
            fun arrancarMicrofono(ws: WebSocket) {
                bombeo = alcanceSesion.launch(Dispatchers.IO) {
                    // Si el microfono no abre (tras la foto, o porque otra app
                    // lo tomo), se cuelga con el motivo. Sin esto la excepcion
                    // subia por la corrutina y cerraba la app entera.
                    try {
                        bombearMicrofono(ws, ultimaActividad, tUltimaVoz, esperandoRespuesta, hablando, alEvento)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        alEvento(Voz.Fallo("El microfono dejo de funcionar: ${e.message ?: e::class.simpleName}"))
                        fin.complete("microfono")
                    }
                }
            }

            // Una pausa a la vez: dos fotos seguidas no deben cerrar y abrir el
            // enlace de llamada cruzados.
            val candadoPausa = Mutex()

            /**
             * La foto al momento con el microfono en pausa.
             *
             * Con el audio de llamada abierto el video de los lentes llega
             * segundos tarde (Jarvis describia lo de hace 3 a 10 s) y
             * capturePhoto no alcanza a volver. Asi que se suelta el enlace de
             * llamada un momento: se para el microfono, se pausa el altavoz, se
             * cierra SCO y se dispara.
             *
             * La foto se devuelve en cuanto sale y el audio se reabre en
             * paralelo: esperar a SCO antes de mandarla eran ~1 s mas sin
             * nada que ganar, porque el modelo tarda mas que eso en contestar.
             * El candado sigue tomado hasta que el audio vuelve.
             *
             * Devuelve la foto (null si ni asi salio: quien llama cae al video)
             * y en que se fue el tiempo, para el registro del puente.
             */
            suspend fun fotoConMicrofonoEnPausa(ws: WebSocket): Pair<Foto?, String> {
                candadoPausa.lock()
                val t0 = System.currentTimeMillis()
                var reabrirAparte = false

                suspend fun reabrir() {
                    // Si ya se colgo, el audio no se reabre: el cierre de la
                    // sesion lo dejo como estaba y reabrirlo lo dejaria en
                    // modo llamada.
                    if (!alcanceSesion.isActive) return
                    runCatching { ruteo.abrir() }
                        .onFailure { alEvento(Voz.Nota("foto: no pude reabrir el audio de los lentes: ${it.message}")) }
                    if (!alcanceSesion.isActive) {
                        ruteo.cerrar()
                        return
                    }
                    altavoz.reanudar()
                    ultimaActividad.set(System.currentTimeMillis())
                    alEvento(Voz.Nota("foto: microfono en pausa ${System.currentTimeMillis() - t0} ms"))
                    arrancarMicrofono(ws)
                }

                try {
                    bombeo?.cancelAndJoin()
                    altavoz.pausar()
                    ruteo.cerrar()
                    val tPausa = System.currentTimeMillis() - t0
                    delay(SOLTAR_LLAMADA_MS)
                    val tCaptura0 = System.currentTimeMillis()
                    val foto = try {
                        camara.fotoAlMomento()
                    } catch (e: FotoFallida) {
                        alEvento(Voz.Nota("foto: sin la llamada tampoco salio (${e.message}); uso el video"))
                        null
                    }
                    val ahora = System.currentTimeMillis()
                    val tiempos = "pausa ${tPausa}ms + espera ${SOLTAR_LLAMADA_MS}ms + captura ${ahora - tCaptura0}ms = ${ahora - t0}ms"
                    // Con foto, el audio vuelve aparte. Sin foto, antes del
                    // respaldo del video, que necesita el enlace ya asentado.
                    if (foto != null) {
                        reabrirAparte = true
                        alcanceSesion.launch {
                            try {
                                withContext(NonCancellable) { reabrir() }
                            } finally {
                                candadoPausa.unlock()
                            }
                        }
                    }
                    return foto to tiempos
                } finally {
                    // Aunque la sesion se este colgando: el audio del telefono
                    // no puede quedar a medio camino.
                    if (!reabrirAparte) {
                        try {
                            withContext(NonCancellable) { reabrir() }
                        } finally {
                            candadoPausa.unlock()
                        }
                    }
                }
            }

            alEvento(Voz.Estado("Conectando con ${BuildConfig.NOMBRE}..."))
            val peticion = Request.Builder()
                .url(url)
                .header("Cookie", cookie)
                .build()

            val socket = cliente.newWebSocket(peticion, object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    val ctrl = runCatching { JSONObject(text) }.getOrNull() ?: return
                    when (ctrl.optString("tipo")) {
                        "listo" -> listo.complete(true)
                        // Hablaste encima: tirar el audio en vuelo, no solo el
                        // que falta por escribir.
                        "interrumpir" -> { hablando.set(false); altavoz.interrumpir() }
                        // Lo que el modelo entendio y lo que va respondiendo.
                        // Con esto delante, "no me entiende" deja de ser una
                        // queja y pasa a ser un dato que se puede leer.
                        "transcripcion" -> alEvento(
                            Voz.Dicho(
                                ctrl.optString("quien"),
                                ctrl.optString("dato"),
                                ctrl.optBoolean("final"),
                            )
                        )
                        "finTurno" -> { hablando.set(false); alEvento(Voz.FinTurno) }
                        // Jarvis mando la foto de un producto: va al chat.
                        "imagen_jarvis" -> ctrl.optString("url").takeIf { it.isNotBlank() }?.let { url ->
                            alEvento(
                                Voz.ImagenJarvis(
                                    url,
                                    ctrl.optString("titulo").ifBlank { null },
                                    ctrl.optString("detalle").ifBlank { null },
                                )
                            )
                        }
                        // Los mismos archivos, tal como los pinta el chat de la web.
                        "adjuntos" -> ctrl.optJSONArray("lista")?.let { alEvento(Voz.Adjuntos(it.toString())) }
                        "documento_jarvis" -> ctrl.optString("url").takeIf { it.isNotBlank() }?.let { url ->
                            alEvento(
                                Voz.DocumentoJarvis(
                                    url,
                                    ctrl.optString("titulo").ifBlank { null },
                                    ctrl.optString("tipo_documento").ifBlank { "otro" },
                                    ctrl.optString("detalle").ifBlank { null },
                                )
                            )
                        }
                        // Un error no cuelga: si el puente de verdad no puede
                        // seguir, cierra el socket y eso llega por onClosed.
                        // Antes un error suelto del modelo (dos herramientas a
                        // la vez) terminaba una sesion que seguia sana.
                        "error" -> alEvento(Voz.Fallo(ctrl.optString("dato", "Error de la voz.")))
                        "aviso" -> alEvento(Voz.Nota("aviso de Jarvis: ${ctrl.optString("dato")}"))
                        "fin" -> fin.complete(ctrl.optString("dato", "cerrada"))
                        // Jarvis pidio una foto (herramienta tomar_foto). Se saca
                        // fuera del hilo de OkHttp y se contesta con el mismo id.
                        // Si falla tambien se contesta: sin respuesta el puente
                        // espera el tope entero con el modelo callado.
                        "captura" -> {
                            val id = ctrl.optString("id")
                            alcanceSesion.launch {
                                val respuesta = JSONObject().put("tipo", "imagen").put("id", id)
                                // Suena en los lentes en el acto: mientras la foto
                                // viaja, el usuario sabe que se esta sacando.
                                altavoz.encolar(PITIDO_CAPTURA)
                                alEvento(Voz.Nota("foto: la pidio Jarvis"))
                                try {
                                    // El puente dice con que camara: la de los lentes
                                    // salvo que el usuario haya pedido la del telefono.
                                    // Con los lentes, al momento (microfono en pausa)
                                    // o del video, segun Ajustes.
                                    // Sin lentes, la unica camara es la del telefono.
                                    val telefono = !conLentes || ctrl.optString("origen") == "telefono"
                                    var modo = when {
                                        telefono -> "telefono"
                                        fotoAlMomento -> "al_momento"
                                        else -> "video"
                                    }
                                    var tiempos: String? = null
                                    val tomada = when {
                                        telefono -> CamaraTelefono(contexto).foto()
                                        fotoAlMomento -> {
                                            val (foto, detalle) = fotoConMicrofonoEnPausa(webSocket)
                                            tiempos = detalle
                                            foto ?: camara.foto(conAudio = true).also { modo = "video_respaldo" }
                                        }
                                        else -> camara.foto(conAudio = true)
                                    }
                                    tiempos?.let { respuesta.put("tiempos", it) }
                                    respuesta
                                        .put("mime", "image/jpeg")
                                        .put("ancho", tomada.ancho)
                                        .put("alto", tomada.alto)
                                        .put("atraso_ms", tomada.atrasoMs)
                                        .put("cola_ms", camara.colaDelVideoMs())
                                        .put("modo", modo)
                                        .put("dato", Base64.encodeToString(tomada.jpeg, Base64.NO_WRAP))
                                    alEvento(Voz.Foto(tomada.jpeg, tomada.ancho, tomada.alto, tomada.ms, telefono))
                                    alEvento(Voz.Nota("foto: ${tomada.jpeg.size / 1024} KB en ${tomada.ms} ms"))
                                } catch (e: FotoFallida) {
                                    respuesta.put("error", e.message ?: "no se pudo sacar la foto")
                                    alEvento(Voz.Nota("foto: ${e.message}"))
                                } catch (e: CancellationException) {
                                    throw e
                                } catch (e: Exception) {
                                    // Algo del SDK que no esperabamos. Se le dice al
                                    // puente igual, y no tumba la sesion de voz.
                                    respuesta.put("error", "fallo inesperado de la camara: ${e.message}")
                                    alEvento(Voz.Nota("foto: fallo ${e.message}"))
                                }
                                runCatching { webSocket.send(respuesta.toString()) }
                            }
                        }
                    }
                }

                override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                    ultimaActividad.set(System.currentTimeMillis())
                    hablando.set(true)
                    if (esperandoRespuesta.compareAndSet(true, false)) {
                        val ms = System.currentTimeMillis() - tUltimaVoz.get()
                        // Los cortes son el precio de bajar el colchon: si este
                        // numero sube, el audio se esta oyendo picado y hay que
                        // devolverle milisegundos a PRERROLL_MS.
                        // `cortes()` devuelve los de este turno, no los de toda
                        // la sesion: si aqui sale un numero, es de ahora.
                        val cortes = altavoz.cortes()
                        val extra = if (cortes > 0) ", $cortes cortes" else ""
                        alEvento(Voz.Nota("respuesta en ${ms} ms$extra"))
                    }
                    altavoz.encolar(aMuestras(bytes))
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    // Jarvis rechaza la llave antes de abrir el WebSocket: llega
                    // como 401 o 403 segun el servidor. Los dos dicen lo mismo.
                    val motivo = when (response?.code) {
                        401, 403 -> Cuenta.SIN_SESION
                        else -> t.message ?: "se corto la conexion"
                    }
                    alEvento(Voz.Fallo(motivo))
                    listo.complete(false)
                    fin.complete("fallo")
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    if (code == 4401) alEvento(Voz.Fallo(Cuenta.SIN_SESION))
                    fin.complete(if (reason.isBlank()) "cerrada" else reason)
                }
            })
            ws = socket

            // `newWebSocket` no bloquea: el socket va conectando por su cuenta
            // mientras aqui se levanta el enlace de audio, que entre SCO y el
            // reposo del Bluetooth se lleva casi un segundo. Antes iban en
            // fila, y esa fila se pagaba entera antes de poder hablar.
            alEvento(Voz.Estado(if (hayLentes) "Abriendo el enlace de audio..." else "Usando el teléfono..."))
            conLentes = ruteo.abrirSegunModo(soloTelefono = !hayLentes) == RuteoLentes.Destino.LENTES
            alEvento(Voz.Destino(conLentes))
            alEvento(Voz.Nota("Audio por: ${ruteo.dispositivoActivo() ?: "(sin nombre)"}"))
            altavoz.abrir(this)

            // La camara empieza a transmitir ya, con HFP asentado (el orden que
            // pide Meta), y no al pedir la primera foto: arrancarla en ese
            // momento era la mayor parte de la espera. No bloquea la voz.
            if (conLentes && CamaraLentes.iniciado()) {
                launch {
                    // Nada de lo que tire el SDK aqui puede tumbar la voz: la
                    // foto lo reintenta cuando se pida.
                    val motivo = try {
                        camara.encender()
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        "fallo al encender (${e.message ?: e::class.simpleName})"
                    }
                    alEvento(Voz.Nota(if (motivo == null) "camara: transmitiendo" else "camara: $motivo"))
                }
            }

            // El puente contesta `listo` cuando ya le pidio a Jarvis las
            // instrucciones y las herramientas y abrio la sesion con el modelo.
            // Antes de eso, mandar audio es tirarlo.
            val arranco = withTimeoutOrNull(ESPERA_LISTO_MS) { listo.await() } ?: false
            if (!arranco) {
                if (!fin.isCompleted) alEvento(Voz.Fallo("${BuildConfig.NOMBRE} no confirmo la sesion."))
                return@coroutineScope
            }

            alEvento(Voz.Estado("Escuchando. Habla."))

            // A IO y no al hilo de la pantalla: el bombeo lee el microfono y
            // calcula el pico de cada lote, y eso no tiene por que competir con
            // la recomposicion.
            arrancarMicrofono(socket)
            val vigilante = launch {
                while (isActive) {
                    delay(2_000)
                    val quieto = System.currentTimeMillis() - ultimaActividad.get()
                    if (quieto > SILENCIO_MS) {
                        // Cada segundo con SCO abierto es bateria de los lentes,
                        // y los lentes no se pueden cargar en el camino.
                        alEvento(Voz.Estado("Cerrada por silencio."))
                        fin.complete("silencio")
                        break
                    }
                }
            }

            val motivo = fin.await()
            bombeo?.cancel()
            vigilante.cancel()
            if (motivo != "silencio") alEvento(Voz.Estado("Sesion terminada ($motivo)."))
        } catch (e: CancellationException) {
            // Colgar cancela la corrutina. Es la salida normal, no un fallo:
            // sin este caso la pantalla anunciaria un error cada vez que el
            // usuario termina la conversacion a proposito.
            throw e
        } catch (e: LentesNoDisponibles) {
            alEvento(Voz.Fallo(e.message ?: "No encontre los lentes."))
        } catch (e: MicNoAbre) {
            alEvento(Voz.Fallo("No pude abrir el microfono: ${e.message}"))
        } catch (e: Exception) {
            alEvento(Voz.Fallo("Fallo la sesion: ${e.message}"))
        } finally {
            runCatching { ws?.close(1000, null) }
            altavoz.cerrar()
            // La camara de los lentes no se suelta al colgar: cerrar el stream
            // y reabrirlo en el mismo proceso rompe el canal (ver CamaraLentes).
            ruteo.cerrar()
        }
    }

    /**
     * Lee el microfono, lo acondiciona y lo sube.
     *
     * El lote es latencia pura: nada sale hasta que se llena. Empezo en cuatro
     * frames (128 ms), bajo a dos (64 ms) y ahora va de a uno (32 ms), porque
     * ese retraso se suma al de la deteccion de fin de habla y se paga entero
     * en cada turno. Un mensaje de WebSocket cada 32 ms es sobrecarga que la
     * red ni siente; los 32 ms, con los lentes puestos, si se sienten.
     *
     * De paso pasan por aqui dos cosas mas, las dos de calidad y no de
     * velocidad: se le sube el nivel a la voz (`Ganancia`) y se mide cuanta
     * energia trae por encima de 4 kHz (`AnalisisDeBanda`).
     *
     * Lo primero que sale del microfono no se manda: ver [DESCARTE_INICIAL_MS].
     * Como el bombeo se rearranca entero tras cada foto, el descarte vale para
     * cada reapertura del enlace y no solo para el principio de la sesion.
     */
    private suspend fun bombearMicrofono(
        ws: WebSocket,
        ultimaActividad: AtomicLong,
        tUltimaVoz: AtomicLong,
        esperandoRespuesta: AtomicBoolean,
        hablando: AtomicBoolean,
        alEvento: (Voz) -> Unit,
    ) {
        val lote = ArrayList<ShortArray>(FRAMES_POR_ENVIO)
        val ganancia = Ganancia()
        val banda = AnalisisDeBanda()
        var descartados = 0

        // El arranque del microfono no se manda. Se cuenta en muestras y no en
        // reloj a proposito: asi el descarte es de audio y no depende de lo que
        // tarde AudioRecord en abrir, que varia con el telefono.
        val muestrasDeDescarte = TASA * DESCARTE_INICIAL_MS / 1000
        var muestrasDescartadas = 0L

        MicLentes { alEvento(Voz.Nota(it)) }.frames().collect { frame ->
            if (muestrasDescartadas < muestrasDeDescarte) {
                muestrasDescartadas += frame.size
                if (muestrasDescartadas >= muestrasDeDescarte) {
                    alEvento(Voz.Nota("microfono: descartados los primeros $DESCARTE_INICIAL_MS ms"))
                }
                return@collect
            }
            lote += frame
            if (lote.size < FRAMES_POR_ENVIO) return@collect

            val crudo = ShortArray(lote.sumOf { it.size })
            var i = 0
            for (f in lote) { f.copyInto(crudo, i); i += f.size }
            lote.clear()

            val pico = crudo.maxOfOrNull { kotlin.math.abs(it.toInt()) } ?: 0
            if (pico > UMBRAL_VOZ) {
                val ahora = System.currentTimeMillis()
                ultimaActividad.set(ahora)
                // Mientras Jarvis habla, lo que entra por el microfono es en
                // buena parte ella misma: cronometrar desde ahi daria una
                // latencia falsa de milisegundos. El audio se le sigue
                // mandando igual —el barge-in lo decide el VAD del servidor,
                // no nosotros—; lo unico que se pausa es el cronometro.
                if (!hablando.get()) {
                    tUltimaVoz.set(ahora)
                    esperandoRespuesta.set(true)
                }
            }

            // El analisis va sobre el audio crudo. La ganancia multiplica
            // agudos y graves por igual, asi que no cambiaria la proporcion,
            // pero medir antes deja el numero comparable entre dispositivos.
            banda.observar(crudo)
            banda.veredicto()?.let {
                alEvento(Voz.Nota(it + " · ganancia x" + "%.1f".format(ganancia.factor())))
            }

            val muestras = ganancia.aplicar(crudo)

            // Si la red se atasca, OkHttp acumula en memoria sin quejarse.
            // Soltar audio viejo es preferible a hablarle al modelo con diez
            // segundos de retraso, y muy preferible a quedarnos sin memoria.
            // Pero hay que decirlo: audio descartado a mitad de una frase es
            // una transcripcion rota, y sin el aviso parece cosa del modelo.
            if (ws.queueSize() > TOPE_COLA_BYTES) {
                if (descartados++ % 50 == 0) {
                    alEvento(Voz.Nota("red lenta: se esta descartando audio"))
                }
                return@collect
            }
            ws.send(aBytes(muestras))
        }
    }

    private companion object {
        const val FRAMES_POR_ENVIO = 1
        const val ESPERA_LISTO_MS = 15_000L
        const val SILENCIO_MS = 40_000L
        const val UMBRAL_VOZ = 500
        const val TOPE_COLA_BYTES = 256L * 1024
        /**
         * Cuanto audio se tira al empezar a bombear el microfono.
         *
         * Al levantar SCO el enlace suelta un ruido de medio segundo largo. El
         * VAD del puente lo tomaba por una frase y el modelo contestaba a un
         * chasquido: en los logs, "La tripleta mejor" -> "Si, estamos en
         * tripleta y mejorando", en 4 de 7 sesiones. Medio segundo tirado no se
         * nota —nadie habla antes de ver "Escuchando"— y ese ruido si.
         */
        const val DESCARTE_INICIAL_MS = 500L
        /**
         * Cuanto se le da a la camara para quedar lista antes de abrir la voz.
         * Corto a proposito: es un preparativo, no un requisito, y cada
         * segundo aqui es un segundo mirando "Preparando..." sin poder hablar.
         */
        const val PREPARAR_CAMARA_MS = 4_000L
        /**
         * Cuanto se espera tras cerrar el enlace de llamada antes de disparar:
         * lo que tarda el Bluetooth en soltar SCO y darle el ancho a la camara.
         */
        const val SOLTAR_LLAMADA_MS = 600L
    }
}

/**
 * Dos pitidos cortos a la tasa del altavoz: el "ya estoy mirando" que suena en
 * los lentes cuando Jarvis pide la foto. Suaves en los bordes para que no
 * chasqueen.
 */
private val PITIDO_CAPTURA: ShortArray = run {
    val pitido = TASA_SALIDA * 70 / 1000
    val pausa = TASA_SALIDA * 50 / 1000
    val borde = TASA_SALIDA * 8 / 1000
    ShortArray(pitido * 2 + pausa) { i ->
        val j = when {
            i < pitido -> i
            i >= pitido + pausa -> i - pitido - pausa
            else -> return@ShortArray 0
        }
        val envolvente = minOf(1.0, j.toDouble() / borde, (pitido - j).toDouble() / borde)
        (kotlin.math.sin(2 * Math.PI * 1320 * i / TASA_SALIDA) * 5000 * envolvente).toInt().toShort()
    }
}

/** PCM 16-bit little-endian del puente a muestras. */
private fun aMuestras(bytes: ByteString): ShortArray {
    val crudo = bytes.toByteArray()
    val muestras = ShortArray(crudo.size / 2)
    ByteBuffer.wrap(crudo).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(muestras)
    return muestras
}

/** Muestras a PCM 16-bit little-endian para el puente. */
private fun aBytes(muestras: ShortArray): ByteString {
    val buffer = ByteBuffer.allocate(muestras.size * 2).order(ByteOrder.LITTLE_ENDIAN)
    buffer.asShortBuffer().put(muestras)
    return buffer.array().toByteString()
}
