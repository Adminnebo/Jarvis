package com.neboai.jarvis.lentes.camara

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import androidx.exifinterface.media.ExifInterface
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

/**
 * Lo que comparten las fotos de los lentes y las del telefono: abrirlas
 * derechas y dejarlas en un JPEG de [CamaraLentes.LADO_MAXIMO] px de lado largo.
 * Asi las dos llegan al puente iguales y lo que se pruebe con una vale para
 * la otra.
 */

/**
 * Abre la imagen aplicando la orientacion EXIF, que BitmapFactory ignora: sin
 * girarla, la foto le llega de lado al modelo. Solo se contemplan giros; los
 * espejados no salen de estas camaras.
 *
 * Decodifica ya reducida (`inSampleSize`) sin bajar de [ladoMinimo]: una foto
 * de 12 MP del telefono entera en memoria son casi 50 MB para tirar la mayoria.
 */
internal fun decodificarConOrientacion(
    bytes: ByteArray,
    ladoMinimo: Int = CamaraLentes.LADO_MAXIMO,
): Bitmap? {
    val medidas = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, medidas)
    if (medidas.outWidth <= 0 || medidas.outHeight <= 0) return null
    var muestra = 1
    while (maxOf(medidas.outWidth, medidas.outHeight) / (muestra * 2) >= ladoMinimo) muestra *= 2

    val opciones = BitmapFactory.Options().apply { inSampleSize = muestra }
    val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opciones) ?: return null

    val orientacion = runCatching {
        ByteArrayInputStream(bytes).use {
            ExifInterface(it).getAttributeInt(
                ExifInterface.TAG_ORIENTATION,
                ExifInterface.ORIENTATION_NORMAL,
            )
        }
    }.getOrDefault(ExifInterface.ORIENTATION_NORMAL)

    val grados = when (orientacion) {
        ExifInterface.ORIENTATION_ROTATE_90 -> 90f
        ExifInterface.ORIENTATION_ROTATE_180 -> 180f
        ExifInterface.ORIENTATION_ROTATE_270 -> 270f
        else -> return bitmap
    }
    val giro = Matrix().apply { postRotate(grados) }
    return Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, giro, true)
}

/**
 * La imagen a JPEG reducido.
 *
 * 1280 px de lado largo alcanzan para leer una etiqueta y dejan la foto en
 * unos cientos de KB. Mas grande no lo aprovecha el modelo —la reduce igual— y
 * si lo nota el WebSocket: mientras sube la foto, el microfono comparte la
 * misma cola.
 */
internal fun aJpegReducido(original: Bitmap, t0: Long): Foto {
    val lado = CamaraLentes.LADO_MAXIMO
    val escala = minOf(1f, lado.toFloat() / maxOf(original.width, original.height))
    val lista = if (escala < 1f) {
        Bitmap.createScaledBitmap(
            original,
            (original.width * escala).toInt(),
            (original.height * escala).toInt(),
            true,
        )
    } else {
        original
    }
    val salida = ByteArrayOutputStream()
    lista.compress(Bitmap.CompressFormat.JPEG, CamaraLentes.CALIDAD_JPEG, salida)
    return Foto(salida.toByteArray(), lista.width, lista.height, System.currentTimeMillis() - t0)
}
