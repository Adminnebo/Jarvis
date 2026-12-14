package com.neboai.jarvis.lentes.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch

/** Gemini sintetiza a 24 kHz. El microfono sube a 16; no son la misma tasa. */
const val TASA_SALIDA = 24_000

/**
 * Altavoz para la respuesta en vivo: recibe el audio a trozos segun llega del
 * puente y lo va sonando por la ruta de comunicacion, o sea por los lentes
 * mientras `RuteoLentes` los tenga elegidos.
 *
 * A diferencia de `Altavoz`, que reproduce un bloque ya completo, aqui el audio
 * llega en rafagas irregulares y hay que amortiguarlo. Dos numeros lo sostienen:
 *
 * - **Colchon de 2 s** en el `AudioTrack`. Gemini no manda a ritmo constante:
 *   suelta medio segundo de golpe y luego se calla. Con el buffer minimo eso es
 *   underrun, y un underrun se oye como un chasquido.
 * - **Pre-roll**: no empezamos a sonar hasta juntar un colchon inicial. Sin el,
 *   la primera silaba sale y el resto llega tarde. Es latencia que se siente,
 *   asi que el numero se mide en vez de estimarse: ver `PRERROLL_MS`.
 *
 * `interrumpir()` es el barge-in: si el usuario habla encima, hay que tirar el
 * audio en vuelo, no solo el que aun no se ha escrito. Por eso ademas de vaciar
 * la cola se hace `flush()` sobre lo que ya esta en el buffer del sistema.
 */
class AltavozEnVivo(private val tasa: Int = TASA_SALIDA) {

    private val cola = Channel<ShortArray>(Channel.UNLIMITED)
    private var pista: AudioTrack? = null
    private var trabajo: Job? = null

    /**
     * Cada `interrumpir()` abre una generacion nueva. El escritor compara antes
     * de escribir y descarta lo que quedo en vuelo de la generacion anterior:
     * sin esto, el trozo que ya habia salido de la cola se oiria igual despues
     * de callar, que es justo lo que el barge-in intenta evitar.
     */
    @Volatile private var generacion = 0

    /** Cortes ya reportados, para poder devolver la diferencia. Ver [cortes]. */
    @Volatile private var cortesVistos = 0

    fun abrir(alcance: CoroutineScope) {
        cortesVistos = 0
        val minimo = AudioTrack.getMinBufferSize(
            tasa, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT,
        )
        val pista = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    // Lo que ata la salida al enlace SCO. Con USAGE_MEDIA el
                    // audio se iria por el altavoz del telefono.
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(tasa)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(maxOf(minimo, tasa * 2 * COLCHON_SEG))
            .build()
        this.pista = pista

        trabajo = alcance.launch(Dispatchers.IO) {
            val prerroll = (tasa * PRERROLL_MS) / 1000
            var acumuladas = 0
            var sonando = false
            for (trozo in cola) {
                val mia = generacion
                pista.write(trozo, 0, trozo.size, AudioTrack.WRITE_BLOCKING)
                if (mia != generacion) continue  // nos interrumpieron a media escritura
                acumuladas += trozo.size
                if (!sonando && acumuladas >= prerroll) {
                    pista.play()
                    sonando = true
                }
            }
        }
    }

    /** Un trozo de la respuesta, tal como vino del puente. */
    fun encolar(muestras: ShortArray) {
        cola.trySend(muestras)
    }

    /**
     * Deja de sonar sin tirar nada: lo que llegue mientras tanto espera en la
     * cola. Es para la foto al momento, que suelta el enlace de llamada un
     * par de segundos: sin pausar, esa frase saldria por el telefono.
     */
    fun pausar() {
        pista?.let { runCatching { it.pause() } }
    }

    /** Vuelve a sonar donde se quedo. */
    fun reanudar() {
        pista?.let { runCatching { it.play() } }
    }

    /** El usuario hablo encima: callar ya, incluido lo que el sistema tiene en cola. */
    fun interrumpir() {
        generacion++
        while (cola.tryReceive().isSuccess) { /* vaciar lo pendiente */ }
        pista?.let {
            runCatching {
                it.pause()
                it.flush()
                it.play()
            }
        }
    }

    /**
     * Cuantas veces el altavoz se quedo sin audio que reproducir **desde la
     * ultima vez que se pregunto**.
     *
     * Es el precio de bajar el colchon: cada corte es un chasquido o una
     * silaba comida. Se muestra junto a la latencia porque las dos se mueven
     * con la misma perilla y en sentidos contrarios.
     *
     * El contador de `AudioTrack` es acumulado desde que se creo la pista, y
     * la pista vive toda la sesion. Devolverlo tal cual hacia que un unico
     * corte al arrancar se reimprimiera en cada turno: el registro decia
     * "1 cortes" ocho veces seguidas y parecian ocho. Aqui se devuelve la
     * diferencia, que es lo que de verdad paso en este turno.
     */
    fun cortes(): Int {
        val total = pista?.underrunCount ?: return 0
        val nuevos = total - cortesVistos
        cortesVistos = total
        return maxOf(0, nuevos)
    }

    fun cerrar() {
        cola.close()
        trabajo?.cancel()
        pista?.let { runCatching { it.stop() }; it.release() }
        pista = null
    }

    companion object {
        const val COLCHON_SEG = 2
        /**
         * Cuanto audio juntamos antes de empezar a sonar. Es latencia pura que
         * el usuario siente, asi que se quiere lo mas bajo posible; el suelo lo
         * pone el underrun, que se oye como un chasquido al principio de cada
         * frase. 400 ms era la estimacion del plan, 150 el primer valor medido,
         * 100 el de ahora. Si aparecen cortes en el registro, este es el numero
         * que hay que subir; si no aparecen ninguno, todavia se puede bajar.
         */
        const val PRERROLL_MS = 100
    }
}
