package com.neboai.jarvis.reloj

import android.content.Context
import android.webkit.CookieManager
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/**
 * La ultima version de la app del reloj, bajada de Jarvis (desde el APK v13).
 *
 * Asi el telefono ya no necesita un APK nuevo cada vez que sale una version del reloj:
 * Jarvis la publica (GET /api/reloj/version y /api/reloj/apk, backend/reloj_version.py) y
 * aqui se baja con la sesion de la pagina (la cookie del WebView), se comprueba el sha256
 * y que sea la app del reloj con la version anunciada. [InstaladorReloj] elige la mas nueva
 * entre esta y la que viene dentro del APK.
 */
class DescargaReloj(private val contexto: Context, base: String) {

    data class Publicada(val versionCode: Int, val versionName: String, val sha256: String, val tamano: Long)

    private val base = base.trimEnd('/')

    private val http = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    private fun pedido(ruta: String): Request {
        val r = Request.Builder().url(base + ruta)
        CookieManager.getInstance().getCookie(base)?.takeIf { it.isNotBlank() }?.let { r.header("Cookie", it) }
        return r.build()
    }

    /** Lo que publica Jarvis, o null si no publica nada / no hay red / no hay sesion. */
    fun publicada(): Publicada? = runCatching {
        http.newCall(pedido("/api/reloj/version")).execute().use { r ->
            if (!r.isSuccessful) return null
            val j = JSONObject(r.body?.string().orEmpty())
            val code = j.optInt("versionCode", 0)
            val sha = j.optString("sha256").lowercase()
            if (code <= 0 || sha.length != 64) return null
            Publicada(code, j.optString("versionName").ifBlank { code.toString() }, sha, j.optLong("tamano"))
        }
    }.getOrNull()

    /** Baja (o reusa si ya estaba) el APK publicado. Lanza si falla o no cuadra. */
    fun bajar(p: Publicada, progreso: (porciento: Int) -> Unit): File {
        val dir = File(contexto.filesDir, "reloj").apply { mkdirs() }
        val destino = File(dir, "servidor-${p.versionCode}.apk")
        if (destino.exists() && sha256(destino) == p.sha256) return destino
        dir.listFiles()?.filter { it.name.startsWith("servidor-") }?.forEach { it.delete() }

        val parcial = File(dir, "bajando.apk")
        http.newCall(pedido("/api/reloj/apk")).execute().use { r ->
            if (!r.isSuccessful) throw IOException("Jarvis respondió ${r.code} al bajar la app del reloj.")
            val cuerpo = r.body ?: throw IOException("Jarvis no mandó el archivo.")
            val total = cuerpo.contentLength().takeIf { it > 0 } ?: p.tamano
            var bajado = 0L
            var ultimo = -1
            cuerpo.byteStream().use { entrada ->
                parcial.outputStream().use { salida ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val n = entrada.read(buffer)
                        if (n < 0) break
                        salida.write(buffer, 0, n)
                        bajado += n
                        val pc = if (total > 0) ((bajado * 100) / total).toInt() else 0
                        if (pc >= ultimo + 10) { ultimo = pc; progreso(pc.coerceAtMost(100)) }
                    }
                }
            }
        }
        if (sha256(parcial) != p.sha256) {
            parcial.delete()
            throw IOException("La app del reloj llegó dañada (no cuadra el sha256).")
        }
        @Suppress("DEPRECATION")
        val info = contexto.packageManager.getPackageArchiveInfo(parcial.path, 0)
        if (info?.packageName != InstaladorReloj.PAQUETE || InstaladorReloj.codigoDe(info) != p.versionCode) {
            parcial.delete()
            throw IOException("Lo que bajó no es la app del reloj anunciada.")
        }
        if (!parcial.renameTo(destino)) throw IOException("No pude guardar la app del reloj.")
        return destino
    }

    private fun sha256(archivo: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        archivo.inputStream().use { entrada ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val n = entrada.read(buffer)
                if (n < 0) break
                md.update(buffer, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}
