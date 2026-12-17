package com.neboai.jarvis;

import android.Manifest;
import android.app.NotificationManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.PowerManager;
import android.webkit.CookieManager;

import androidx.core.app.NotificationManagerCompat;
import androidx.core.content.ContextCompat;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

/**
 * Cómo tiene este teléfono los permisos de Jarvis (APK v15), para verlo sin preguntarle a la
 * persona: en Integraciones › Avisos y, para los superadmins, en Cuentas.
 *
 * Se manda a POST /api/avisos/telefono/estado al abrir y al volver a la app, desde el servicio
 * de avisos al conectarse y desde el respaldo de cada 15 min. Como mucho una vez cada ~15 min,
 * salvo que algo haya cambiado (p. ej. acaba de dar «Batería sin restricciones»).
 *
 * Solo esto: avisos encendidos, permiso de notificaciones (y de cada canal), batería sin
 * restricciones, conectado ahora, permiso de micrófono, versión de la app, versión de Android,
 * fabricante y modelo, y cómo están los lentes (lentes/EstadoLentes). «aparato» es un id al azar que crea la app (para distinguir dos
 * teléfonos de la misma persona); nada de IMEI, número de serie ni otros identificadores.
 */
final class EstadoTelefono {
    private static final long CADA_MS = 14 * 60 * 1000;   // el respaldo corre cada 15: que siempre pase
    private static final Object CANDADO = new Object();

    private EstadoTelefono() {
    }

    /** Un id al azar de esta instalación (se crea la primera vez). */
    static String aparato(Context c) {
        SharedPreferences p = AvisosServicio.prefs(c);
        String id = p.getString("aparato", null);
        if (id == null) {
            id = UUID.randomUUID().toString();
            p.edit().putString("aparato", id).apply();
        }
        return id;
    }

    static JSONObject leer(Context c) throws Exception {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        PowerManager pm = c.getSystemService(PowerManager.class);
        JSONObject o = new JSONObject();
        o.put("aparato", aparato(c));
        o.put("avisos", AvisosServicio.activado(c));
        o.put("notificaciones", NotificationManagerCompat.from(c).areNotificationsEnabled());
        o.put("canal_jarvis", AvisosServicio.canalEncendido(nm, "avisos-jarvis"));
        o.put("canal_whatsapp", AvisosServicio.canalEncendido(nm, "avisos-whatsapp"));
        o.put("bateria", pm != null && pm.isIgnoringBatteryOptimizations(c.getPackageName()));
        o.put("microfono", ContextCompat.checkSelfPermission(c, Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED);
        o.put("version", com.neboai.jarvis.actualizacion.Actualizador.versionInstalada(c));
        o.put("android", Build.VERSION.SDK_INT);
        o.put("fabricante", corto(Build.MANUFACTURER));
        o.put("modelo", corto(Build.MODEL));
        try {
            com.neboai.jarvis.lentes.EstadoLentes.agregar(c, o, AvisosServicio.prefs(c));
        } catch (Throwable t) {
            // sin lo de los lentes: el resto del reporte sirve igual
        }
        return o;
    }

    private static String corto(String texto) {
        String t = texto == null ? "" : texto.replaceAll("[^A-Za-z0-9 _.+()-]", "").trim();
        return t.length() > 40 ? t.substring(0, 40) : t;
    }

    /** Desde el hilo principal (el plugin): sin esperar la red. */
    static void reportarEnOtroHilo(Context c) {
        Context app = c.getApplicationContext();
        new Thread(() -> reportar(app, false), "estado-telefono").start();
    }

    /** Lo manda si cambió algo o pasaron ~15 min (forzar: siempre). Nunca lanza. */
    static void reportar(Context c, boolean forzar) {
        synchronized (CANDADO) {
            try {
                JSONObject estado = leer(c);
                estado.put("conectado", AvisosServicio.viva());
                // «conectado» va y viene con cada corte: solo lo demás cuenta como cambio.
                JSONObject sinConexion = new JSONObject(estado.toString());
                sinConexion.remove("conectado");
                String firma = sinConexion.toString();
                SharedPreferences p = AvisosServicio.prefs(c);
                long ahora = System.currentTimeMillis();
                if (!forzar && firma.equals(p.getString("estado_firma", ""))
                        && ahora - p.getLong("estado_enviado", 0) < CADA_MS) {
                    return;
                }
                if (enviar(c, estado) == 200) {
                    p.edit().putString("estado_firma", firma).putLong("estado_enviado", ahora).apply();
                }
            } catch (Exception e) {
                // sin red o sin sesión: la próxima vez
            }
        }
    }

    private static int enviar(Context c, JSONObject estado) throws Exception {
        String base = AvisosServicio.prefs(c).getString("base", AvisosServicio.BASE);
        String cookie = CookieManager.getInstance().getCookie(base);
        if (cookie == null || cookie.isEmpty()) return -1;   // sin sesión: nada que decir
        HttpURLConnection con = (HttpURLConnection) new URL(base + "/api/avisos/telefono/estado").openConnection();
        try {
            con.setConnectTimeout(15000);
            con.setReadTimeout(15000);
            con.setInstanceFollowRedirects(false);   // la cookie de Jarvis no sale a ningún otro lado
            con.setRequestMethod("POST");
            con.setDoOutput(true);
            con.setRequestProperty("Content-Type", "application/json");
            con.setRequestProperty("Cookie", cookie);
            con.setRequestProperty(com.neboai.jarvis.actualizacion.Actualizador.CABECERA,
                    String.valueOf(com.neboai.jarvis.actualizacion.Actualizador.versionInstalada(c)));
            try (OutputStream salida = con.getOutputStream()) {
                salida.write(estado.toString().getBytes(StandardCharsets.UTF_8));
            }
            return con.getResponseCode();
        } finally {
            con.disconnect();
        }
    }
}
