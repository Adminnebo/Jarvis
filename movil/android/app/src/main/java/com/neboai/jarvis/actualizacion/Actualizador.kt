package com.neboai.jarvis.actualizacion

import android.content.Context
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.webkit.CookieManager
import androidx.core.content.pm.PackageInfoCompat
import com.neboai.jarvis.BuildConfig
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/**
 * Bajar y comprobar la version nueva de ESTA app (desde la v14).
 *
 * Jarvis publica la ultima version (GET /api/movil/version y /api/movil/apk,
 * backend/movil_version.py). Aqui se baja con la sesion de la pagina (la cookie del WebView) y,
 * antes de dejar que Android la instale, se comprueba:
 *  - el sha256 que anuncio Jarvis,
 *  - que sea esta misma app (mismo paquete),
 *  - que su versionCode sea el anunciado y mas alto que el instalado,
 *  - que este firmada con la MISMA llave que la app instalada (Android tambien lo exige al
 *    actualizar; aqui se mira antes para no abrir el instalador con algo que va a fallar).
 */
class Actualizador(private val contexto: Context, base: String) {

    class Falla(mensaje: String) : Exception(mensaje)

    data class Publicada(val versionCode: Int, val versionName: String, val sha256: String,
                         val tamano: Long, val notas: String)

    private val base = base.trimEnd('/')

    private val http = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .followRedirects(false)   // la cookie de Jarvis no sale a ningun otro lado
        .build()

    private fun pedido(ruta: String): Request {
        val r = Request.Builder().url(base + ruta).header(CABECERA, versionInstalada(contexto).toString())
        CookieManager.getInstance().getCookie(base)?.takeIf { it.isNotBlank() }?.let { r.header("Cookie", it) }
        return r.build()
    }

    /** Lo que publica Jarvis, o null si no publica nada. Lanza si no hay red. */
    fun publicada(): Publicada? {
        http.newCall(pedido("/api/movil/version")).execute().use { r ->
            if (r.code == 404) return null
            if (r.code == 401) throw Falla("Tu sesión de ${BuildConfig.NOMBRE} venció: vuelve a entrar y prueba otra vez.")
            if (!r.isSuccessful) throw Falla("${BuildConfig.NOMBRE} respondió ${r.code} al buscar la versión nueva.")
            val j = JSONObject(r.body?.string().orEmpty())
            val code = j.optInt("versionCode", 0)
            val sha = j.optString("sha256").lowercase()
            if (code <= 0 || sha.length != 64) return null
            return Publicada(code, j.optString("versionName").ifBlank { code.toString() }, sha,
                j.optLong("tamano"), j.optString("notas"))
        }
    }

    /** Baja (o reusa si ya estaba) el APK publicado y lo comprueba. Lanza [Falla] si no cuadra. */
    fun bajar(p: Publicada, progreso: (porciento: Int) -> Unit): File {
        // En la cache: el FileProvider de la app ya la comparte (res/xml/file_paths, cache-path).
        val dir = File(contexto.cacheDir, "actualizacion").apply { mkdirs() }
        val destino = File(dir, "jarvis-${p.versionCode}.apk")
        if (destino.exists() && sha256(destino) == p.sha256) {
            comprobar(destino, p)
            return destino
        }
        dir.listFiles()?.forEach { it.delete() }

        val parcial = File(dir, "bajando.parcial")
        http.newCall(pedido("/api/movil/apk")).execute().use { r ->
            if (!r.isSuccessful) throw Falla("${BuildConfig.NOMBRE} respondió ${r.code} al bajar la app nueva.")
            val cuerpo = r.body ?: throw Falla("${BuildConfig.NOMBRE} no mandó el archivo.")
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
                        if (pc >= ultimo + 5) { ultimo = pc; progreso(pc.coerceAtMost(100)) }
                    }
                }
            }
        }
        if (sha256(parcial) != p.sha256) {
            parcial.delete()
            throw Falla("La app nueva llegó dañada (no cuadra el sha256). Prueba otra vez.")
        }
        try {
            comprobar(parcial, p)
        } catch (e: Falla) {
            parcial.delete()
            throw e
        }
        if (!parcial.renameTo(destino)) throw IOException("No pude guardar la app nueva.")
        return destino
    }

    /** Mismo paquete, version anunciada y mas alta que la instalada, y la misma firma. */
    private fun comprobar(apk: File, p: Publicada) {
        val pm = contexto.packageManager
        val nueva = infoDelArchivo(apk) ?: throw Falla("Lo que bajó no es una app de Android.")
        if (nueva.packageName != contexto.packageName) throw Falla("Lo que bajó no es la app de ${BuildConfig.NOMBRE}.")
        val codigo = PackageInfoCompat.getLongVersionCode(nueva).toInt()
        if (codigo != p.versionCode) throw Falla("Lo que bajó no es la versión anunciada.")
        if (codigo <= versionInstalada(contexto)) throw Falla("Ya tienes esta versión o una más nueva.")
        val instalada = pm.getPackageInfo(contexto.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
        val firmaNueva = huellas(nueva)
        if (firmaNueva.isEmpty() || firmaNueva != huellas(instalada)) {
            throw Falla("La app nueva no tiene la misma firma que la instalada: Android no dejaría "
                + "actualizar. Avísale al equipo de Nebo.")
        }
    }

    @Suppress("DEPRECATION")
    private fun infoDelArchivo(apk: File): PackageInfo? {
        val pm = contexto.packageManager
        // Con GET_SIGNING_CERTIFICATES algunas versiones de Android no llenan signingInfo para un
        // archivo: entonces se pide con GET_SIGNATURES (huellas usa la que venga).
        val conCertificados = runCatching {
            pm.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNING_CERTIFICATES)
        }.getOrNull()
        if (conCertificados?.signingInfo != null) return conCertificados
        return runCatching { pm.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNATURES) }.getOrNull()
            ?: conCertificados
    }

    /** SHA-256 de los certificados con que esta firmado el APK (sin el historial de rotacion). */
    @Suppress("DEPRECATION")
    private fun huellas(info: PackageInfo): Set<String> {
        val firmas = info.signingInfo?.apkContentsSigners?.takeIf { it.isNotEmpty() } ?: info.signatures ?: return emptySet()
        return firmas.map { hex(MessageDigest.getInstance("SHA-256").digest(it.toByteArray())) }.toSet()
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
        return hex(md.digest())
    }

    private fun hex(bytes: ByteArray) = bytes.joinToString("") { "%02x".format(it) }

    companion object {
        /** La cabecera con que la app le dice a su asistente la version (movil_version.py). */
        const val CABECERA = "X-${BuildConfig.NOMBRE}-Movil-Version"

        @JvmStatic
        fun versionInstalada(contexto: Context): Int = runCatching {
            PackageInfoCompat.getLongVersionCode(contexto.packageManager.getPackageInfo(contexto.packageName, 0)).toInt()
        }.getOrDefault(0)

        @JvmStatic
        fun nombreInstalado(contexto: Context): String = runCatching {
            contexto.packageManager.getPackageInfo(contexto.packageName, 0).versionName
        }.getOrNull() ?: versionInstalada(contexto).toString()
    }
}
