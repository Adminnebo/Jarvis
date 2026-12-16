package com.neboai.jarvis.reloj

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Puente de web/reloj.js: instalar y vincular la app de Jarvis en el reloj desde
 * Integraciones, sin Play Store ni computadora ([InstaladorReloj]).
 *
 * Metodos: `estado`, `buscar` ({segundos}), `instalar` ({codigo, emparejar, conectar, vinculo,
 * apagarDepuracion, base, actualizar}). Evento: `progreso` ({paso, texto}).
 *
 * Desde el APK v13 (`puedeActualizar` en `estado`): con `base` (location.origin) baja de
 * Jarvis la version mas nueva de la app del reloj; con `actualizar` no toca el vinculo y no
 * reinstala si el reloj ya tiene esa version.
 */
@CapacitorPlugin(name = "Reloj")
class RelojPlugin : Plugin() {

    private val alcance = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var trabajo: Job? = null

    private fun instalador() = InstaladorReloj(context) { paso, texto ->
        notifyListeners("progreso", JSObject().put("paso", paso).put("texto", texto))
    }

    @PluginMethod
    fun estado(call: PluginCall) {
        alcance.launch {
            call.resolve(
                JSObject()
                    .put("soportado", InstaladorReloj.soportado)
                    .put("wifi", enWifi())
                    .put("version", runCatching { instalador().versionIncluida() }.getOrNull())
                    .put("puedeActualizar", true)
                    .put("ocupado", trabajo?.isActive == true)
            )
        }
    }

    /** Relojes con la depuracion inalambrica abierta en este Wi-Fi (para mostrar que se ven). */
    @PluginMethod
    fun buscar(call: PluginCall) {
        val segundos = (call.getInt("segundos") ?: 4).coerceIn(1, 15)
        alcance.launch {
            val buscador = BuscadorAdb(context)
            fun lista(servicios: List<BuscadorAdb.Servicio>) = JSArray().apply {
                servicios.forEach { put(JSObject().put("host", it.host).put("puerto", it.puerto).put("nombre", it.nombre)) }
            }
            val emparejar = buscador.buscar(BuscadorAdb.EMPAREJAR, segundos)
            val conectar = buscador.buscar(BuscadorAdb.CONECTAR, 2)
            call.resolve(JSObject().put("emparejar", lista(emparejar)).put("conectar", lista(conectar)))
        }
    }

    @PluginMethod
    fun instalar(call: PluginCall) {
        if (!InstaladorReloj.soportado) { call.reject("Hace falta Android 10 o más nuevo en el teléfono."); return }
        if (trabajo?.isActive == true) { call.reject("Ya hay una instalación en curso."); return }
        trabajo = alcance.launch {
            try {
                val r = instalador().instalar(
                    codigoAdb = call.getString("codigo"),
                    emparejarEn = call.getString("emparejar"),
                    conectarEn = call.getString("conectar"),
                    vinculo = call.getString("vinculo"),
                    apagarDepuracion = call.getBoolean("apagarDepuracion", true) ?: true,
                    base = call.getString("base"),
                    actualizar = call.getBoolean("actualizar", false) ?: false,
                )
                call.resolve(
                    JSObject().put("ok", true).put("version", r.version).put("modelo", r.modelo)
                        .put("vinculado", r.vinculado).put("yaEstaba", r.yaEstaba)
                        .put("reinstalada", r.reinstalada)
                )
            } catch (e: InstaladorReloj.Falla) {
                call.reject(e.message)
            } catch (e: Exception) {
                call.reject("No se pudo instalar en el reloj: ${e.message ?: e.javaClass.simpleName}")
            }
        }
    }

    private fun enWifi(): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
    }

    override fun handleOnDestroy() {
        alcance.cancel()
        super.handleOnDestroy()
    }
}
