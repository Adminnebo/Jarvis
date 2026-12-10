package com.neboai.jarvis.lentes.audio

import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Ganancia adaptativa para el audio que se manda a reconocer.
 *
 * El microfono de unos lentes por SCO entrega niveles bajos: hablas normal y el
 * pico se queda en unos pocos miles de 32767. Un reconocedor con eso oye una
 * voz lejana y empieza a confundir consonantes. Subirle el nivel antes de
 * mandarlo es la mejora de transcripcion mas directa que puede hacer la app.
 *
 * Dos reglas para no arruinarlo:
 *
 * - **Nunca atenua.** Si ya hablas fuerte, esto no toca nada.
 * - **No amplifica el silencio.** Los lotes por debajo del umbral de voz pasan
 *   intactos. Subir el ruido de fondo ensuciaria la deteccion de fin de habla y
 *   haria que Gemini creyera que sigues hablando, que es latencia disfrazada de
 *   mejora de calidad.
 */
class Ganancia(
    private val objetivo: Int = 18_000,
    private val maxima: Float = 6f,
    private val umbralVoz: Int = 500,
) {
    private var actual = 1f

    fun aplicar(muestras: ShortArray): ShortArray {
        val pico = muestras.maxOfOrNull { abs(it.toInt()) } ?: 0
        if (pico < umbralVoz) return muestras

        val deseada = (objetivo.toFloat() / pico).coerceIn(1f, maxima)
        // Suavizado entre lotes: saltar de golpe se oye como bombeo y le mete
        // al reconocedor cambios de nivel que no estan en la voz.
        actual = actual * 0.7f + deseada * 0.3f
        if (actual <= 1.01f) return muestras

        return ShortArray(muestras.size) { i ->
            (muestras[i] * actual).roundToInt().coerceIn(-32_768, 32_767).toShort()
        }
    }

    /** El factor que se esta aplicando, para poder mostrarlo. */
    fun factor(): Float = actual
}

/**
 * Dice si el enlace Bluetooth esta trayendo voz de banda ancha o de banda
 * estrecha, que es el techo de todo lo demas.
 *
 * HFP negocia dos codecs: mSBC (16 kHz de verdad) y CVSD (8 kHz, calidad de
 * telefono fijo). Android entrega 16 kHz en los dos casos —el segundo
 * interpolado— asi que desde el codigo se ven identicos. La diferencia esta en
 * el espectro: con CVSD no hay nada por encima de 4 kHz, y ahi arriba es donde
 * viven las consonantes que separan "seis" de "diez".
 *
 * Esto no es un analizador de espectro: es un pasa-altos de primer orden que
 * compara energias. Alcanza para responder la unica pregunta que importa
 * cuando la transcripcion sale mal: ¿es culpa del enlace, o queda margen?
 */
class AnalisisDeBanda(private val umbralVoz: Int = 500) {

    private var agudos = 0.0
    private var total = 0.0
    private var muestrasDeVoz = 0
    private var dicho = false

    fun observar(muestras: ShortArray) {
        if (dicho || muestras.size < 2) return
        val pico = muestras.maxOfOrNull { abs(it.toInt()) } ?: 0
        if (pico < umbralVoz) return   // solo medimos sobre voz, no sobre ruido

        for (i in 1 until muestras.size) {
            val x = muestras[i].toDouble()
            val alto = (x - muestras[i - 1]) / 2.0
            agudos += alto * alto
            total += x * x
        }
        muestrasDeVoz += muestras.size
    }

    /**
     * El veredicto, una sola vez, cuando ya hubo un segundo de voz.
     *
     * El porcentaje es comparativo, no absoluto: sirve para poner dos
     * dispositivos uno al lado del otro. El corte de 2 % es una referencia
     * medida a ojo, no una constante de la fisica; lo que no admite duda es que
     * un numero cercano a cero significa que arriba de 4 kHz no llega nada.
     */
    fun veredicto(): String? {
        if (dicho || muestrasDeVoz < MUESTRAS_MINIMAS || total <= 0.0) return null
        dicho = true
        val porcentaje = ((agudos / total) * 100).roundToInt()
        val lectura = if (porcentaje < 2) {
            "parece banda estrecha (8 kHz): la voz llega sin agudos y eso le pone techo a la transcripcion"
        } else {
            "hay agudos: el enlace no es el cuello de botella"
        }
        return "energia sobre 4 kHz: $porcentaje% — $lectura"
    }

    private companion object {
        /** Un segundo de voz a 16 kHz. Menos que esto no promedia nada. */
        const val MUESTRAS_MINIMAS = 16_000
    }
}
