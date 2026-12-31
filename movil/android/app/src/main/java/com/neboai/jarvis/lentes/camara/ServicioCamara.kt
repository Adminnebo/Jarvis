package com.neboai.jarvis.lentes.camara

import com.neboai.jarvis.BuildConfig
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.util.Log

/**
 * Servicio en primer plano de tipo `connectedDevice` mientras la camara de los
 * lentes esta abierta.
 *
 * Esta porque el ejemplo CameraAccess de Meta lo arranca antes de agregar la
 * camara, y con el ejemplo la foto llega y con la app sin el no llegaba (el
 * SDK agotaba sus 10 s). Todavia no hace nada mas: la sesion de voz sigue sin
 * servicio propio (Tarea 7 del PLAN).
 */
class ServicioCamara : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val gestor = getSystemService(NotificationManager::class.java)
        gestor.createNotificationChannel(
            NotificationChannel(CANAL, "Camara de los lentes", NotificationManager.IMPORTANCE_LOW)
        )
        val aviso = Notification.Builder(this, CANAL)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("Camara de los lentes activa")
            .setContentText("${BuildConfig.NOMBRE} la mantiene lista para sacar fotos.")
            .setOngoing(true)
            .build()
        try {
            startForeground(ID_AVISO, aviso, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        } catch (e: Exception) {
            Log.e(TAG, "el servicio de la camara no pudo pasar a primer plano", e)
            stopSelf()
        }
        return START_NOT_STICKY
    }

    companion object {
        private const val TAG = "JarvisLentes"
        private const val CANAL = "camara_lentes"
        private const val ID_AVISO = 2001

        /** Idempotente: si ya corre, Android solo le repite onStartCommand. */
        fun iniciar(contexto: Context) {
            runCatching {
                contexto.startForegroundService(Intent(contexto, ServicioCamara::class.java))
            }.onFailure { Log.w(TAG, "no pude iniciar el servicio de la camara: ${it.message}") }
        }
    }
}
