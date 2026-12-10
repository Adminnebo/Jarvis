package com.neboai.jarvis.lentes.audio

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AudioEffect
import android.media.audiofx.NoiseSuppressor
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn

const val TASA = 16_000
/** Coincide con Porcupine.frameLength, para no re-bufferizar entre consumidores. */
const val MUESTRAS_POR_FRAME = 512

class MicNoAbre(mensaje: String) : Exception(mensaje)

/**
 * @param alDiagnostico recibe una linea diciendo si el cancelador de eco y el
 *   supresor de ruido quedaron activos. No es adorno: el plan pide **verificar
 *   en hardware** que el AEC del sistema actua sobre la ruta SCO, porque en los
 *   lentes el altavoz esta a centimetros del microfono y sin AEC Jarvis se oye
 *   a si misma y se interrumpe sola. Si aqui dice "no disponible", hay que
 *   bajar el volumen o cortar la captura mientras suena la respuesta.
 */
@SuppressLint("MissingPermission") // RECORD_AUDIO se verifica antes de llamar aqui
class MicLentes(private val alDiagnostico: (String) -> Unit = {}) {

    /**
     * PCM 16-bit mono 16 kHz desde el microfono de los lentes. Cancelar el flow
     * cierra el AudioRecord.
     *
     * La fuente es VOICE_COMMUNICATION y no MIC a proposito: es la que sale por
     * la ruta SCO y la que hace que el sistema aplique cancelacion de eco.
     */
    fun frames(): Flow<ShortArray> = flow {
        val minimo = AudioRecord.getMinBufferSize(
            TASA, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minimo <= 0) throw MicNoAbre("getMinBufferSize devolvio $minimo")

        val grabador = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            TASA,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            maxOf(minimo, MUESTRAS_POR_FRAME * 2 * 4),
        )
        if (grabador.state != AudioRecord.STATE_INITIALIZED) {
            grabador.release()
            throw MicNoAbre("AudioRecord no inicializo. ¿Esta abierto el enlace SCO?")
        }

        val efectos = activarEfectos(grabador.audioSessionId)

        try {
            grabador.startRecording()
            val buffer = ShortArray(MUESTRAS_POR_FRAME)
            while (true) {
                var leidas = 0
                while (leidas < MUESTRAS_POR_FRAME) {
                    val n = grabador.read(buffer, leidas, MUESTRAS_POR_FRAME - leidas)
                    if (n <= 0) throw MicNoAbre("AudioRecord.read devolvio $n")
                    leidas += n
                }
                emit(buffer.copyOf())
            }
        } finally {
            efectos.forEach { runCatching { it.release() } }
            runCatching { grabador.stop() }
            grabador.release()
        }
    }.flowOn(Dispatchers.IO)

    /**
     * Engancha el cancelador de eco y el supresor de ruido a la sesion de
     * audio del grabador. Los dos son opcionales en Android: `isAvailable()`
     * depende del fabricante, y sobre la ruta SCO puede que no se apliquen
     * aunque el telefono los tenga. Por eso se informa en vez de asumirse.
     */
    private fun activarEfectos(sesion: Int): List<AudioEffect> {
        val activos = mutableListOf<AudioEffect>()
        val partes = mutableListOf<String>()

        partes += if (!AcousticEchoCanceler.isAvailable()) "AEC no disponible" else {
            val aec = runCatching { AcousticEchoCanceler.create(sesion) }.getOrNull()
            if (aec == null) "AEC no se pudo crear" else {
                aec.enabled = true
                activos += aec
                if (aec.enabled) "AEC activo" else "AEC creado pero apagado"
            }
        }

        partes += if (!NoiseSuppressor.isAvailable()) "NS no disponible" else {
            val ns = runCatching { NoiseSuppressor.create(sesion) }.getOrNull()
            if (ns == null) "NS no se pudo crear" else {
                ns.enabled = true
                activos += ns
                if (ns.enabled) "NS activo" else "NS creado pero apagado"
            }
        }

        alDiagnostico(partes.joinToString(", "))
        return activos
    }
}
