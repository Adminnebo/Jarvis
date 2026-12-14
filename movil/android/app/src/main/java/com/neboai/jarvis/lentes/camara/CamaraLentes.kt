package com.neboai.jarvis.lentes.camara

import android.content.Context
import android.util.Log
import com.meta.wearable.dat.camera.Camera
import com.meta.wearable.dat.camera.Stream
import com.meta.wearable.dat.camera.addCamera
import com.meta.wearable.dat.camera.types.PhotoData
import com.meta.wearable.dat.camera.types.StreamConfiguration
import com.meta.wearable.dat.camera.types.StreamState
import com.meta.wearable.dat.camera.types.VideoQuality
import com.meta.wearable.dat.core.Wearables
import com.meta.wearable.dat.core.selectors.AutoDeviceSelector
import com.meta.wearable.dat.core.session.DeviceSession
import com.meta.wearable.dat.core.session.DeviceSessionState
import com.meta.wearable.dat.core.types.Permission
import com.meta.wearable.dat.core.types.PermissionStatus
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/** No se pudo sacar la foto. El mensaje va tal cual al modelo y a la pantalla. */
class FotoFallida(mensaje: String) : Exception(mensaje)

/** Una foto lista para mandar: JPEG ya reducido. */
class Foto(
    val jpeg: ByteArray,
    val ancho: Int,
    val alto: Int,
    val ms: Long,
    /** Solo fotos del video: cuanto llevaba el fotograma en el telefono antes de decodificarse. -1 si no aplica. */
    val atrasoMs: Long = -1,
    /** Solo fotos del video: cuanto venia atrasado el fotograma desde los lentes (minimo medido). -1 si no aplica. */
    val colaMs: Long = -1,
)

/**
 * La camara de los lentes, a traves del Meta Wearables Device Access Toolkit.
 *
 * Una sola cosa: sacar una foto cuando se pide, lo mas rapido posible. Hay dos
 * caminos y se prueban en este orden:
 *
 * 1. **Un fotograma del video** ([Fotogramas]). El stream se decodifica todo
 *    el tiempo y la foto es el siguiente fotograma que sale: tarda lo que un
 *    fotograma. Es el camino que funciona con la voz abierta.
 * 2. **`capturePhoto` del SDK**, solo si el video no entrega nada a tiempo.
 *    Mas resolucion, pero con el audio de llamada abierto agota el tope de
 *    10 s del SDK: el Bluetooth ocupado por HFP no deja pasar la foto.
 *
 * Sesion, camara, stream y decodificador viven a nivel de proceso y no se
 * sueltan despues de cada foto: en el repo del SDK se reporta (#138) que
 * cerrar el stream y abrir otro en el mismo proceso deja el canal roto hasta
 * reiniciar la app. Por eso las instancias de esta clase comparten estado: la
 * del boton de prueba y la de la sesion de voz son la misma camara.
 *
 * Todo lo que llega del SDK que no es una foto se convierte en [FotoFallida]
 * con un mensaje que se entienda en voz alta, porque ese mensaje termina leido
 * por Jarvis.
 */
class CamaraLentes(contexto: Context) {

    private val app = contexto.applicationContext

    /**
     * Deja la sesion abierta y la camara agregada, sin transmitir, y el
     * permiso de camara consultado.
     *
     * Existe por una regla de Meta: si se usa el microfono por HFP junto con
     * la camara, la camara tiene que estar agregada a la sesion **antes** de
     * abrir HFP y el stream arrancar **despues**, o el audio puede fallar sin
     * avisar. Por eso la sesion de voz llama esto antes de abrir el enlace con
     * los lentes, y [encender] despues. El permiso tambien se consulta aqui: con
     * HFP abierto la consulta agota su tiempo.
     *
     * Devuelve null si quedo lista, o el motivo si no.
     */
    suspend fun preparar(): String? = candado.withLock {
        try {
            verificarAcceso()
            agregarCamara(sesionLista())
            null
        } catch (e: FotoFallida) {
            e.message
        }
    }

