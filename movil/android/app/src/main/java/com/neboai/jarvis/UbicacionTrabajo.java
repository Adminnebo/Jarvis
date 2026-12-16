package com.neboai.jarvis;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationManager;
import android.os.Build;
import android.os.CancellationSignal;
import android.webkit.CookieManager;

import androidx.annotation.NonNull;
import androidx.core.content.ContextCompat;
import androidx.work.Constraints;
import androidx.work.ExistingPeriodicWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.PeriodicWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Cada 15 minutos (lo mínimo de WorkManager, y Android puede espaciarlo para ahorrar batería)
 * manda la ubicación aproximada a /api/recordatorios-ubicacion con la cookie de la app.
 * Si el servidor dice 409 (la persona apagó «Compartir ubicación» desde otro aparato), se
 * apaga solo. Sin «Permitir siempre», con la app cerrada Android no da la ubicación y no se
 * manda nada (con la app abierta la manda web/ubicacion.js).
 */
public class UbicacionTrabajo extends Worker {
    static final String NOMBRE = "jarvis-ubicacion";
    private static final long VIGENTE_MS = 10 * 60 * 1000;   // una lectura más vieja se pide de nuevo
    private static final java.util.concurrent.Executor HILO = Executors.newSingleThreadExecutor();

    public UbicacionTrabajo(@NonNull Context contexto, @NonNull WorkerParameters parametros) {
        super(contexto, parametros);
    }

    static void programar(Context c) {
        PeriodicWorkRequest pedido = new PeriodicWorkRequest.Builder(UbicacionTrabajo.class, 15, TimeUnit.MINUTES)
                .setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build();
        WorkManager.getInstance(c).enqueueUniquePeriodicWork(NOMBRE, ExistingPeriodicWorkPolicy.KEEP, pedido);
    }

    static void cancelar(Context c) {
        WorkManager.getInstance(c).cancelUniqueWork(NOMBRE);
    }

    @NonNull
    @Override
    public Result doWork() {
        Context c = getApplicationContext();
        if (!UbicacionPlugin.activa(c)) return Result.success();
        Location l = leer(c);
        if (l == null) return Result.success();
        int codigo = enviar(c, l);
        if (codigo == 409) {
            UbicacionPlugin.prefs(c).edit().putBoolean("activa", false).apply();
            cancelar(c);
        }
        return Result.success();   // un fallo de red se reintenta en la próxima vuelta
    }

    /** La última ubicación aproximada; si es vieja, pide una nueva (hasta 20 s). Null si no hay. */
    static Location leer(Context c) {
        if (ContextCompat.checkSelfPermission(c, Manifest.permission.ACCESS_COARSE_LOCATION)
                != PackageManager.PERMISSION_GRANTED) return null;
        LocationManager lm = c.getSystemService(LocationManager.class);
        if (lm == null) return null;
        Location mejor = null;
        for (String proveedor : new String[] { LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER }) {
            try {
                Location l = lm.getLastKnownLocation(proveedor);
                if (l != null && (mejor == null || l.getTime() > mejor.getTime())) mejor = l;
            } catch (SecurityException | IllegalArgumentException e) {
                // ese proveedor no está o no hay permiso: el siguiente
            }
        }
        if (mejor != null && System.currentTimeMillis() - mejor.getTime() < VIGENTE_MS) return mejor;
        if (Build.VERSION.SDK_INT >= 30 && lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
            AtomicReference<Location> nueva = new AtomicReference<>();
            CountDownLatch listo = new CountDownLatch(1);
            CancellationSignal cancelar = new CancellationSignal();
            try {
                lm.getCurrentLocation(LocationManager.NETWORK_PROVIDER, cancelar, HILO,
                        l -> { nueva.set(l); listo.countDown(); });
                if (!listo.await(20, TimeUnit.SECONDS)) cancelar.cancel();
            } catch (SecurityException | IllegalArgumentException | InterruptedException e) {
                cancelar.cancel();
            }
            if (nueva.get() != null) return nueva.get();
        }
        return mejor;
    }

    /** El código HTTP de la respuesta, o -1 si no hubo red. */
    static int enviar(Context c, Location l) {
        String base = UbicacionPlugin.prefs(c).getString("base", AvisosServicio.BASE);
        HttpURLConnection con = null;
        try {
            JSONObject cuerpo = new JSONObject();
            cuerpo.put("lat", l.getLatitude());
            cuerpo.put("lon", l.getLongitude());
            if (l.hasAccuracy()) cuerpo.put("precision", l.getAccuracy());
            cuerpo.put("fuente", "telefono");
            byte[] datos = cuerpo.toString().getBytes(StandardCharsets.UTF_8);
            con = (HttpURLConnection) new URL(base + "/api/recordatorios-ubicacion").openConnection();
            con.setConnectTimeout(15000);
            con.setReadTimeout(15000);
            con.setInstanceFollowRedirects(false);
            con.setRequestMethod("POST");
            con.setDoOutput(true);
            con.setRequestProperty("Content-Type", "application/json");
            String cookie = CookieManager.getInstance().getCookie(base);
            if (cookie != null) con.setRequestProperty("Cookie", cookie);
            try (OutputStream salida = con.getOutputStream()) {
                salida.write(datos);
            }
            return con.getResponseCode();
        } catch (Exception e) {
            return -1;
        } finally {
            if (con != null) con.disconnect();
        }
    }
}
