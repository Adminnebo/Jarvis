package com.neboai.jarvis.lentes

import com.neboai.jarvis.BuildConfig
import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.core.content.ContextCompat
import com.neboai.jarvis.MainActivity
import com.neboai.jarvis.lentes.voz.SesionEnVivo
import com.neboai.jarvis.lentes.voz.Voz
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * La voz en vivo de los lentes, en un servicio en primer plano.
 *
 * En la app de los lentes la sesion vivia en la pantalla y se moria al apagarla.
 * Aqui sigue con el telefono en el bolsillo: tipo `microphone` (el microfono en
 * segundo plano) y `connectedDevice` (los lentes por Bluetooth), con la
 * notificacion «Jarvis te escucha por los lentes» y su boton «Terminar».
 *
 * Lo que va pasando se lo cuenta a [escucha], y el final a [alTerminar] (el plugin
 * Lentes, que se lo pasa a la pagina). Si la pagina no esta, la sesion sigue igual.
 */
class LentesServicio : Service() {

    private val alcance = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var sesion: Job? = null
    private var despierto: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == TERMINAR) {
            sesion?.cancel() ?: detener()
            return START_NOT_STICKY
        }
        if (!pasarAPrimerPlano()) {
            contar(Voz.Fallo("Android no dejó abrir el micrófono en segundo plano. Abre ${BuildConfig.NOMBRE} y vuelve a intentar."))
            terminar("sin primer plano")
            return START_NOT_STICKY
        }
        if (sesion != null) return START_NOT_STICKY   // ya hay una: un toque doble no abre dos
        val soloTelefono = intent?.getBooleanExtra("soloTelefono", false) ?: false
        val fotoAlMomento = intent?.getBooleanExtra("fotoAlMomento", true) ?: true

        despierto = (getSystemService(Context.POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jarvis:lentes")
            .apply { acquire(MAX_SESION_MS) }
        activa = true

        // Ultima red: nada de la sesion puede cerrar la app.
        val red = CoroutineExceptionHandler { _, e -> contar(Voz.Fallo("Falló la sesión: ${e.message ?: e::class.simpleName}")) }
        val trabajo = alcance.launch(red) {
            try {
                SesionEnVivo(this@LentesServicio).correr(fotoAlMomento = fotoAlMomento, soloTelefono = soloTelefono) { contar(it) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                contar(Voz.Fallo("Falló la sesión: ${e.message ?: e::class.simpleName}"))
            }
        }
        trabajo.invokeOnCompletion { alcance.launch { terminar("terminada") } }
        sesion = trabajo
        return START_NOT_STICKY
    }

    private fun contar(evento: Voz) {
        runCatching { escucha?.invoke(evento) }.onFailure { Log.w(TAG, "la pagina no recibio un evento: ${it.message}") }
    }

    private fun terminar(motivo: String) {
        activa = false
        sesion = null
        runCatching { alTerminar?.invoke() }
        Log.i(TAG, "sesion de lentes: $motivo")
        detener()
    }

    private fun detener() {
        despierto?.takeIf { it.isHeld }?.release()
        despierto = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        activa = false
        alcance.cancel()
        despierto?.takeIf { it.isHeld }?.release()
        super.onDestroy()
    }

    private fun pasarAPrimerPlano(): Boolean {
        val gestor = getSystemService(NotificationManager::class.java)
        gestor.createNotificationChannel(
            NotificationChannel(CANAL, "Voz por los lentes", NotificationManager.IMPORTANCE_LOW)
        )
        val abrir = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        val cortar = PendingIntent.getService(
            this, 1, Intent(this, LentesServicio::class.java).setAction(TERMINAR), PendingIntent.FLAG_IMMUTABLE,
        )
        val aviso = Notification.Builder(this, CANAL)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("${BuildConfig.NOMBRE} te escucha por los lentes")
            .setContentText("Toca «Terminar» para cortar la conversación.")
            .setContentIntent(abrir)
            .addAction(Notification.Action.Builder(null, "Terminar", cortar).build())
            .setOngoing(true)
            .build()
        // Bluetooth solo si hay permiso: sin el, Android 14 rechaza el tipo connectedDevice.
        var tipos = ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED) {
            tipos = tipos or ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
        }
        return try {
            startForeground(ID_AVISO, aviso, tipos)
            true
        } catch (e: Exception) {
            Log.e(TAG, "la voz de los lentes no pudo pasar a primer plano", e)
            false
        }
    }

    companion object {
        private const val TAG = "JarvisLentes"
        private const val CANAL = "voz_lentes"
        private const val ID_AVISO = 2002
        private const val TERMINAR = "com.neboai.jarvis.lentes.TERMINAR"
        /** Tope del wake lock: una conversacion nunca dura tanto (se cierra sola por silencio). */
        private const val MAX_SESION_MS = 2 * 60 * 60 * 1000L

        @Volatile var escucha: ((Voz) -> Unit)? = null
        @Volatile var alTerminar: (() -> Unit)? = null
        @Volatile var activa = false
            private set

        fun iniciar(contexto: Context, soloTelefono: Boolean, fotoAlMomento: Boolean) {
            val intent = Intent(contexto, LentesServicio::class.java)
                .putExtra("soloTelefono", soloTelefono)
                .putExtra("fotoAlMomento", fotoAlMomento)
            ContextCompat.startForegroundService(contexto, intent)
        }

        fun terminar(contexto: Context) {
            if (!activa) return
            contexto.startService(Intent(contexto, LentesServicio::class.java).setAction(TERMINAR))
        }
    }
}
