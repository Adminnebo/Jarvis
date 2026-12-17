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
 *
 * v15: el ahorro de batería igual corta la conexión en segundo plano (Xiaomi, Samsung). Por
 * eso AvisosTrabajo mira cada 15 min si está viva y, si no, trae los avisos de una vez y
 * vuelve a arrancar este servicio. La notificación fija no cambia por cortes cortos: dice
 * «Jarvis activo» y solo pasa a «Sin conexión con Jarvis» tras 5 minutos sin conexión.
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
    /** Textos de la notificación fija: neutro mientras todo va bien o el corte es corto. */
    static final String ACTIVO = "Jarvis activo";
    static final String SIN_CONEXION = "Sin conexión con Jarvis";
    static final String SIN_SESION = "Abre Jarvis para volver a entrar";
    /** Recién tras este tiempo sin conexión la notificación fija lo dice. */
    static final long AVISAR_SIN_CONEXION_MS = 5 * 60 * 1000;
    /** El servidor manda algo cada 40 s: sin nada en este tiempo la conexión no está viva. */
    static final long VIVA_MS = 2 * 60 * 1000;

    static volatile boolean conectado = false;
    static volatile String situacion = "";
    /** Lo último que llegó por la conexión (un evento o un latido), en ms. */
    static volatile long ultimoDato = 0;
    /** Desde cuándo no hay conexión (0 = conectado o recién arrancado). */
    private volatile long sinConexionDesde = 0;

    private volatile boolean seguir = true;
    private volatile HttpURLConnection conexion;
    private Thread hilo;

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean activado(Context c) {
        return prefs(c).getBoolean("activo", false);
    }

    /** True si se pudo pedir el arranque (Android puede negarlo desde segundo plano). */
    static boolean arrancar(Context c) {
        AvisosTrabajo.programar(c);   // el respaldo cada 15 min, aunque el servicio no arranque
        try {
            ContextCompat.startForegroundService(c, new Intent(c, AvisosServicio.class));
            return true;
        } catch (Exception e) {
            // Android no deja arrancarlo desde segundo plano (sin «Batería sin restricciones»):
            // se arranca al abrir la app y mientras tanto AvisosTrabajo trae los avisos.
            return false;
        }
    }

    /** Un canal que todavía no existe cuenta como encendido (se crea encendido). */
    static boolean canalEncendido(NotificationManager nm, String id) {
        if (nm == null) return true;
        NotificationChannel canal = nm.getNotificationChannel(id);
        return canal == null || canal.getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    /** La conexión en vivo está abierta y se oyó al servidor hace poco. */
    static boolean viva() {
        return conectado && System.currentTimeMillis() - ultimoDato < VIVA_MS;
    }

    static void detener(Context c) {
        AvisosTrabajo.cancelar(c);
        c.stopService(new Intent(c, AvisosServicio.class));
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        SharedPreferences p = prefs(c);
        for (String id : p.getStringSet("mostrados", new HashSet<>())) nm.cancel(id, AVISO);
        p.edit().remove("mostrados").apply();
    }

    /** Los canales (también los usa AvisosTrabajo, que puede correr sin este servicio). */
    static void crearCanales(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        NotificationChannel fijo = new NotificationChannel(CANAL_FIJO, "Conexión de avisos",
                NotificationManager.IMPORTANCE_MIN);
        fijo.setShowBadge(false);
        fijo.setSound(null, null);
        fijo.enableVibration(false);
        nm.createNotificationChannel(fijo);
        NotificationChannel avisos = new NotificationChannel(CANAL_AVISOS, "Mensajes importantes de WhatsApp",
                NotificationManager.IMPORTANCE_HIGH);
        avisos.setDescription("Los chats que Jarvis marca como importantes según tus reglas de Avisos.");
        nm.createNotificationChannel(avisos);
        NotificationChannel jarvis = new NotificationChannel(CANAL_JARVIS, "Resúmenes y recordatorios de Jarvis",
                NotificationManager.IMPORTANCE_HIGH);
        jarvis.setDescription("El resumen «Al día» y lo que Jarvis te recuerda.");
        nm.createNotificationChannel(jarvis);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        crearCanales(this);
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(FIJA, fija(ACTIVO), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            } else {
                startForeground(FIJA, fija(ACTIVO));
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
        sinConexionDesde = System.currentTimeMillis();
        while (seguir) {
            int codigo;
            try {
                codigo = escuchar();
            } catch (Exception e) {
                codigo = -1;
            }
            conectado = false;
            if (!seguir) break;
            if (codigo == 0) {
                espera = 5000;   // estuvo conectado: se cortó, se vuelve ya
                sinConexionDesde = System.currentTimeMillis();
            }
            if (codigo == 401) {
                fijar(SIN_SESION);
                dormir(5 * 60 * 1000);
                continue;
            }
            // Un corte corto (cambio de red, el servidor se reinicia) no se anuncia: la
            // notificación fija solo cambia si lleva un rato largo sin conexión.
            boolean largo = System.currentTimeMillis() - sinConexionDesde >= AVISAR_SIN_CONEXION_MS;
            fijar(largo ? SIN_CONEXION : ACTIVO);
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
            ultimoDato = System.currentTimeMillis();
            sinConexionDesde = 0;
            fijar(ACTIVO);
            EstadoTelefono.reportar(this, false);   // ya en un hilo propio: aquí se puede esperar
            BufferedReader lector = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8));
            StringBuilder datos = new StringBuilder();
            String linea;
            while (seguir && (linea = lector.readLine()) != null) {
                ultimoDato = System.currentTimeMillis();   // también el latido: la conexión vive
                if (linea.startsWith("data:")) {
                    datos.append(linea.substring(5).trim());
                } else if (linea.isEmpty() && datos.length() > 0) {
                    try {
                        aplicar(this, new JSONObject(datos.toString()).optJSONArray("avisos"));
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

    private static final Object CANDADO = new Object();

    /**
     * La lista entera de avisos sin ver: muestra los nuevos y quita los que ya no están.
     * La llaman la conexión en vivo y la consulta de respaldo (AvisosTrabajo): «mostrados»
     * hace que un aviso salga una sola vez venga por donde venga.
     */
    static void aplicar(Context ctx, JSONArray lista) {
        if (lista == null) return;
        synchronized (CANDADO) {
            aplicarYa(ctx, lista);
        }
    }

    private static void aplicarYa(Context ctx, JSONArray lista) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        SharedPreferences p = prefs(ctx);
        Set<String> mostrados = new HashSet<>(p.getStringSet("mostrados", new HashSet<>()));
        Set<String> vigentes = new HashSet<>();
        for (int i = 0; i < lista.length(); i++) {
            JSONObject a = lista.optJSONObject(i);
            if (a == null) continue;
            String id = a.optString("id");
            if (id.isEmpty()) continue;
            vigentes.add(id);
            // Una vez mostrado no se vuelve a mostrar (aunque la persona lo haya quitado con el dedo).
            if (mostrados.add(id)) nm.notify(id, AVISO, aviso(ctx, a));
        }
        for (String id : new HashSet<>(mostrados)) {
            if (!vigentes.contains(id)) {
                nm.cancel(id, AVISO);
                mostrados.remove(id);
            }
        }
        p.edit().putStringSet("mostrados", mostrados).apply();
    }

    private static Notification aviso(Context ctx, JSONObject a) {
        String id = a.optString("id");
        String texto = a.optString("texto");
        Intent abrir = new Intent(ctx, MainActivity.class).setAction(ABRIR)
                .putExtra("aviso", id).putExtra("jid", a.optString("jid"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent alTocar = PendingIntent.getActivity(ctx, id.hashCode(), abrir,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        boolean deJarvis = "jarvis".equals(a.optString("canal"));
        return new NotificationCompat.Builder(ctx, deJarvis ? CANAL_JARVIS : CANAL_AVISOS)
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
                .setOnlyAlertOnce(true)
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
