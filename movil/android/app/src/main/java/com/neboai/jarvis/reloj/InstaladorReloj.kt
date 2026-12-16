package com.neboai.jarvis.reloj

import android.content.Context
import android.content.pm.PackageInfo
import android.os.Build
import androidx.core.content.pm.PackageInfoCompat
import com.flyfishxu.kadb.Kadb
import com.flyfishxu.kadb.cert.KadbCert
import com.flyfishxu.kadb.cert.OkioFilePrivateKeyStore
import okio.Path.Companion.toOkioPath
import java.io.File

/**
 * Instala la app de Jarvis en el reloj (Wear OS) desde el telefono, por Wi-Fi, sin Play
 * Store ni computadora: lo mismo que `adb pair` + `adb connect` + `adb install`, con la
 * libreria Kadb.
 *
 * 1. Emparejar: con el codigo de 6 numeros de «Vincular nuevo dispositivo» del reloj
 *    (Opciones de desarrollador > Depuracion inalambrica). Una vez por reloj: la llave
 *    queda guardada en el telefono y el reloj confia en ella.
 * 2. Conectar a la depuracion inalambrica del reloj (o a IP:5555, la vieja, que en vez
 *    de codigo pregunta «¿Permitir depuracion?» en el reloj).
 * 3. Instalar la version mas nueva de la app del reloj: la que publica Jarvis (bajada con
 *    [DescargaReloj], desde el APK v13) o la que viene dentro de esta app
 *    (assets/reloj/jarvis-reloj.apk). Asi una version nueva del reloj ya no pide un APK
 *    nuevo del telefono. Para ACTUALIZAR basta conectar: el reloj ya esta emparejado (solo
 *    hay que encender su depuracion inalambrica); no se toca su vinculo con la cuenta.
 *    Ademas se le da «Instalar apps desconocidas» a la app del reloj: con eso (v2.3+) se
 *    actualiza sola desde el reloj, sin ADB (Actualizacion.kt en jarvis-reloj).
 * 4. Darle el microfono y abrirla con el codigo de Integraciones: se vincula sola a la
 *    cuenta de la persona (la app del reloj lo lee desde la v2.1).
 * 5. Dejarle la hora bien: hora automatica (por internet) y la zona horaria del telefono. Un
 *    reloj instalado asi no esta emparejado con la app oficial del telefono, que es la que
 *    normalmente le pone la hora: sin esto quedaba con otra zona y la hora corrida.
 * 6. Apagar la depuracion inalambrica del reloj (gasta bateria y queda abierta).
 */
class InstaladorReloj(private val contexto: Context, private val aviso: (paso: String, texto: String) -> Unit) {

    class Falla(mensaje: String) : Exception(mensaje)

    data class Resultado(val version: String?, val modelo: String, val vinculado: Boolean, val yaEstaba: Boolean = false,
                         val reinstalada: Boolean = false)

    /** El APK que se va a instalar y su version. */
    private data class Apk(val archivo: File, val codigo: Int, val nombre: String?)

    private val buscador = BuscadorAdb(contexto)

    init {
        // La identidad ADB de este telefono, la misma siempre: al emparejar el reloj
        // confia en ella y despues basta conectar.
        val archivo = File(contexto.filesDir, "adb/adbkey")
        archivo.parentFile?.mkdirs()
        KadbCert.configure(OkioFilePrivateKeyStore(archivo.toOkioPath()))
    }

