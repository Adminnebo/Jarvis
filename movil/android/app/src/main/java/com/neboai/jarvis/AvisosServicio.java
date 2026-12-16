package com.neboai.jarvis;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.webkit.CookieManager;

import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.Set;

/**
 * Notificaciones de los avisos importantes de WhatsApp (backend/avisos_telefono.py).
 *
 * Servicio en primer plano siempre conectado a /api/avisos/telefono con la cookie de la
 * sesión de la app (la misma del WebView). Cada vez que la lista de avisos sin ver cambia,
 * muestra los nuevos y quita de la barra los que ya no están (se leyó el chat en el
 * WhatsApp del teléfono o en Jarvis, o se tocó la notificación). Sin Firebase: por eso la
 * notificación fija y silenciosa, que es lo que deja a Android (y a Xiaomi) no matarlo.
 */
public class AvisosServicio extends Service {
    static final String PREFS = "avisos";
    static final String ABRIR = "com.neboai.jarvis.ABRIR_AVISO";
    static final String BASE = "https://asistente.neboaiconsulting.com";
    private static final String CANAL_FIJO = "avisos-conexion";
    private static final String CANAL_AVISOS = "avisos-whatsapp";
    // Lo que Jarvis entrega por su cuenta (backend/entrega.py: el resumen «Al día»…): llega por el
    // mismo flujo con "canal": "jarvis". Un APK sin este canal igual lo muestra, en el de WhatsApp.
    private static final String CANAL_JARVIS = "avisos-jarvis";
    private static final int FIJA = 7001;
    private static final int AVISO = 7002;   // cada aviso va con su id como etiqueta

    static volatile boolean conectado = false;
    static volatile String situacion = "";

    private volatile boolean seguir = true;
    private volatile HttpURLConnection conexion;
    private Thread hilo;

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean activado(Context c) {
        return prefs(c).getBoolean("activo", false);
    }

    static void arrancar(Context c) {
        try {
            ContextCompat.startForegroundService(c, new Intent(c, AvisosServicio.class));
        } catch (Exception e) {
            // Android no deja arrancarlo desde segundo plano: se arranca al abrir la app.
        }
    }

