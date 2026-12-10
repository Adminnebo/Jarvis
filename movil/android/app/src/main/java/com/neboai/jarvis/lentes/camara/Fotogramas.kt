package com.neboai.jarvis.lentes.camara

import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.media.Image
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaFormat
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.os.SystemClock
import android.util.Log
import com.meta.wearable.dat.camera.types.VideoFrame
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Fotos sacadas del video de los lentes, sin `capturePhoto`.
 *
 * Con el audio de llamada abierto (la sesion de voz), `capturePhoto` tarda
 * hasta agotar el tope de 10 s del SDK: la foto viaja en una rafaga que el
 * Bluetooth ocupado por HFP no deja pasar a tiempo. El video, en cambio, sigue
 * llegando. Asi que se decodifica el HEVC del stream y, cuando se pide una
 * foto, se toma la mas nitida de los fotogramas que llegan justo despues.
 *
 * El troceo en unidades NAL, el cache de la configuracion, la activacion en el
 * primer fotograma clave y la preferencia por un decodificador por software
 * estan copiados de `HevcDecoder` del ejemplo CameraAccess de Meta, que a su
 * vez copia al decodificador interno del SDK. Lo unico distinto es la salida:
 * alli se pinta en una Surface y aqui se lee como imagen YUV.
 */
internal class Fotogramas {

    private class Trozo(
        val datos: ByteBuffer,
        val desde: Int,
        val tamano: Int,
        val tiempoUs: Long,
        val clave: Boolean,
        val configuracion: Boolean,
    ) {
        val flags: Int
            get() {
                var f = 0
                if (clave) f = f or MediaCodec.BUFFER_FLAG_KEY_FRAME
                if (configuracion) f = f or MediaCodec.BUFFER_FLAG_CODEC_CONFIG
                return f
            }
    }

    /**
     * Una foto pedida. [desdePts] es el ultimo fotograma que habia llegado al
     * telefono al pedirla: solo vale ese o uno posterior. Mientras llegan los
     * candidatos se guarda el mas nitido; lo protege el propio objeto.
     */
    private class Pedido(val desdePts: Long) {
        val foto = CompletableDeferred<Foto>()
        val primero = CompletableDeferred<Unit>()
        var vistos = 0
        var mejor: ByteArray? = null
        var mejorNitidez = -1.0
        var ancho = 0
        var alto = 0
        var atraso = -1L
        var cola = -1L
    }

    @Volatile private var codec: MediaCodec? = null
    @Volatile private var hilo: HandlerThread? = null
    private val entrada = LinkedBlockingQueue<Trozo>(CAPACIDAD)
    @Volatile private var formato: MediaFormat? = null
    @Volatile private var configCacheada: ByteBuffer? = null
    @Volatile private var activo = false
    @Volatile private var primeraEntrada = true
    @Volatile private var vioClave = false
    @Volatile private var pedido: Pedido? = null
    @Volatile private var ultimoPts = Long.MIN_VALUE

    // Contadores para el diagnostico: si una foto no sale, dicen si falto
    // video de los lentes o fallo el decodificador.
    // Cuanto va atrasado el video. El pts de cada fotograma es el reloj de los
    // lentes; comparado con la hora de llegada al telefono da un desfase que
    // incluye una constante desconocida (los relojes no coinciden), asi que se
    // toma el menor desfase visto como "sin atraso" y lo que pase de ahi es la
    // cola que se fue armando en el camino. Es un minimo: si el enlace ya iba
    // atrasado desde el primer fotograma, esa parte no se ve.
    @Volatile private var desfaseMinimo = Long.MAX_VALUE
    @Volatile private var colaActual = -1L

    /** El atraso del ultimo fotograma que llego, en ms. -1 si todavia no llego ninguno. */
    fun colaActualMs(): Long = colaActual

    @Volatile private var recibidos = 0L
    @Volatile private var decodificados = 0L
    @Volatile private var ultimaLlegada = 0L

    /** Una linea para el mensaje de fallo, que llega hasta los logs del puente. */
    /** Cierto si el stream no ha entregado ni un fotograma. */
    fun sinDatos(): Boolean = recibidos == 0L

