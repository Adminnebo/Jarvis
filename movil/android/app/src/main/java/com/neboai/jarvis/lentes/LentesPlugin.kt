package com.neboai.jarvis.lentes

import com.neboai.jarvis.BuildConfig
import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.util.Base64
import androidx.activity.result.ActivityResultLauncher
import androidx.core.content.ContextCompat
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback
import com.meta.wearable.dat.core.Wearables
import com.meta.wearable.dat.core.types.PermissionStatus
import com.meta.wearable.dat.core.types.RegistrationState
import com.neboai.jarvis.lentes.audio.RuteoLentes
import com.neboai.jarvis.lentes.camara.CamaraLentes
import com.neboai.jarvis.lentes.voz.Voz
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import com.meta.wearable.dat.core.types.Permission as PermisoDeMeta

/**
 * Puente de web/lentes.js a los lentes Ray-Ban Meta: conectarlos desde Integraciones
 * y hablar con Jarvis por ellos con «Voz en vivo».
 *
 * Conectar es lo que hacia la configuracion de la app Jarvis Lentes, ahora en
 * botones de la pagina: permisos de Android, registrar la app en Meta AI (se abre
 * encima y vuelve sola) y el permiso de la camara de los lentes, que tambien da
 * Meta AI. Sin codigos: la voz entra con la sesion de la app ([Cuenta]).
 *
 * Metodos: `estado` ({rapido}), `pedirPermisos`, `conectar`, `permisoCamara`, `desconectar`,
 * `instalarMetaAi`, `iniciar` ({base, soloTelefono, fotoAlMomento}), `terminar`.
 * Eventos: `voz` ({tipo: estado|nota|fallo|dicho|finTurno|foto|destino|adjuntos|fin}).
 */
@CapacitorPlugin(
    name = "Lentes",
    permissions = [
        Permission(alias = "microfono", strings = [Manifest.permission.RECORD_AUDIO]),
        Permission(alias = "bluetooth", strings = [Manifest.permission.BLUETOOTH_CONNECT]),
        Permission(alias = "notificaciones", strings = [Manifest.permission.POST_NOTIFICATIONS]),
        Permission(alias = "camara", strings = [Manifest.permission.CAMERA]),
    ],
)
class LentesPlugin : Plugin() {

    private val alcance = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var pedirCamara: ActivityResultLauncher<PermisoDeMeta>? = null
    private var llamadaCamara: PluginCall? = null

    override fun load() {
        // El permiso de camara de los lentes no es de Android: lo da Meta AI, que se
        // abre encima y vuelve con el resultado. Se registra aqui, con la actividad
        // recien creada, que es cuando Android lo permite.
        pedirCamara = runCatching {
            activity.registerForActivityResult(Wearables.RequestPermissionContract()) { resultado ->
                val si = runCatching { resultado.getOrDefault(PermissionStatus.Denied) == PermissionStatus.Granted }
                    .getOrDefault(false)
                llamadaCamara?.resolve(JSObject().put("concedido", si))
                llamadaCamara = null
            }
        }.getOrNull()
        LentesServicio.escucha = { evento -> aJson(evento)?.let { notifyListeners("voz", it) } }
        LentesServicio.alTerminar = { notifyListeners("voz", JSObject().put("tipo", "fin")) }
        if (soportado() && permisosListos()) iniciarSdk()
    }

    override fun handleOnDestroy() {
        LentesServicio.escucha = null
        LentesServicio.alTerminar = null
        alcance.cancel()
        super.handleOnDestroy()
    }

    // --- Conectar ---

    @PluginMethod
    fun estado(call: PluginCall) {
        // `rapido` (al tocar «Voz en vivo»): sin consultar el permiso de camara, que tarda.
        val rapido = call.getBoolean("rapido", false) ?: false
        alcance.launch { call.resolve(estadoActual(rapido)) }
    }

    @PluginMethod
    fun pedirPermisos(call: PluginCall) {
        val alias = buildList {
            add("microfono")
            add("bluetooth")
            if (Build.VERSION.SDK_INT >= 33) add("notificaciones")
            add("camara")   // opcional: la foto con el telefono cuando no hay lentes
        }
        requestPermissionForAliases(alias.toTypedArray(), call, "trasPermisos")
    }

    @PermissionCallback
    private fun trasPermisos(call: PluginCall) {
        if (permisosListos()) iniciarSdk()
        estado(call)
    }

    @PluginMethod
    fun conectar(call: PluginCall) {
        when {
            !soportado() -> call.reject("Los lentes necesitan Android 12 o más nuevo.", "NO_SOPORTADO")
            !permisosListos() -> call.reject("Faltan los permisos de micrófono y dispositivos cercanos.", "SIN_PERMISOS")
            !metaAiInstalada() -> call.reject("Falta la app Meta AI.", "SIN_META_AI")
            !iniciarSdk() -> call.reject("No pude iniciar la conexión con los lentes.", "SDK")
            else -> {
                // Abre Meta AI encima; al aceptar vuelve sola a Jarvis. La pagina vuelve
                // a preguntar el estado al quedar visible.
                runCatching { Wearables.startRegistration(activity) }
                    .onSuccess { call.resolve() }
                    .onFailure { call.reject("Meta AI: ${it.message ?: it::class.simpleName}", "META_AI") }
            }
        }
    }

    @PluginMethod
    fun permisoCamara(call: PluginCall) {
        val lanzador = pedirCamara
        if (lanzador == null || !CamaraLentes.iniciado()) {
            call.reject("Conecta los lentes primero.", "SIN_CONECTAR")
            return
        }
        llamadaCamara?.resolve(JSObject().put("concedido", false))
        llamadaCamara = call
        runCatching { lanzador.launch(PermisoDeMeta.CAMERA) }.onFailure {
            llamadaCamara = null
            call.reject("Meta AI: ${it.message ?: it::class.simpleName}", "META_AI")
        }
    }

