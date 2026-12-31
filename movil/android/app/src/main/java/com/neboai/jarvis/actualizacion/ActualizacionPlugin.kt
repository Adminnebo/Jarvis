package com.neboai.jarvis.actualizacion

import com.neboai.jarvis.BuildConfig
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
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
 * Puente de web/app-movil.js: la app de Jarvis se actualiza desde ella misma (desde la v14),
 * sin que nadie mande un APK nuevo.
 *
 * Metodos:
 *  - `estado` → {versionCode, versionName, puedeInstalar, ocupado}
 *  - `actualizar` ({base}) → {estado}: "permiso" (se abrieron los ajustes de «Instalar apps
 *    desconocidas» para Jarvis; al volver, la pagina llama otra vez), "al-dia", o
 *    "instalador" (se abrio el instalador de Android con la version nueva ya comprobada:
 *    la persona toca «Actualizar»; eso Android no deja saltarlo).
 * Evento: `progreso` ({paso, texto, porciento}).
 */
@CapacitorPlugin(name = "Actualizacion")
class ActualizacionPlugin : Plugin() {

    private val alcance = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var trabajo: Job? = null

    private fun puedeInstalar() = context.packageManager.canRequestPackageInstalls()

    @PluginMethod
    fun estado(call: PluginCall) {
        call.resolve(
            JSObject()
                .put("versionCode", Actualizador.versionInstalada(context))
                .put("versionName", Actualizador.nombreInstalado(context))
                .put("puedeInstalar", puedeInstalar())
                .put("ocupado", trabajo?.isActive == true)
        )
    }

    @PluginMethod
    fun actualizar(call: PluginCall) {
        val base = call.getString("base").orEmpty()
        if (!base.startsWith("https://")) { call.reject("Falta la dirección de ${BuildConfig.NOMBRE}."); return }
        if (trabajo?.isActive == true) { call.reject("Ya se está actualizando."); return }

        // Primero el permiso: en algunos Android, darlo cierra la app, y asi no se pierde la descarga.
        if (!puedeInstalar()) {
            val ajustes = Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))
            val abierto = runCatching { activity.startActivity(ajustes) }.isSuccess
                || runCatching { activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES)) }.isSuccess
            if (!abierto) {
                call.reject("No pude abrir los ajustes. Ve a Ajustes › Apps › ${BuildConfig.NOMBRE} › Instalar apps desconocidas y actívalo.")
                return
            }
            call.resolve(JSObject().put("estado", "permiso"))
            return
        }

        trabajo = alcance.launch {
            try {
                val actualizador = Actualizador(context, base)
                avisar("buscando", "Buscando la versión nueva…", 0)
                val p = actualizador.publicada()
                if (p == null || p.versionCode <= Actualizador.versionInstalada(context)) {
                    call.resolve(JSObject().put("estado", "al-dia"))
                    return@launch
                }
                avisar("bajando", "Bajando la versión ${p.versionName}…", 0)
                val apk = actualizador.bajar(p) { pc -> avisar("bajando", "Bajando la versión ${p.versionName}… $pc %", pc) }
                avisar("instalando", "Abriendo el instalador de Android…", 100)
                val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", apk)
                val instalar = Intent(Intent.ACTION_VIEW)
                    .setDataAndType(uri, "application/vnd.android.package-archive")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
                activity.runOnUiThread {
                    try {
                        activity.startActivity(instalar)
                        call.resolve(JSObject().put("estado", "instalador").put("versionName", p.versionName))
                    } catch (e: Exception) {
                        call.reject("No pude abrir el instalador de Android: ${e.message ?: e.javaClass.simpleName}")
                    }
                }
            } catch (e: Actualizador.Falla) {
                call.reject(e.message)
            } catch (e: Exception) {
                call.reject("No se pudo actualizar: ${e.message ?: e.javaClass.simpleName}. Revisa la conexión y prueba otra vez.")
            }
        }
    }

    private fun avisar(paso: String, texto: String, porciento: Int) {
        notifyListeners("progreso", JSObject().put("paso", paso).put("texto", texto).put("porciento", porciento))
    }

    override fun handleOnDestroy() {
        alcance.cancel()
        super.handleOnDestroy()
    }
}
