package com.neboai.jarvis.lentes

import android.webkit.CookieManager
import com.neboai.jarvis.BuildConfig

/**
 * Con que cuenta hablan los lentes: la de quien tiene la sesion abierta en la app.
 *
 * Los lentes no llevan llave propia. La voz en vivo entra a Jarvis con la misma
 * cookie que la pagina (como el servicio de avisos), asi que el gasto, la memoria
 * y las integraciones son las de esa persona. Si cierra sesion, los lentes tambien.
 */
object Cuenta {
    const val BASE = BuildConfig.BASE

    /** La de la pagina que encendio los lentes (location.origin). */
    @Volatile var base: String = BASE

    fun cookie(): String? =
        runCatching { CookieManager.getInstance().getCookie(base) }.getOrNull()?.takeIf { it.isNotBlank() }

    fun urlWebSocketVoz(telefono: Boolean): String {
        val ws = base.trimEnd('/').replaceFirst("https://", "wss://").replaceFirst("http://", "ws://")
        return "$ws/api/voz/vivo" + if (telefono) "?dispositivo=telefono" else ""
    }

    const val SIN_SESION = "Tu sesión de ${BuildConfig.NOMBRE} se cerró. Vuelve a entrar en la app."
}
