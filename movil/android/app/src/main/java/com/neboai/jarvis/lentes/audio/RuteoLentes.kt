package com.neboai.jarvis.lentes.audio

import android.annotation.SuppressLint
import android.bluetooth.BluetoothManager
import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import kotlinx.coroutines.delay

class LentesNoDisponibles(mensaje: String) : Exception(mensaje)

/**
 * Manda la entrada y la salida de audio a los lentes.
 *
 * Los Ray-Ban Meta exponen dos perfiles Bluetooth y son excluyentes: A2DP
 * (estereo, solo salida) y HFP/SCO (mono, bidireccional). Para leer su
 * microfono hay que estar en SCO, y en SCO la salida cae a calidad de llamada.
 * Sirve para voz; no intentes musica por aqui.
 */
@SuppressLint("MissingPermission") // BLUETOOTH_CONNECT se pide en MainActivity
class RuteoLentes(private val contexto: Context) {

    private val am = contexto.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var modoPrevio: Int? = null

    /** Suspende hasta que el enlace SCO este levantado. */
    suspend fun abrir() {
        // Solo la primera vez: al reintentar, o al reabrir tras la foto, el
        // modo actual ya es el de llamada y no el que habia que devolver.
        if (modoPrevio == null) modoPrevio = am.mode
        am.mode = AudioManager.MODE_IN_COMMUNICATION

        val dispositivo = am.availableCommunicationDevices
            .firstOrNull { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
            ?: throw LentesNoDisponibles(
                "No hay dispositivo SCO. Empareja los lentes y revisa que el " +
                    "perfil de llamadas este habilitado en los ajustes de Bluetooth."
            )

        if (!am.setCommunicationDevice(dispositivo)) {
            throw LentesNoDisponibles("El sistema rechazo setCommunicationDevice.")
        }

        // El enlace tarda en levantar. Sin esta espera el primer AudioRecord
        // devuelve silencio, o peor: el microfono del telefono.
        delay(REPOSO_MS)
    }

    enum class Destino { LENTES, TELEFONO }

    /**
     * Abre el audio segun el modo elegido.
     *
     * Con [soloTelefono], o sin lentes emparejados, va por el telefono: su
     * microfono y el altavoz. Si hay lentes emparejados, van los lentes o
     * nada: se les da [ESPERA_LENTES_MS] para aparecer y si no, falla con un
     * mensaje claro. Antes caia al telefono sin avisar, y con los lentes
     * puestos eso se vivia como que Jarvis no oia nada (v0.7.1).
     */
    suspend fun abrirSegunModo(soloTelefono: Boolean): Destino {
        if (soloTelefono || !hayLentes()) {
            abrirTelefono()
            return Destino.TELEFONO
        }
        val limite = System.currentTimeMillis() + ESPERA_LENTES_MS
        var motivo: String? = null
        while (true) {
            if (candidatos().isNotEmpty()) {
                try {
                    abrir()
                    return Destino.LENTES
                } catch (e: LentesNoDisponibles) {
                    motivo = e.message
                }
            }
            if (System.currentTimeMillis() > limite) {
                cerrar()
                throw LentesNoDisponibles(
                    "Los lentes no pasan el audio" + (motivo?.let { " ($it)" } ?: "") + ". " +
                        "Revisa que esten encendidos y conectados por Bluetooth, " +
                        "o elige «Solo teléfono» en Ajustes."
                )
            }
            delay(REINTENTO_MS)
        }
    }

    private fun abrirTelefono() {
        if (modoPrevio == null) modoPrevio = am.mode
        am.mode = AudioManager.MODE_IN_COMMUNICATION
        // Altavoz y no auricular: el telefono no va pegado a la oreja.
        am.availableCommunicationDevices
            .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
            ?.let { runCatching { am.setCommunicationDevice(it) } }
    }

    /**
     * Si el usuario tiene lentes: los ve el audio ahora mismo, o estan
     * emparejados por Bluetooth aunque el enlace de llamada todavia no haya
     * aparecido (pasa al encenderlos o al sacarlos del estuche).
     */
    fun hayLentes(): Boolean = candidatos().isNotEmpty() || lentesEmparejados()

    private fun lentesEmparejados(): Boolean = runCatching {
        val adaptador = contexto.getSystemService(BluetoothManager::class.java)?.adapter
        adaptador?.bondedDevices.orEmpty().any { d -> d.name?.let { NOMBRE_LENTES.containsMatchIn(it) } == true }
    }.getOrDefault(false)

    fun cerrar() {
        runCatching { am.clearCommunicationDevice() }
        modoPrevio?.let { runCatching { am.mode = it } }
    }

    /** Nombre del dispositivo de comunicacion activo, para mostrarlo. */
    fun dispositivoActivo(): String? = am.communicationDevice?.productName?.toString()

    /** Los dispositivos SCO emparejados y disponibles ahora mismo. */
    fun candidatos(): List<String> = am.availableCommunicationDevices
        .filter { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
        .map { it.productName.toString() }

    private companion object {
        const val REPOSO_MS = 800L
        const val ESPERA_LENTES_MS = 6_000L
        const val REINTENTO_MS = 500L
        val NOMBRE_LENTES = Regex("ray-?ban|meta|oakley", RegexOption.IGNORE_CASE)
    }
}