    /**
     * Deja el stream transmitiendo y decodificandose, para que la foto salga
     * al instante cuando se pida en vez de pagar el arranque en ese momento.
     * Devuelve null si quedo, o el motivo si no.
     */
    suspend fun encender(): String? = candado.withLock {
        try {
            verificarAcceso()
            streamTransmitiendo()
            null
        } catch (e: FotoFallida) {
            e.message
        }
    }

    /**
     * Saca una foto y la devuelve como JPEG.
     *
     * [conAudio] va en true desde la sesion de voz: con HFP abierto
     * capturePhoto falla siempre (agota sus 10 s, dos veces), asi que no se
     * intenta. Se espera mas al video y, si no llega, se falla rapido y con el
     * diagnostico en el mensaje, que termina en los logs del puente.
     */
    suspend fun foto(conAudio: Boolean = false): Foto = candado.withLock {
        val t0 = System.currentTimeMillis()
        verificarAcceso()
        val stream = streamTransmitiendo()
        val espera = if (conAudio) ESPERA_FOTOGRAMA_CON_AUDIO_MS else ESPERA_FOTOGRAMA_MS

        fotogramas?.siguiente(espera)?.let { cuadro ->
            val ms = System.currentTimeMillis() - t0
            Log.i(TAG, "foto del video: ${cuadro.ancho}x${cuadro.alto}, ${cuadro.jpeg.size / 1024} KB en $ms ms, atraso ${cuadro.atrasoMs} ms")
            return@withLock Foto(cuadro.jpeg, cuadro.ancho, cuadro.alto, ms, cuadro.atrasoMs, cuadro.colaMs)
        }
        val diagnostico = "${fotogramas?.diagnostico() ?: "sin decodificador"}, stream ${stream.state.value}" +
            (errorDelStream?.let { ", error del stream: $it" } ?: "")
        Log.w(TAG, "el video no entrego fotograma en $espera ms: $diagnostico")
        if (conAudio) {
            throw FotoFallida("La camara de los lentes no mando video en ${espera / 1000} segundos ($diagnostico)")
        }

        calentarYCapturar(stream, t0, INTENTOS_FOTO)
    }

    /**
     * La foto al momento: `capturePhoto` del SDK, que dispara en el instante
     * del pedido y a mas resolucion que el video. El video, con el audio de
     * llamada abierto, llega segundos tarde y hacia describir lo que habia
     * antes.
     *
     * Solo sale con el audio de llamada cerrado: con HFP abierto agota el tope
     * del SDK. Por eso la sesion de voz suelta el enlace antes de llamar esto,
     * y un solo intento, para que la pausa del microfono tenga techo.
     */
    suspend fun fotoAlMomento(): Foto = candado.withLock {
        val t0 = System.currentTimeMillis()
        verificarAcceso()
        val stream = streamTransmitiendo()
        calentarYCapturar(stream, t0, 1)
    }

    /** Cuanto va atrasado ahora el video de los lentes, en ms (minimo medido). -1 si no hay datos. */
    fun colaDelVideoMs(): Long = fotogramas?.colaActualMs() ?: -1

    private suspend fun calentarYCapturar(stream: Stream, t0: Long, intentos: Int): Foto {
        // Disparar recien abierto el stream es lo que se reporta lento en el
        // SDK (#58): se le dan unos segundos antes. Con el stream ya andando no
        // se espera nada.
        withTimeoutOrNull(ESPERA_PRIMER_FRAME_MS) { primerFrame?.await() }
        val calentando = CALENTAMIENTO_MS - (System.currentTimeMillis() - transmitiendoDesde)
        if (calentando > 0) delay(calentando)

        // El nombre del error y los milisegundos del intento van en el
        // mensaje: un CaptureFailed a los ~10 000 ms es el tope del SDK (la
        // foto no volvio); uno rapido es que volvio vacia.
        var fallo: String? = null
        for (intento in 1..intentos) {
            val tIntento = System.currentTimeMillis()
            var datos: PhotoData? = null
            stream.capturePhoto()
                .onSuccess { datos = it }
                .onFailure { error, _ ->
                    fallo = "${error.description} (${error::class.simpleName}, " +
                        "intento $intento, ${System.currentTimeMillis() - tIntento} ms)"
                }
            val tomada = datos
            if (tomada != null) {
                Log.i(TAG, "capturePhoto en el intento $intento: ${System.currentTimeMillis() - tIntento} ms")
                return withContext(Dispatchers.Default) { comprimir(tomada, t0) }
            }
            Log.w(TAG, "capturePhoto fallo: $fallo; stream ${stream.state.value}")
            if (stream.state.value != StreamState.STREAMING) break
        }
        val delStream = errorDelStream?.let { "; el stream reporto: $it" } ?: ""
        throw FotoFallida("Los lentes no pudieron sacar la foto: ${fallo ?: "sin detalle"}$delStream")
    }