    suspend fun instalar(
        codigoAdb: String?,
        emparejarEn: String?,
        conectarEn: String?,
        vinculo: String?,
        apagarDepuracion: Boolean,
        base: String? = null,
        actualizar: Boolean = false,
    ): Resultado {
        var hostDelReloj: String? = null

        // 0. La version a instalar: antes de tocar el reloj (bajarla tarda y el ADB no espera).
        val apk = elegirApk(base)

        // 1. Emparejar (si dieron el codigo del reloj).
        if (!codigoAdb.isNullOrBlank()) {
            val codigo = codigoAdb.filter { it.isDigit() }
            if (codigo.length != 6) throw Falla("El código del reloj tiene 6 números.")
            val (host, puerto) = direccion(emparejarEn) ?: run {
                aviso("buscando", "Buscando el reloj en el Wi-Fi…")
                val s = buscador.buscar(BuscadorAdb.EMPAREJAR, 12) { it.isNotEmpty() }.firstOrNull()
                    ?: throw Falla("No encuentro el reloj. En el reloj deja abierta la pantalla con el código "
                        + "(Depuración inalámbrica › Vincular nuevo dispositivo) y revisa que el teléfono y el reloj "
                        + "estén en el mismo Wi-Fi.")
                s.host to s.puerto
            }
            aviso("emparejando", "Emparejando con el reloj…")
            try {
                Kadb.pair(host, puerto, codigo)
            } catch (e: Exception) {
                throw Falla("El reloj no aceptó el código. Revisa los 6 números o pide uno nuevo en el reloj "
                    + "(se cambia cada vez que abres «Vincular nuevo dispositivo"
                    + "»). (${e.message ?: e.javaClass.simpleName})")
            }
            hostDelReloj = host
        }

        // 2. Conectar.
        val (host, puerto) = direccion(conectarEn) ?: run {
            aviso("buscando", "Buscando la depuración del reloj…")
            val todos = buscador.buscar(BuscadorAdb.CONECTAR, 15) { lista ->
                hostDelReloj == null || lista.any { it.host == hostDelReloj }
            }
            val s = todos.firstOrNull { it.host == hostDelReloj } ?: todos.singleOrNull()
            when {
                s != null -> s.host to s.puerto
                hostDelReloj != null -> hostDelReloj to 5555
                todos.size > 1 -> throw Falla("Hay varios aparatos con la depuración abierta en este Wi-Fi. "
                    + "Escribe la IP y el puerto que muestra el reloj.")
                else -> throw Falla("No encuentro el reloj. Revisa que «Depuración inalámbrica» siga encendida en el "
                    + "reloj y que esté en el mismo Wi-Fi que el teléfono.")
            }
        }
        aviso("conectando", "Conectando con el reloj… Si en el reloj sale «¿Permitir depuración?», marca "
            + "«Permitir siempre» y acepta.")
        val adb = try {
            Kadb.create(host, puerto, connectTimeout = 10_000, socketTimeout = 120_000).also {
                // La primera orden abre la conexion (y la pregunta del reloj si hace falta).
                it.shell("echo ok")
            }
        } catch (e: Exception) {
            throw Falla("No pude conectar con el reloj en $host:$puerto. Si nunca lo emparejaste desde este teléfono, "
                + "escribe el código del reloj. (${e.message ?: e.javaClass.simpleName})")
        }

        adb.use {
            val props = adb.shell("getprop ro.build.characteristics; getprop ro.build.version.sdk; getprop ro.product.model")
                .output.lines().map { it.trim() }
            val modelo = props.getOrNull(2).orEmpty().ifBlank { "reloj" }
            if (props.getOrNull(0)?.contains("watch") != true) {
                throw Falla("Ese aparato ($modelo) no es un reloj Wear OS.")
            }
            if ((props.getOrNull(1)?.toIntOrNull() ?: 0) < 30) {
                throw Falla("El reloj ($modelo) necesita Wear OS 3 o más nuevo.")
            }

            // 3. Instalar (o nada, si al actualizar ya tiene esa version o una mas nueva).
            val version = apk.nombre
            val instalada = versionInstalada(adb)
            if (actualizar && instalada != null && instalada >= apk.codigo) {
                permitirQueSeActualiceSolo(adb)
                if (apagarDepuracion) runCatching { adb.shell("settings put global adb_wifi_enabled 0") }
                return Resultado(version, modelo, vinculado = false, yaEstaba = true)
            }
            aviso("instalando", "${if (instalada != null) "Actualizando" else "Instalando"} Jarvis"
                + "${version?.let { " v$it" } ?: ""} en el $modelo… (puede tardar un minuto)")
            val archivo = apk.archivo
            var reinstalada = false
            try {
                adb.install(archivo, "-r")
            } catch (e: Exception) {
                val m = e.message.orEmpty()
                when {
                    // Una version vieja firmada con otra llave: se quita y se pone la nueva.
                    "UPDATE_INCOMPATIBLE" in m || "SIGNATURES" in m -> {
                        aviso("instalando", "Quitando una versión vieja de Jarvis del reloj…")
                        adb.uninstall(PAQUETE)
                        adb.install(archivo)
                        reinstalada = true   // se perdio el vinculo con la cuenta
                    }
                    "VERSION_DOWNGRADE" in m -> adb.install(archivo, "-r", "-d")
                    else -> throw Falla("El reloj no dejó instalar Jarvis: ${m.ifBlank { e.javaClass.simpleName }}")
                }
            }

            // 4. Microfono, que se pueda actualizar solo, y vincular con la cuenta de la persona.
            runCatching { adb.shell("pm grant $PAQUETE android.permission.RECORD_AUDIO") }
            permitirQueSeActualiceSolo(adb)
            var vinculado = false
            if (!vinculo.isNullOrBlank()) {
                val limpio = vinculo.filter { it.isLetterOrDigit() }
                if (limpio.length in 4..12) {
                    aviso("vinculando", "Abriendo Jarvis en el reloj con tu cuenta…")
                    val r = adb.shell("am start -S -n $PAQUETE/.MainActivity --es vinculo $limpio")
                    vinculado = !r.allOutput.contains("Error")
                }
            }

            // 5. La hora del reloj: automatica, y en la zona del telefono.
            ponerHora(adb)

            // 6. Cerrar la puerta: la depuracion inalambrica abierta gasta bateria.
            if (apagarDepuracion) {
                aviso("terminando", "Apagando la depuración del reloj…")
                runCatching { adb.shell("settings put global adb_wifi_enabled 0") }
            }
            return Resultado(version, modelo, vinculado, reinstalada = reinstalada)
        }
    }