    fun diagnostico(): String {
        val hace = if (ultimaLlegada == 0L) "nunca" else "${SystemClock.elapsedRealtime() - ultimaLlegada} ms"
        return "video recibido $recibidos, decodificado $decodificados, ultimo fotograma hace $hace, " +
            "decodificador ${if (codec == null) "sin crear" else if (activo) "activo" else "inactivo"}, " +
            "video atrasado ~$colaActual ms"
    }

    /** Cuando llego al telefono cada fotograma, por su pts, para medir el atraso al decodificarlo. */
    private val llegadas = object : LinkedHashMap<Long, Long>(64, 0.75f, false) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<Long, Long>?) = size > 120
    }

    /** Un frame del stream. Solo sirven los comprimidos (HEVC). */
    fun alimentar(frame: VideoFrame) {
        if (!frame.isCompressed) return
        val datos = ByteArray(frame.buffer.remaining()).also { frame.buffer.duplicate().get(it) }
        if (datos.isEmpty()) return
        if (formato == null) preparar(frame.width, frame.height)
        val llegada = SystemClock.elapsedRealtime()
        synchronized(llegadas) { llegadas[frame.presentationTimeUs] = llegada }
        // Si el reloj de los lentes volvio atras (el stream se reinicio), el
        // desfase de referencia ya no vale.
        if (ultimoPts != Long.MIN_VALUE && frame.presentationTimeUs < ultimoPts - 1_000_000) {
            desfaseMinimo = Long.MAX_VALUE
        }
        val desfase = llegada - frame.presentationTimeUs / 1000
        if (desfase < desfaseMinimo) desfaseMinimo = desfase
        colaActual = desfase - desfaseMinimo
        ultimoPts = frame.presentationTimeUs
        recibidos++
        ultimaLlegada = llegada

        val buffer = ByteBuffer.wrap(datos)
        val copia = datos.copyOf()
        val prefijo = BooleanArray(3)
        var i = buscarNal(copia, 0, datos.size, prefijo)
        while (i < datos.size) {
            val tipo = tipoNal(copia, i)
            val clave = esIrap(tipo)
            val config = tipo == 32 || tipo == 33 || tipo == 34
            if (config) {
                configCacheada = clonar(buffer)
            } else if (clave) {
                if (!activo) {
                    activo = true
                    configCacheada?.let { encolarConfiguracion(it) }
                }
                vioClave = true
            }
            encolar(Trozo(clonar(buffer), i, buffer.capacity(), frame.presentationTimeUs, clave, config))
            i = buscarNal(copia, i + 1, datos.size, prefijo)
        }
    }

    /**
     * Una foto de lo que hay delante ahora, como JPEG.
     *
     * Solo cuentan los fotogramas que llegaron al telefono al pedirla o
     * despues: los anteriores son lo que habia delante hace unos segundos si
     * el decodificador va atrasado, y Jarvis describia la foto de antes. De
     * esos se miran hasta [CANDIDATOS] (o los que lleguen en [VENTANA_MS]) y
     * se queda el mas nitido: a 360x640 un fotograma movido por la cabeza
     * vuelve ilegible el texto, y uno quieto a veces se lee.
     *
     * Null si no llega ninguno en [esperaMs].
     */
    suspend fun siguiente(esperaMs: Long): Foto? {
        val nuevo = Pedido(ultimoPts)
        pedido = nuevo
        val foto = withTimeoutOrNull(esperaMs) {
            nuevo.primero.await()
            withTimeoutOrNull(VENTANA_MS) { nuevo.foto.await() } ?: armar(nuevo)
        }
        if (pedido === nuevo) pedido = null
        return foto
    }

    fun detener() {
        activo = false
        entrada.clear()
        runCatching { codec?.stop() }
        runCatching { codec?.release() }
        codec = null
        hilo?.quit()
        hilo = null
        primeraEntrada = true
        vioClave = false
        configCacheada = null
        formato = null
        pedido?.foto?.cancel()
        pedido = null
        ultimoPts = Long.MIN_VALUE
        desfaseMinimo = Long.MAX_VALUE
        colaActual = -1L
        synchronized(llegadas) { llegadas.clear() }
    }

    private fun preparar(ancho: Int, alto: Int) {
        formato = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_HEVC, ancho, alto).apply {
            setInteger(MediaFormat.KEY_FRAME_RATE, 30)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
            setInteger(MediaFormat.KEY_BIT_RATE, 750_000)
            // Salida legible como Image (YUV_420_888), no pintada en una Surface.
            setInteger(
                MediaFormat.KEY_COLOR_FORMAT,
                MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible,
            )
        }
        runCatching { codec = crearDecodificador() }
            .onFailure { Log.e(TAG, "no pude crear el decodificador HEVC: ${it.message}") }
    }

    private fun encolarConfiguracion(buffer: ByteBuffer) {
        val copia = ByteBuffer.allocate(buffer.capacity()).apply {
            buffer.rewind(); put(buffer); flip(); buffer.rewind()
        }.array()
        val prefijo = BooleanArray(3)
        var i = buscarNal(copia, 0, buffer.limit(), prefijo)
        while (i < buffer.limit()) {
            val tipo = tipoNal(copia, i)
            val clave = esIrap(tipo)
            val config = tipo == 32 || tipo == 33 || tipo == 34
            if (config) configCacheada = clonar(buffer) else if (clave) vioClave = true
            encolar(Trozo(clonar(buffer), i, buffer.capacity(), 0, clave, config))
            i = buscarNal(copia, i + 1, buffer.limit(), prefijo)
        }
    }

    private fun encolar(trozo: Trozo) {
        if (!activo) return
        if (!trozo.configuracion && !vioClave) return
        if (primeraEntrada) {
            primeraEntrada = false
            activar()
        }
        if (entrada.remainingCapacity() == 0) {
            // Se vuelve a activar con el proximo fotograma clave.
            Log.w(TAG, "cola del decodificador llena")
            activo = false
            return
        }
        entrada.offer(trozo)
    }

    /** Uno por software, como el ejemplo: hay decodificadores de fabricante que rompen este stream. */
    private fun crearDecodificador(): MediaCodec {
        val mime = MediaFormat.MIMETYPE_VIDEO_HEVC
        val software = MediaCodecList(MediaCodecList.ALL_CODECS).codecInfos.firstOrNull { info ->
            !info.isEncoder && info.isSoftwareOnly && info.name !in BLOQUEADOS &&
                info.supportedTypes.any { it.equals(mime, ignoreCase = true) }
        }?.name
        return if (software != null) MediaCodec.createByCodecName(software)
        else MediaCodec.createDecoderByType(mime)
    }

    private fun activar() {
        val decodificador = codec ?: return
        try {
            hilo?.quit()
            val nuevo = HandlerThread("Fotogramas", Process.THREAD_PRIORITY_VIDEO).also { it.start() }
            hilo = nuevo
            decodificador.reset()
            decodificador.configure(formato, null, null, 0)
            decodificador.setCallback(object : MediaCodec.Callback() {
                override fun onInputBufferAvailable(codec: MediaCodec, index: Int) = alEntrar(codec, index)
                override fun onOutputBufferAvailable(codec: MediaCodec, index: Int, info: MediaCodec.BufferInfo) =
                    alSalir(codec, index, info)
                override fun onError(codec: MediaCodec, e: MediaCodec.CodecException) {
                    Log.e(TAG, "error del decodificador: ${e.message}")
                }
                override fun onOutputFormatChanged(codec: MediaCodec, format: MediaFormat) {}
            }, Handler(nuevo.looper))
            decodificador.start()
        } catch (e: Throwable) {
            Log.e(TAG, "no pude activar el decodificador: ${e.message}")
        }
    }

    private fun alEntrar(codec: MediaCodec, index: Int) {
        var encolado = false
        try {
            val destino = codec.getInputBuffer(index)
            val trozo = entrada.poll(1, TimeUnit.SECONDS)
            if (trozo == null || destino == null || !activo) {
                codec.queueInputBuffer(index, 0, 0, 0, 0)
                encolado = true
                return
            }
            trozo.datos.rewind()
            destino.clear()
            destino.put(trozo.datos)
            destino.flip()
            val tamano = minOf(trozo.tamano, destino.limit() - trozo.desde)
            codec.queueInputBuffer(index, trozo.desde, tamano, trozo.tiempoUs, trozo.flags)
            encolado = true
        } catch (e: Throwable) {
            Log.e(TAG, "error de entrada: ${e.message}")
            activo = false
        } finally {
            if (!encolado) runCatching { codec.queueInputBuffer(index, 0, 0, 0, 0) }
        }
    }

    private fun alSalir(codec: MediaCodec, index: Int, info: MediaCodec.BufferInfo) {
        try {
            if (info.size > 0) decodificados++
            val espera = pedido
            if (espera != null && activo && info.size > 0 && info.presentationTimeUs >= espera.desdePts) {
                codec.getOutputImage(index)?.use { imagen ->
                    val (nv21, ancho, alto) = aNv21(imagen)
                    val puntaje = nitidez(nv21, ancho, alto)
                    val llegada = synchronized(llegadas) { llegadas[info.presentationTimeUs] }
                    val listo = synchronized(espera) {
                        if (puntaje > espera.mejorNitidez) {
                            espera.mejor = nv21
                            espera.mejorNitidez = puntaje
                            espera.ancho = ancho
                            espera.alto = alto
                            espera.atraso = llegada?.let { SystemClock.elapsedRealtime() - it } ?: -1L
                            espera.cola = llegada?.let { (it - info.presentationTimeUs / 1000) - desfaseMinimo } ?: -1L
                        }
                        espera.vistos++
                        espera.vistos >= CANDIDATOS
                    }
                    espera.primero.complete(Unit)
                    if (listo) {
                        armar(espera)
                        if (pedido === espera) pedido = null
                    }
                }
            }
        } catch (e: Throwable) {
            Log.e(TAG, "no pude convertir el fotograma: ${e.message}")
        } finally {
            runCatching { codec.releaseOutputBuffer(index, false) }
        }
    }

    /** El mejor candidato a JPEG, una sola vez aunque lo pidan los dos lados. */
    private fun armar(pedido: Pedido): Foto? = synchronized(pedido) {
        if (pedido.foto.isCompleted) return@synchronized runCatching { pedido.foto.getCompleted() }.getOrNull()
        val nv21 = pedido.mejor ?: return@synchronized null
        val t0 = System.currentTimeMillis()
        val salida = ByteArrayOutputStream()
        YuvImage(nv21, ImageFormat.NV21, pedido.ancho, pedido.alto, null)
            .compressToJpeg(Rect(0, 0, pedido.ancho, pedido.alto), CALIDAD_JPEG, salida)
        val foto = Foto(salida.toByteArray(), pedido.ancho, pedido.alto, System.currentTimeMillis() - t0, pedido.atraso, pedido.cola)
        Log.i(TAG, "fotograma elegido entre ${pedido.vistos}, nitidez ${pedido.mejorNitidez.toInt()}")
        pedido.foto.complete(foto)
        foto
    }

    /** YUV_420_888 a NV21. Devuelve el arreglo y las medidas (pares). */
    private fun aNv21(imagen: Image): Triple<ByteArray, Int, Int> {
        val recorte = imagen.cropRect
        val ancho = recorte.width() and 1.inv()
        val alto = recorte.height() and 1.inv()
        val nv21 = ByteArray(ancho * alto * 3 / 2)
        val (y, u, v) = imagen.planes

        val bufY = y.buffer
        for (fila in 0 until alto) {
            val base = (recorte.top + fila) * y.rowStride + recorte.left * y.pixelStride
            if (y.pixelStride == 1) {
                bufY.position(base)
                bufY.get(nv21, fila * ancho, ancho)
            } else {
                for (col in 0 until ancho) nv21[fila * ancho + col] = bufY.get(base + col * y.pixelStride)
            }
        }
        var pos = ancho * alto
        for (fila in 0 until alto / 2) {
            val filaU = (recorte.top / 2 + fila) * u.rowStride
            val filaV = (recorte.top / 2 + fila) * v.rowStride
            for (col in 0 until ancho / 2) {
                nv21[pos++] = v.buffer.get(filaV + (recorte.left / 2 + col) * v.pixelStride)
                nv21[pos++] = u.buffer.get(filaU + (recorte.left / 2 + col) * u.pixelStride)
            }
        }
        return Triple(nv21, ancho, alto)
    }

    /**
     * Cuanto detalle fino tiene el fotograma: energia del laplaciano sobre la
     * luminancia, en la zona central y saltando pixeles. Un fotograma movido
     * tiene los bordes corridos y da un numero mucho menor. Solo sirve para
     * comparar fotogramas de la misma rafaga, no como medida absoluta.
     */
    private fun nitidez(nv21: ByteArray, ancho: Int, alto: Int): Double {
        val x0 = ancho / 5
        val x1 = ancho - x0
        val y0 = alto / 5
        val y1 = alto - y0
        var suma = 0L
        var n = 0
        var y = maxOf(y0, 2)
        while (y < y1 - 2) {
            val fila = y * ancho
            var x = maxOf(x0, 2)
            while (x < x1 - 2) {
                val c = nv21[fila + x].toInt() and 0xFF
                val lap = 4 * c -
                    (nv21[fila + x - 2].toInt() and 0xFF) -
                    (nv21[fila + x + 2].toInt() and 0xFF) -
                    (nv21[fila - 2 * ancho + x].toInt() and 0xFF) -
                    (nv21[fila + 2 * ancho + x].toInt() and 0xFF)
                suma += (lap * lap).toLong()
                n++
                x += 3
            }
            y += 3
        }
        return if (n == 0) 0.0 else suma.toDouble() / n
    }

    // --- Unidades NAL, igual que el ejemplo de Meta ---

    private fun buscarNal(datos: ByteArray, inicio: Int, fin: Int, prefijo: BooleanArray): Int {
        val largo = fin - inicio
        if (largo == 0) return fin
        when {
            prefijo[0] -> { limpiar(prefijo); return inicio - 3 }
            largo > 1 && prefijo[1] && datos[inicio].toInt() == 1 -> { limpiar(prefijo); return inicio - 2 }
            largo > 2 && prefijo[2] && datos[inicio].toInt() == 0 && datos[inicio + 1].toInt() == 1 -> {
                limpiar(prefijo); return inicio - 1
            }
        }
        val limite = fin - 1
        var i = inicio + 2
        while (i < limite) {
            if ((datos[i].toInt() and 0xFE) != 0) {
                // aqui no empieza ningun prefijo
            } else if (datos[i - 2].toInt() == 0 && datos[i - 1].toInt() == 0 && datos[i].toInt() == 1) {
                limpiar(prefijo)
                return i - 2
            } else {
                i -= 2
            }
            i += 3
        }
        prefijo[0] = if (largo > 2) {
            datos[fin - 3].toInt() == 0 && datos[fin - 2].toInt() == 0 && datos[fin - 1].toInt() == 1
        } else if (largo == 2) {
            prefijo[2] && datos[fin - 2].toInt() == 0 && datos[fin - 1].toInt() == 1
        } else {
            prefijo[1] && datos[fin - 1].toInt() == 1
        }
        prefijo[1] = if (largo > 1) datos[fin - 2].toInt() == 0 && datos[fin - 1].toInt() == 0
                     else prefijo[2] && datos[fin - 1].toInt() == 0
        prefijo[2] = datos[fin - 1].toInt() == 0
        return fin
    }

    private fun limpiar(prefijo: BooleanArray) { prefijo[0] = false; prefijo[1] = false; prefijo[2] = false }

    private fun tipoNal(datos: ByteArray, desde: Int): Int =
        if (desde + 3 >= datos.size) -1 else (datos[desde + 3].toInt() and 0x7E) shr 1

    /** Cualquier IRAP (BLA, IDR, CRA): hay codificadores que solo mandan CRA. */
    private fun esIrap(tipo: Int) = tipo in 16..21

    private fun clonar(original: ByteBuffer): ByteBuffer {
        val clon = if (original.isDirect) ByteBuffer.allocateDirect(original.capacity())
                   else ByteBuffer.allocate(original.capacity())
        original.rewind(); clon.put(original); original.rewind(); clon.flip()
        return clon
    }

    private companion object {
        const val TAG = "JarvisLentes"
        const val CAPACIDAD = 100
        /** Alta a proposito: a esta resolucion los artefactos del JPEG se comen las letras. */
        const val CALIDAD_JPEG = 95
        /** Fotogramas que se comparan por foto: a 15 fps, un tercio de segundo. */
        const val CANDIDATOS = 5
        /** Tope desde el primer candidato, por si llegan menos fotogramas de los esperados. */
        const val VENTANA_MS = 700L
        val BLOQUEADOS = setOf("OMX.Exynos.hevc.dec", "c2.mtk.hevc.decoder")
    }
}