    /**
     * El permiso de camara lo concede Meta AI y la consulta viaja a los
     * lentes. Una vez concedido no se vuelve a preguntar: con el audio de
     * llamada abierto esa consulta agota su tiempo (10 s) y tumbaba la foto
     * antes de intentarla. Si Meta AI lo revoca, falla el stream y se ve igual.
     */
    private suspend fun verificarAcceso() {
        if (!iniciado) throw FotoFallida("El SDK de los lentes no esta iniciado.")
        if (permisoConcedido) return
        var estado: PermissionStatus? = null
        var fallo: String? = null
        Wearables.checkPermissionStatus(Permission.CAMERA)
            .onSuccess { estado = it }
            .onFailure { error, _ -> fallo = error.description }
        if (estado != PermissionStatus.Granted) {
            throw FotoFallida(
                fallo?.let { "No pude consultar el permiso de camara: $it" }
                    ?: "La app no tiene permiso para usar la camara de los lentes. Hay que darlo desde la pantalla de la app."
            )
        }
        permisoConcedido = true
    }

    /** El stream transmitiendo: el que ya estaba abierto, o uno que arranca ahora. */
    private suspend fun streamTransmitiendo(): Stream {
        val stream = agregarCamara(sesionLista()).stream
        if (stream.state.value == StreamState.STREAMING && dren != null) return stream

        // Los frames se leen mientras viva el stream: alimentan el
        // decodificador de las fotos, y el primero es la senal de que el canal
        // ya lleva datos. Los errores del stream tambien se escuchan, como en
        // el ejemplo de Meta: el ultimo va en el mensaje si la foto falla.
        if (dren == null) {
            val llegada = CompletableDeferred<Unit>()
            val decodificador = Fotogramas()
            primerFrame = llegada
            fotogramas = decodificador
            errorDelStream = null
            dren = alcance.launch {
                launch {
                    stream.videoStream.collect {
                        llegada.complete(Unit)
                        decodificador.alimentar(it)
                    }
                }
                launch {
                    stream.errorStream.collect {
                        errorDelStream = it.description
                        Log.w(TAG, "error del stream: ${it.description}")
                    }
                }
            }
        }

        val estadoInicial = stream.state.value
        when (stream.state.value) {
            StreamState.CLOSED -> {
                soltarCamara()
                throw FotoFallida("La camara de los lentes se cerro. Vuelve a intentarlo.")
            }
            StreamState.PAUSED ->
                throw FotoFallida("La camara esta en pausa desde los lentes.")
            StreamState.STOPPED, StreamState.STOPPING -> {
                var falloArranque: String? = null
                stream.start().onFailure { error, _ -> falloArranque = error.description }
                falloArranque?.let { throw FotoFallida("La camara de los lentes no arranco: $it") }
            }
            else -> Unit
        }

        val arranco = withTimeoutOrNull(ESPERA_STREAM_MS) {
            stream.state.first { it == StreamState.STREAMING }
        }
        if (arranco == null) {
            // Todo el detalle en el mensaje: sube al puente y queda en sus
            // logs. Sin esto, "no empezo a transmitir" no distingue unos
            // lentes ocupados por Meta AI de un canal que quedo roto.
            val detalle = "estado $estadoInicial -> ${stream.state.value}, sesion " +
                (if (sesionReusada) "reusada" else "nueva") + ", " +
                (fotogramas?.diagnostico() ?: "sin decodificador") +
                (errorDelStream?.let { ", error del stream: $it" } ?: "")
            // Si el canal nunca trajo nada, la sesion con los lentes se suelta:
            // reabrir el stream en la misma sesion no lo arregla (SDK 0.9),
            // pero el intento siguiente arranca con una sesion limpia.
            if (fotogramas?.sinDatos() != false) {
                Log.w(TAG, "stream sin datos: se suelta la sesion con los lentes")
                soltarCamara()
                runCatching { sesion?.stop() }
                sesion = null
            }
            throw FotoFallida(
                "La camara de los lentes no empezo a transmitir en ${ESPERA_STREAM_MS / 1000} segundos ($detalle)"
            )
        }
        transmitiendoDesde = System.currentTimeMillis()
        Log.i(TAG, "camara de los lentes transmitiendo")
        return stream
    }

