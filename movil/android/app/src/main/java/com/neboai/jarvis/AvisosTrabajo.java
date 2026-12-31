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
 * La revisión de fondo de los avisos (v15, sin notificación fija ni servicio en primer plano).
 *
 * Trae de una vez (GET /api/avisos/telefono/pendientes?programados=1) la lista de avisos sin
 * ver, que muestra Avisos.aplicar, y lo que tiene hora en las próximas horas, que queda en
 * alarmas locales (Alarmas). La corren WorkManager cada 15 min (lo mínimo; con el teléfono
 * quieto Android la junta en sus ventanas de mantenimiento), la alarma de revisión de cada
 * 15 min (AvisosAlarma), la app al abrirse y, desde la v16, la señal de Firebase
 * (AvisoInstantaneo), que la adelanta: lo demás queda de respaldo.
 */
public class AvisosTrabajo extends Worker {
    static final String NOMBRE = "jarvis-avisos";
    private static final Object CANDADO = new Object();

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
            // sin WorkManager (no debería pasar): queda la alarma de revisión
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
        if (!Avisos.activado(c)) {
            cancelar(c);
            return Result.success();
        }
        Alarmas.programarRevision(c);   // por si Android borró la alarma (app forzada a cerrar)
        revisar(c, 5 * 60 * 1000L);
        return Result.success();   // un fallo de red se reintenta en la próxima vuelta
    }

    /** Hace una revisión si la última fue hace más de `minimoMs` (0 = siempre). Bloqueante. */
    static void revisar(Context c, long minimoMs) {
        synchronized (CANDADO) {
            long ahora = System.currentTimeMillis();
            if (ahora - Avisos.prefs(c).getLong("ultima_revision", 0) < minimoMs) return;
            try {
                JSONObject respuesta = traer(c);
                if (respuesta != null) {
                    Avisos.crearCanales(c);
                    Avisos.aplicar(c, respuesta.optJSONArray("avisos"));
                    Alarmas.sincronizar(c, respuesta.optJSONArray("programados"));
                    Avisos.prefs(c).edit().putLong("ultima_revision", ahora).apply();
                    AvisoInstantaneo.configurar(c, respuesta.optJSONObject("firebase"));
                }
            } catch (Exception e) {
                // sin red o respuesta rota: la próxima vuelta
            }
        }
        EstadoTelefono.reportar(c, false);   // cómo están los permisos (como mucho cada ~15 min)
    }

    static void revisarEnOtroHilo(Context c, long minimoMs) {
        Context app = c.getApplicationContext();
        new Thread(() -> revisar(app, minimoMs), "avisos-revision").start();
    }

    /** La lista de avisos sin ver y lo programado, o null si no hubo (sin sesión, sin red, otro error). */
    static JSONObject traer(Context c) throws Exception {
        String base = Avisos.prefs(c).getString("base", Avisos.BASE);
        HttpURLConnection con = (HttpURLConnection) new URL(base + "/api/avisos/telefono/pendientes?programados=1")
                .openConnection();
        try {
            con.setConnectTimeout(8000);   // al despertar por una alarma Android da ~10 s
            con.setReadTimeout(15000);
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
