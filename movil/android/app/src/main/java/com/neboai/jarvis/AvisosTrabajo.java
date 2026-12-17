package com.neboai.jarvis;

import android.content.Context;
import android.webkit.CookieManager;

import androidx.annotation.NonNull;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;

/**
 * El respaldo de los avisos del teléfono (APK v15). Cada 15 minutos (lo mínimo de
 * WorkManager; con el teléfono dormido Android lo corre en sus ventanas de mantenimiento):
 *
 *  - si la conexión en vivo de AvisosServicio está viva, no hace nada;
 *  - si no, trae los avisos de una vez (GET /api/avisos/telefono/pendientes, la misma lista
 *    que manda la conexión en vivo, con la cookie de la app) y los muestra con el mismo
 *    «mostrados»: nada sale dos veces;
 *  - y vuelve a arrancar el servicio. Android 12+ solo lo deja desde segundo plano si Jarvis
 *    tiene «Batería sin restricciones»; si no, el servicio vuelve al abrir la app y mientras
 *    tanto los avisos llegan por aquí, con hasta 15 min (o más, si el teléfono duerme) de
 *    atraso.
 *
 * Sin Firebase ni Google Play Services, a propósito.
 */
public class AvisosTrabajo extends Worker {
    static final String NOMBRE = "jarvis-avisos";

    public AvisosTrabajo(@NonNull Context contexto, @NonNull WorkerParameters parametros) {
        super(contexto, parametros);
    }

    static void programar(Context c) {
        try {
            PeriodicWorkRequest pedido = new PeriodicWorkRequest.Builder(AvisosTrabajo.class, 15, TimeUnit.MINUTES)
                    .setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                    .build();
            WorkManager.getInstance(c).enqueueUniquePeriodicWork(NOMBRE, ExistingPeriodicWorkPolicy.KEEP, pedido);
        } catch (Exception e) {
            // sin WorkManager (no debería pasar): queda la conexión en vivo
        }
    }

    static void cancelar(Context c) {
        try {
            WorkManager.getInstance(c).cancelUniqueWork(NOMBRE);
        } catch (Exception e) {
            // nada que cancelar
        }
    }

    @NonNull
    @Override
    public Result doWork() {
        Context c = getApplicationContext();
        if (!AvisosServicio.activado(c)) {
            cancelar(c);
            return Result.success();
        }
        EstadoTelefono.reportar(c, false);   // cómo están los permisos (como mucho cada ~15 min)
        if (AvisosServicio.viva()) return Result.success();
        AvisosServicio.arrancar(c);   // puede negarse en segundo plano: igual se traen los avisos
        try {
            JSONObject respuesta = traer(c);
            if (respuesta != null) {
                AvisosServicio.crearCanales(c);
                AvisosServicio.aplicar(c, respuesta.optJSONArray("avisos"));
            }
        } catch (Exception e) {
            // sin red o respuesta rota: la próxima vuelta
        }
        return Result.success();
    }

    /** La lista de avisos sin ver, o null si no hubo (sin sesión, sin red, otro error). */
    static JSONObject traer(Context c) throws Exception {
        String base = AvisosServicio.prefs(c).getString("base", AvisosServicio.BASE);
        HttpURLConnection con = (HttpURLConnection) new URL(base + "/api/avisos/telefono/pendientes").openConnection();
        try {
            con.setConnectTimeout(15000);
            con.setReadTimeout(20000);
            con.setInstanceFollowRedirects(false);   // la cookie de Jarvis no sale a ningún otro lado
            con.setRequestProperty("Accept", "application/json");
            String cookie = CookieManager.getInstance().getCookie(base);
            if (cookie != null) con.setRequestProperty("Cookie", cookie);
            con.setRequestProperty(com.neboai.jarvis.actualizacion.Actualizador.CABECERA,
                    String.valueOf(com.neboai.jarvis.actualizacion.Actualizador.versionInstalada(c)));
            if (con.getResponseCode() != 200) return null;
            try (InputStream entrada = con.getInputStream()) {
                ByteArrayOutputStream salida = new ByteArrayOutputStream();
                byte[] trozo = new byte[8192];
                int n;
                while ((n = entrada.read(trozo)) > 0) {
                    salida.write(trozo, 0, n);
                    if (salida.size() > 512 * 1024) return null;   // nada razonable pesa tanto
                }
                return new JSONObject(salida.toString(StandardCharsets.UTF_8.name()));
            }
        } finally {
            con.disconnect();
        }
    }
}