    private suspend fun sesionLista(): DeviceSession {
        sesionReusada = false
        sesion?.let { actual ->
            val estado = withTimeoutOrNull(CONSULTA_ESTADO_MS) { actual.state.first() }
            if (estado == DeviceSessionState.STARTED) {
                sesionReusada = true
                return actual
            }
            // Se cerraron las patillas, Meta AI tomo los lentes o se cayo el
            // Bluetooth: una sesion parada no se reusa, se crea otra.
            Log.w(TAG, "sesion con los lentes en $estado: se crea otra")
            soltarCamara()
            runCatching { actual.stop() }
            sesion = null
        }

        var creada: DeviceSession? = null
        var fallo: String? = null
        Wearables.createSession(AutoDeviceSelector())
            .onSuccess { creada = it }
            .onFailure { error, _ -> fallo = error.description }
        val nueva = creada
            ?: throw FotoFallida("No pude conectar con los lentes: ${fallo ?: "no hay lentes disponibles"}")

        nueva.start()
        withTimeoutOrNull(ESPERA_SESION_MS) {
            nueva.state.first { it == DeviceSessionState.STARTED }
        } ?: run {
            runCatching { nueva.stop() }
            throw FotoFallida(
                "Los lentes no respondieron en ${ESPERA_SESION_MS / 1000} segundos. Revisa que esten puestos y con las patillas abiertas."
            )
        }
        sesion = nueva
        return nueva
    }

    private fun agregarCamara(actual: DeviceSession): Camera {
        camara?.let { return it }
        // Servicio en primer plano antes de agregar la camara y video
        // comprimido, como el ejemplo CameraAccess de Meta; es ademas lo que
        // decodifica [Fotogramas]. HIGH (720x1280) porque la foto sale del
        // video y a 360x640 no se lee texto chico: con el Bluetooth ocupado los
        // lentes bajan la calidad por su cuenta, asi que se pide el techo. El
        // bitrate lo fija el SDK igual para todas, no pide mas enlace.
        ServicioCamara.iniciar(app)
        var agregada: Camera? = null
        var fallo: String? = null
        actual.addCamera(
            StreamConfiguration(videoQuality = VideoQuality.HIGH, frameRate = FPS, compressVideo = true)
        )
            .onSuccess { agregada = it }
            .onFailure { error, _ -> fallo = error.description }
        val nueva = agregada
            ?: throw FotoFallida("No pude abrir la camara de los lentes: ${fallo ?: "sin detalle"}")
        camara = nueva
        return nueva
    }

    /** Solo cuando la sesion o la camara ya murieron: nunca con el stream sano. */
    private fun soltarCamara() {
        dren?.cancel()
        dren = null
        fotogramas?.detener()
        fotogramas = null
        primerFrame = null
        errorDelStream = null
        runCatching { camara?.close() }
        camara = null
    }

    /** La foto del SDK a JPEG reducido, con lo mismo que usa la del telefono (Jpeg.kt). */
    private fun comprimir(datos: PhotoData, t0: Long): Foto {
        val original = when (datos) {
            is PhotoData.Bitmap -> datos.bitmap
            is PhotoData.HEIC -> {
                val copia = datos.data.duplicate().apply { rewind() }
                decodificarConOrientacion(ByteArray(copia.remaining()).also { copia.get(it) })
            }
        } ?: throw FotoFallida("La foto llego de los lentes pero no se pudo abrir.")
        return aJpegReducido(original, t0)
    }