    /**
     * Hora automatica (el reloj la toma de internet) y la zona del telefono, puesta a mano: sin
     * SIM ni la app oficial emparejada, el reloj no sabe en que zona esta. Lo que falle no frena
     * la instalacion: se avisa y se puede poner en el reloj (Ajustes > Sistema > Fecha y hora).
     */
    private fun ponerHora(adb: Kadb) {
        val zona = java.util.TimeZone.getDefault().id
        if (!Regex("^[A-Za-z0-9_+\\-]+(/[A-Za-z0-9_+\\-]+)*$").matches(zona)) return
        aviso("terminando", "Poniendo la hora del reloj en automática y la zona $zona…")
        runCatching { adb.shell("settings put global auto_time 1") }
        runCatching { adb.shell("settings put global auto_time_zone 0") }
        // Android 12+ (Wear OS 4/5): el detector de zona acepta la zona «manual» de la shell.
        val nueva = runCatching {
            adb.shell("cmd time_zone_detector suggest_manual_time_zone --zone_id $zona").allOutput
        }.getOrDefault("")
        var puesta = runCatching { adb.shell("getprop persist.sys.timezone").output.trim() }.getOrDefault("")
        if (puesta != zona) {
            // Versiones viejas: IAlarmManager.setTimeZone (transaccion 3).
            runCatching { adb.shell("service call alarm 3 s16 $zona") }
            puesta = runCatching { adb.shell("getprop persist.sys.timezone").output.trim() }.getOrDefault("")
        }
        if (puesta != zona) {
            aviso("terminando", "No pude cambiar la zona del reloj ($puesta${if (nueva.isNotBlank()) ": ${nueva.trim().take(80)}" else ""}). "
                + "Ponla en el reloj: Ajustes > Sistema > Fecha y hora > Zona horaria.")
        }
    }

