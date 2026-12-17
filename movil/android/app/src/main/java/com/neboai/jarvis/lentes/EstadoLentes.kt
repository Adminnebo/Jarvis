package com.neboai.jarvis.lentes

import android.content.Context
import com.meta.wearable.dat.core.Wearables
import com.meta.wearable.dat.core.types.RegistrationState
import com.neboai.jarvis.lentes.audio.RuteoLentes
import com.neboai.jarvis.lentes.camara.CamaraLentes
import org.json.JSONObject

/**
 * Cómo están los lentes vistos desde el teléfono, para el reporte de permisos (EstadoTelefono,
 * APK v15) y el medidor de Integraciones y Cuentas. Sin tocar los lentes:
 *  - lentes_registro: si la app está registrada en Meta AI (lo que hace «Conectar» en
 *    Integraciones). Solo se sabe con el SDK iniciado (al abrir la app con los permisos
 *    listos); si no, se manda el último que se supo.
 *  - lentes_cerca: si hay unos lentes conectados por Bluetooth ahora (como dispositivo de
 *    llamadas, que es por donde habla Jarvis).
 *  - lentes_voz: si «Voz en vivo» por los lentes está abierta.
 * El SDK de Meta que usamos no da la batería de los lentes: no se manda.
 */
object EstadoLentes {
    private val NOMBRE_LENTES = Regex("ray-?ban|meta|oakley", RegexOption.IGNORE_CASE)
    private const val ULTIMO_REGISTRO = "lentes_registro"

    @JvmStatic
    fun agregar(contexto: Context, o: JSONObject, prefs: android.content.SharedPreferences) {
        val registro = if (CamaraLentes.iniciado()) {
            runCatching {
                when (Wearables.registrationState.value) {
                    RegistrationState.REGISTERED -> "registrado"
                    RegistrationState.REGISTERING -> "conectando"
                    RegistrationState.UNREGISTERING -> "desconectando"
                    RegistrationState.AVAILABLE -> "sin_conectar"
                    else -> null   // UNAVAILABLE recién iniciado: todavía no lo sabe
                }
            }.getOrNull()
        } else null
        if (registro != null) prefs.edit().putString(ULTIMO_REGISTRO, registro).apply()
        prefs.getString(ULTIMO_REGISTRO, null)?.let { o.put("lentes_registro", it) }
        val cerca = runCatching {
            RuteoLentes(contexto).candidatos().any { NOMBRE_LENTES.containsMatchIn(it) }
        }.getOrDefault(false)
        o.put("lentes_cerca", cerca)
        o.put("lentes_voz", LentesServicio.activa)
    }
}