    companion object {
        private const val TAG = "JarvisLentes"

        @Volatile private var iniciado = false
        @Volatile private var permisoConcedido = false

        // Estado de la camara, uno por proceso. Lo protege [candado]: el boton
        // de prueba y la sesion de voz pueden pedir foto a la vez.
        private var sesion: DeviceSession? = null
        private var camara: Camera? = null
        private var dren: Job? = null
        private var fotogramas: Fotogramas? = null
        private var primerFrame: CompletableDeferred<Unit>? = null
        private var transmitiendoDesde = 0L
        @Volatile private var errorDelStream: String? = null
        /** Si la ultima foto reuso la sesion con los lentes o abrio una nueva. */
        @Volatile private var sesionReusada = false
        private val candado = Mutex()
        private val alcance = CoroutineScope(SupervisorJob() + Dispatchers.Default)

        /**
         * `Wearables.initialize` una sola vez por proceso, y solo con los
         * permisos de Bluetooth ya concedidos: el ejemplo de Meta lo hace en
         * ese orden y cualquier otra llamada al SDK antes de esto falla con
         * NOT_INITIALIZED.
         *
         * Con la Activity y no con el contexto de la aplicacion, como el
         * ejemplo: en el repo del SDK se reporta que inicializar desde la app
         * en vez de una Activity al frente da problemas con los lentes.
         */
        fun iniciar(contexto: Context) {
            if (iniciado) return
            synchronized(this) {
                if (iniciado) return
                Wearables.initialize(contexto)
                iniciado = true
            }
        }

        fun iniciado(): Boolean = iniciado

        /**
         * Si Meta AI ya le dio a la app el permiso de la camara de los lentes.
         * Para la configuracion inicial, sin audio de llamada abierto (con el
         * abierto esta consulta se agota). Null si no se pudo consultar.
         */
        suspend fun permisoDeCamara(): Boolean? {
            if (!iniciado) return null
            if (permisoConcedido) return true
            return try {
                var estado: PermissionStatus? = null
                var fallo = false
                Wearables.checkPermissionStatus(Permission.CAMERA)
                    .onSuccess { estado = it }
                    .onFailure { _, _ -> fallo = true }
                if (fallo) null else (estado == PermissionStatus.Granted).also { if (it) permisoConcedido = true }
            } catch (e: kotlinx.coroutines.CancellationException) {
                throw e
            } catch (e: Exception) {
                null
            }
        }

        const val LADO_MAXIMO = 1280
        const val CALIDAD_JPEG = 80
        /**
         * Valores validos del SDK: 2, 7, 15, 24 o 30. 15 y no 24: con el
         * bitrate fijo cada fotograma sale mejor, y el decodificador por
         * software tiene menos trabajo, que es lo que lo atrasaba.
         */
        const val FPS = 15
        const val ESPERA_SESION_MS = 10_000L
        const val ESPERA_STREAM_MS = 10_000L
        /**
         * Cuanto se espera un fotograma del video antes de caer a
         * capturePhoto. Cubre un fotograma clave, que el SDK pide cada 3 s, por
         * si el decodificador todavia no arranco.
         */
        const val ESPERA_FOTOGRAMA_MS = 4_000L
        /**
         * Con la voz abierta no hay respaldo, asi que se espera mas: al
         * retomar el video tras un rato quieto, los lentes tardan varios
         * segundos en volver a mandar fotogramas.
         */
        const val ESPERA_FOTOGRAMA_CON_AUDIO_MS = 9_000L
        const val ESPERA_PRIMER_FRAME_MS = 5_000L
        /** Cuanto transmite el stream antes del primer capturePhoto. */
        const val CALENTAMIENTO_MS = 4_000L
        const val INTENTOS_FOTO = 2
        const val CONSULTA_ESTADO_MS = 500L
    }
}
