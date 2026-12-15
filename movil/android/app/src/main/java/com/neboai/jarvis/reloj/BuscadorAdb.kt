package com.neboai.jarvis.reloj

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import kotlinx.coroutines.delay
import java.net.Inet4Address
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Busca relojes con la depuracion inalambrica abierta en el mismo Wi-Fi, como hace
 * `adb mdns services`: el reloj anuncia `_adb-tls-pairing._tcp` mientras muestra el
 * codigo de «Vincular nuevo dispositivo» y `_adb-tls-connect._tcp` mientras la
 * depuracion inalambrica esta encendida. Asi la persona solo escribe el codigo de 6
 * numeros, sin IP ni puertos.
 */
class BuscadorAdb(contexto: Context) {

    data class Servicio(val host: String, val puerto: Int, val nombre: String)

    private val nsd = contexto.getSystemService(Context.NSD_SERVICE) as NsdManager

    /** Lo que encontro en [segundos] para un tipo (`_adb-tls-pairing._tcp`, `_adb-tls-connect._tcp`). */
    suspend fun buscar(tipo: String, segundos: Int, hasta: (List<Servicio>) -> Boolean = { false }): List<Servicio> {
        val encontrados = CopyOnWriteArrayList<Servicio>()
        // NsdManager resuelve de a uno (antes de Android 14 da FAILURE_ALREADY_ACTIVE si no).
        val pendientes = ConcurrentLinkedQueue<NsdServiceInfo>()
        val resolviendo = AtomicBoolean(false)

        fun siguiente() {
            if (!resolviendo.compareAndSet(false, true)) return
            val info = pendientes.poll()
            if (info == null) { resolviendo.set(false); return }
            @Suppress("DEPRECATION")
            nsd.resolveService(info, object : NsdManager.ResolveListener {
                override fun onResolveFailed(s: NsdServiceInfo, error: Int) {
                    resolviendo.set(false); siguiente()
                }
                override fun onServiceResolved(s: NsdServiceInfo) {
                    @Suppress("DEPRECATION")
                    val direccion = s.host
                    val host = direccion?.hostAddress
                    // Solo IPv4: la IPv6 de enlace local necesita la interfaz y no aporta nada aqui.
                    if (host != null && direccion is Inet4Address && encontrados.none { it.host == host && it.puerto == s.port }) {
                        encontrados.add(Servicio(host, s.port, s.serviceName))
                    }
                    resolviendo.set(false); siguiente()
                }
            })
        }

        val escucha = object : NsdManager.DiscoveryListener {
            override fun onStartDiscoveryFailed(t: String, error: Int) {}
            override fun onStopDiscoveryFailed(t: String, error: Int) {}
            override fun onDiscoveryStarted(t: String) {}
            override fun onDiscoveryStopped(t: String) {}
            override fun onServiceLost(s: NsdServiceInfo) {}
            override fun onServiceFound(s: NsdServiceInfo) { pendientes.add(s); siguiente() }
        }
        val empezo = runCatching { nsd.discoverServices(tipo, NsdManager.PROTOCOL_DNS_SD, escucha) }.isSuccess
        try {
            val fin = System.currentTimeMillis() + segundos * 1000L
            while (System.currentTimeMillis() < fin) {
                if (encontrados.isNotEmpty() && hasta(encontrados.toList())) break
                delay(250)
            }
        } finally {
            if (empezo) runCatching { nsd.stopServiceDiscovery(escucha) }
        }
        return encontrados.toList()
    }

    companion object {
        const val EMPAREJAR = "_adb-tls-pairing._tcp"
        const val CONECTAR = "_adb-tls-connect._tcp"
    }
}
