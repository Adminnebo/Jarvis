package com.neboai.jarvis.lentes.camara

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.ImageProxy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.ProcessLifecycleOwner
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/**
 * La camara trasera del telefono sin pantalla ni toques: la foto que Jarvis
 * saca por voz cuando el usuario pide que sea con el telefono.
 *
 * A diferencia de [FotoTelefono], que le pide la foto a la app de camara del
 * sistema y necesita que alguien toque el obturador, aqui no hay nadie
 * tocando: CameraX con solo `ImageCapture`, sin vista previa. Android deja
 * abrir la camara unicamente con la app al frente, que es como corre hoy la
 * sesion de voz (Tarea 7 del PLAN, sin servicio propio).
 */
class CamaraTelefono(contexto: Context) {

    private val app = contexto.applicationContext

    suspend fun foto(): Foto {
        val t0 = System.currentTimeMillis()
        if (ContextCompat.checkSelfPermission(app, Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            throw FotoFallida(
                "La app no tiene permiso para usar la camara del telefono. Hay que darlo en los permisos de la app."
            )
        }

        val bytes = withContext(Dispatchers.Main) {
            val proveedor = suspendCancellableCoroutine<ProcessCameraProvider?> { cont ->
                val futuro = ProcessCameraProvider.getInstance(app)
                futuro.addListener(
                    { if (cont.isActive) cont.resume(runCatching { futuro.get() }.getOrNull()) },
                    ContextCompat.getMainExecutor(app),
                )
            } ?: throw FotoFallida("No pude abrir la camara del telefono.")

            // Latencia minima: es una foto para leer, no para enmarcar.
            val captura = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MINIMIZE_LATENCY)
                .build()
            try {
                proveedor.bindToLifecycle(ProcessLifecycleOwner.get(), CameraSelector.DEFAULT_BACK_CAMERA, captura)
            } catch (e: Exception) {
                throw FotoFallida("No pude abrir la camara del telefono: ${e.message}")
            }

            try {
                // Con tope y sin lanzar CancellationException: la sesion de voz la
                // relanza, y el puente se quedaria esperando una foto que no llega.
                val resultado = withTimeoutOrNull(ESPERA_MS) {
                    suspendCancellableCoroutine<Result<ByteArray>> { cont ->
                        captura.takePicture(
                            ContextCompat.getMainExecutor(app),
                            object : ImageCapture.OnImageCapturedCallback() {
                                override fun onCaptureSuccess(imagen: ImageProxy) {
                                    val datos = imagen.use {
                                        val buffer = it.planes[0].buffer
                                        ByteArray(buffer.remaining()).also { arreglo -> buffer.get(arreglo) }
                                    }
                                    if (cont.isActive) cont.resume(Result.success(datos))
                                }

                                override fun onError(e: ImageCaptureException) {
                                    if (cont.isActive) cont.resume(Result.failure(e))
                                }
                            },
                        )
                    }
                } ?: throw FotoFallida("La camara del telefono no saco la foto en ${ESPERA_MS / 1000} segundos.")
                resultado.getOrElse { throw FotoFallida("La camara del telefono no saco la foto: ${it.message}") }
            } finally {
                proveedor.unbind(captura)
            }
        }

        // El JPEG de CameraX trae la orientacion en EXIF; decodificarConOrientacion la aplica.
        return withContext(Dispatchers.Default) {
            val bitmap = decodificarConOrientacion(bytes)
                ?: throw FotoFallida("La foto del telefono no se pudo abrir.")
            aJpegReducido(bitmap, t0)
        }
    }

    private companion object {
        const val ESPERA_MS = 8_000L
    }
}