    @PluginMethod
    fun desconectar(call: PluginCall) {
        if (!CamaraLentes.iniciado()) {
            call.resolve()
            return
        }
        runCatching { Wearables.startUnregistration(activity) }
            .onSuccess { call.resolve() }
            .onFailure { call.reject("Meta AI: ${it.message ?: it::class.simpleName}", "META_AI") }
    }

    @PluginMethod
    fun instalarMetaAi(call: PluginCall) {
        val tienda = Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$PAQUETE_META_AI"))
        val web = Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=$PAQUETE_META_AI"))
        runCatching { activity.startActivity(tienda) }.recoverCatching { activity.startActivity(web) }
        call.resolve()
    }

    // --- Hablar ---

    @PluginMethod
    fun iniciar(call: PluginCall) {
        if (!soportado()) {
            call.reject("Los lentes necesitan Android 12 o más nuevo.", "NO_SOPORTADO")
            return
        }
        if (!concedido(Manifest.permission.RECORD_AUDIO)) {
            call.reject("${BuildConfig.NOMBRE} no tiene permiso para usar el micrófono.", "SIN_PERMISOS")
            return
        }
        call.getString("base")?.takeIf { it.startsWith("https://") || it.startsWith("http://") }?.let { Cuenta.base = it }
        LentesServicio.iniciar(
            context,
            soloTelefono = call.getBoolean("soloTelefono", false) ?: false,
            fotoAlMomento = call.getBoolean("fotoAlMomento", true) ?: true,
        )
        call.resolve()
    }

    @PluginMethod
    fun terminar(call: PluginCall) {
        LentesServicio.terminar(context)
        call.resolve()
    }

    // --- Piezas ---

    private suspend fun estadoActual(rapido: Boolean = false): JSObject {
        val o = JSObject()
        val permisos = permisosListos()
        o.put("soportado", soportado())
        o.put("permisos", permisos)
        o.put("camaraTelefono", concedido(Manifest.permission.CAMERA))
        o.put("metaAi", metaAiInstalada())
        o.put("sesion", LentesServicio.activa)
        if (!soportado() || !permisos || !iniciarSdk()) {
            o.put("registro", "no_disponible")
            return o
        }
        // Recien iniciado, el SDK dice UNAVAILABLE hasta leer el estado real.
        val registro = withTimeoutOrNull(2_500) {
            Wearables.registrationState.first { it != RegistrationState.UNAVAILABLE }
        } ?: Wearables.registrationState.value
        o.put("registro", when (registro) {
            RegistrationState.REGISTERED -> "registrado"
            RegistrationState.REGISTERING -> "conectando"
            RegistrationState.UNREGISTERING -> "desconectando"
            RegistrationState.AVAILABLE -> "sin_conectar"
            else -> "no_disponible"
        })
        if (registro == RegistrationState.REGISTERED && !LentesServicio.activa && !rapido) {
            // Con la voz abierta esta consulta se agota: solo sin sesion.
            val camara = withTimeoutOrNull(6_000) { CamaraLentes.permisoDeCamara() }
            o.put("camaraLentes", camara ?: JSONObject.NULL)
        }
        o.put("lentesCerca", JSArray(runCatching { RuteoLentes(context).candidatos() }.getOrDefault(emptyList())))
        return o
    }

    private fun iniciarSdk(): Boolean = runCatching { CamaraLentes.iniciar(context); true }.getOrDefault(false)

    private fun soportado() = Build.VERSION.SDK_INT >= 31

    private fun concedido(permiso: String) =
        ContextCompat.checkSelfPermission(context, permiso) == PackageManager.PERMISSION_GRANTED

    /** Los que hacen falta de verdad: oir, y hablar por Bluetooth con los lentes. */
    private fun permisosListos() =
        concedido(Manifest.permission.RECORD_AUDIO) && concedido(Manifest.permission.BLUETOOTH_CONNECT)

    private fun metaAiInstalada() =
        runCatching { context.packageManager.getLaunchIntentForPackage(PAQUETE_META_AI) != null }.getOrDefault(false)

    private fun aJson(evento: Voz): JSObject? = when (evento) {
        is Voz.Estado -> JSObject().put("tipo", "estado").put("texto", evento.texto)
        is Voz.Nota -> JSObject().put("tipo", "nota").put("texto", evento.texto)
        is Voz.Fallo -> JSObject().put("tipo", "fallo").put("texto", evento.texto)
        is Voz.Dicho -> JSObject().put("tipo", "dicho").put("quien", evento.quien)
            .put("texto", evento.fragmento).put("final", evento.final)
        Voz.FinTurno -> JSObject().put("tipo", "finTurno")
        is Voz.Destino -> JSObject().put("tipo", "destino").put("lentes", evento.lentes)
        is Voz.Foto -> JSObject().put("tipo", "foto").put("telefono", evento.delTelefono)
            .put("ancho", evento.ancho).put("alto", evento.alto)
            .put("jpeg", Base64.encodeToString(evento.jpeg, Base64.NO_WRAP))
        is Voz.Adjuntos -> runCatching { JSObject().put("tipo", "adjuntos").put("lista", JSONArray(evento.json)) }.getOrNull()
        // Los mismos archivos llegan tambien como `adjuntos`, que es lo que pinta la web.
        is Voz.ImagenJarvis, is Voz.DocumentoJarvis -> null
    }

    private companion object {
        /** La app Meta AI, la que conecta los lentes con otras apps. */
        const val PAQUETE_META_AI = "com.facebook.stella"
    }
}