    static void detener(Context c) {
        c.stopService(new Intent(c, AvisosServicio.class));
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        SharedPreferences p = prefs(c);
        for (String id : p.getStringSet("mostrados", new HashSet<>())) nm.cancel(id, AVISO);
        p.edit().remove("mostrados").apply();
    }

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationManager nm = getSystemService(NotificationManager.class);
        NotificationChannel fijo = new NotificationChannel(CANAL_FIJO, "Conexión de avisos",
                NotificationManager.IMPORTANCE_MIN);
        fijo.setShowBadge(false);
        nm.createNotificationChannel(fijo);
        NotificationChannel avisos = new NotificationChannel(CANAL_AVISOS, "Mensajes importantes de WhatsApp",
                NotificationManager.IMPORTANCE_HIGH);
        avisos.setDescription("Los chats que Jarvis marca como importantes según tus reglas de Avisos.");
        nm.createNotificationChannel(avisos);
        NotificationChannel jarvis = new NotificationChannel(CANAL_JARVIS, "Resúmenes y recordatorios de Jarvis",
                NotificationManager.IMPORTANCE_HIGH);
        jarvis.setDescription("El resumen «Al día» y lo que Jarvis te recuerda.");
        nm.createNotificationChannel(jarvis);
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(FIJA, fija("Conectando…"), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            } else {
                startForeground(FIJA, fija("Conectando…"));
            }
        } catch (Exception e) {
            stopSelf();   // arranque desde segundo plano no permitido: al abrir la app se vuelve a intentar
            return;
        }
        hilo = new Thread(this::bucle, "avisos");
        hilo.start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!activado(this)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        seguir = false;
        conectado = false;
        HttpURLConnection c = conexion;
        if (c != null) c.disconnect();
        if (hilo != null) hilo.interrupt();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // ------------------------------------------------------------------ conexión

    private void bucle() {
        long espera = 5000;
        while (seguir) {
            int codigo;
            try {
                codigo = escuchar();
            } catch (Exception e) {
                codigo = -1;
            }
            conectado = false;
            if (!seguir) break;
            if (codigo == 0) espera = 5000;   // estuvo conectado: se cortó, se vuelve ya
            if (codigo == 401) {
                fijar("Abre Jarvis para volver a entrar");
                dormir(5 * 60 * 1000);
                continue;
            }
            fijar("Sin conexión con Jarvis, reintentando…");
            dormir(espera);
            espera = Math.min(espera * 2, 60000);
        }
    }

    /** 0 si estuvo conectado y se cortó; 401 sin sesión; otro código si el servidor no quiso. */
    private int escuchar() throws Exception {
        String base = prefs(this).getString("base", BASE);
        HttpURLConnection c = (HttpURLConnection) new URL(base + "/api/avisos/telefono").openConnection();
        conexion = c;
        try {
            c.setConnectTimeout(15000);
            c.setReadTimeout(100000);   // el servidor manda un latido cada 40 s
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("Accept", "text/event-stream");
            String cookie = CookieManager.getInstance().getCookie(base);
            if (cookie != null) c.setRequestProperty("Cookie", cookie);
            // La version de esta app (v14+): Jarvis avisa si hay una mas nueva (movil_version.py).
            c.setRequestProperty(com.neboai.jarvis.actualizacion.Actualizador.CABECERA,
                    String.valueOf(com.neboai.jarvis.actualizacion.Actualizador.versionInstalada(this)));
            int codigo = c.getResponseCode();
            if (codigo == 401 || codigo == 403 || (codigo >= 300 && codigo < 400)) return 401;
            if (codigo != 200) return codigo;
            conectado = true;
            fijar("Atento a tus avisos de WhatsApp");
            BufferedReader lector = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8));
            StringBuilder datos = new StringBuilder();
            String linea;
            while (seguir && (linea = lector.readLine()) != null) {
                if (linea.startsWith("data:")) {
                    datos.append(linea.substring(5).trim());
                } else if (linea.isEmpty() && datos.length() > 0) {
                    try {
                        aplicar(new JSONObject(datos.toString()).optJSONArray("avisos"));
                    } catch (Exception e) {
                        // un evento roto no corta la conexión
                    }
                    datos.setLength(0);
                }
            }
            return 0;
        } finally {
            c.disconnect();
        }
    }

    private void dormir(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException e) {
            seguir = false;
        }
    }

    // ------------------------------------------------------------------ notificaciones

    /** La lista entera de avisos sin ver: muestra los nuevos y quita los que ya no están. */
    private synchronized void aplicar(JSONArray lista) {
        if (lista == null) return;
        NotificationManager nm = getSystemService(NotificationManager.class);
        SharedPreferences p = prefs(this);
        Set<String> mostrados = new HashSet<>(p.getStringSet("mostrados", new HashSet<>()));
        Set<String> vigentes = new HashSet<>();
        for (int i = 0; i < lista.length(); i++) {
            JSONObject a = lista.optJSONObject(i);
            if (a == null) continue;
            String id = a.optString("id");
            if (id.isEmpty()) continue;
            vigentes.add(id);
            // Una vez mostrado no se vuelve a mostrar (aunque la persona lo haya quitado con el dedo).
            if (mostrados.add(id)) nm.notify(id, AVISO, aviso(a));
        }
        for (String id : new HashSet<>(mostrados)) {
            if (!vigentes.contains(id)) {
                nm.cancel(id, AVISO);
                mostrados.remove(id);
            }
        }
        p.edit().putStringSet("mostrados", mostrados).apply();
    }

    private Notification aviso(JSONObject a) {
        String id = a.optString("id");
        String texto = a.optString("texto");
        Intent abrir = new Intent(this, MainActivity.class).setAction(ABRIR)
                .putExtra("aviso", id).putExtra("jid", a.optString("jid"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent alTocar = PendingIntent.getActivity(this, id.hashCode(), abrir,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        boolean deJarvis = "jarvis".equals(a.optString("canal"));
        return new NotificationCompat.Builder(this, deJarvis ? CANAL_JARVIS : CANAL_AVISOS)
                .setSmallIcon(deJarvis ? android.R.drawable.ic_dialog_info : android.R.drawable.stat_notify_chat)
                .setContentTitle(a.optString("nombre", "WhatsApp"))
                .setContentText(texto)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(texto))
                .setCategory(deJarvis ? NotificationCompat.CATEGORY_REMINDER : NotificationCompat.CATEGORY_MESSAGE)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(alTocar)
                .setAutoCancel(true)
                .build();
    }

    private Notification fija(String texto) {
        situacion = texto;
        PendingIntent alTocar = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE);
        return new NotificationCompat.Builder(this, CANAL_FIJO)
                .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
                .setContentTitle("Jarvis")
                .setContentText(texto)
                .setOngoing(true)
                .setSilent(true)
                .setShowWhen(false)
                .setPriority(NotificationCompat.PRIORITY_MIN)
                .setContentIntent(alTocar)
                .build();
    }

    private void fijar(String texto) {
        if (texto.equals(situacion)) return;
        getSystemService(NotificationManager.class).notify(FIJA, fija(texto));
    }
}