    /**
     * La mas nueva entre la que publica Jarvis y la que viene en la app. Si bajarla falla, la
     * de la app (se avisa). Sin [base] (o sin sesion), la de la app.
     */
    private fun elegirApk(base: String?): Apk {
        val incluida = apkDelReloj().let { Apk(it, codigoDe(info(it)) ?: 0, info(it)?.versionName) }
        if (base.isNullOrBlank() || !base.startsWith("https://")) return incluida
        val descarga = DescargaReloj(contexto, base)
        aviso("buscando", "Buscando la última versión de la app del reloj…")
        val publicada = descarga.publicada() ?: return incluida
        if (publicada.versionCode <= incluida.codigo) return incluida
        return try {
            val archivo = descarga.bajar(publicada) { pc ->
                aviso("bajando", "Bajando Jarvis v${publicada.versionName} para el reloj… $pc %")
            }
            Apk(archivo, publicada.versionCode, publicada.versionName)
        } catch (e: Exception) {
            aviso("bajando", "No pude bajar la v${publicada.versionName} (${e.message}); uso la v${incluida.nombre} "
                + "que trae la app.")
            incluida
        }
    }

    @Suppress("DEPRECATION")
    private fun info(apk: File): PackageInfo? =
        runCatching { contexto.packageManager.getPackageArchiveInfo(apk.path, 0) }.getOrNull()

    /** versionCode de la app del reloj ya instalada, o null si no esta. */
    private fun versionInstalada(adb: Kadb): Int? = runCatching {
        val salida = adb.shell("dumpsys package $PAQUETE | grep -m1 versionCode=").output
        Regex("versionCode=(\\d+)").find(salida)?.groupValues?.get(1)?.toInt()
    }.getOrNull()

    /**
     * «Instalar apps desconocidas» para la app del reloj: asi (v2.3+) se actualiza sola desde
     * el reloj con el instalador del sistema. En Wear OS esa opcion casi nunca esta en Ajustes:
     * por ADB es la forma segura. Si falla no pasa nada: se sigue actualizando desde aqui.
     */
    private fun permitirQueSeActualiceSolo(adb: Kadb) {
        runCatching { adb.shell("appops set $PAQUETE REQUEST_INSTALL_PACKAGES allow") }
    }

    /** El APK del reloj que viene en la app, copiado a la cache (Kadb lo lee de un archivo). */
    private fun apkDelReloj(): File {
        val destino = File(contexto.cacheDir, "reloj/jarvis-reloj.apk")
        destino.parentFile?.mkdirs()
        val tamano = runCatching { contexto.assets.openFd(ASSET).use { it.length } }.getOrDefault(-1L)
        if (!destino.exists() || destino.length() != tamano) {
            contexto.assets.open(ASSET).use { entrada -> destino.outputStream().use { entrada.copyTo(it) } }
        }
        return destino
    }

    /** Version de la app del reloj que trae este telefono (sin copiarla si ya esta). */
    fun versionIncluida(): String? = runCatching { info(apkDelReloj())?.versionName }.getOrNull()

    private fun direccion(texto: String?): Pair<String, Int>? {
        val t = texto?.trim().orEmpty()
        if (t.isEmpty()) return null
        val partes = t.split(":")
        val puerto = partes.getOrNull(1)?.toIntOrNull()
        if (partes.size != 2 || puerto == null || puerto !in 1..65535) {
            throw Falla("Escribe la dirección como la muestra el reloj, por ejemplo 192.168.1.50:37123.")
        }
        return partes[0] to puerto
    }

    companion object {
        const val PAQUETE = "ai.nebo.jarvisreloj"
        const val ASSET = "reloj/jarvis-reloj.apk"

        fun codigoDe(info: PackageInfo?): Int? =
            info?.let { PackageInfoCompat.getLongVersionCode(it).toInt() }
        val soportado = Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q
    }
}
