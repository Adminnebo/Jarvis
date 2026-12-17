package com.neboai.jarvis;

import android.content.Context;
import android.webkit.CookieManager;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Con la app abierta (en pantalla), la conexión en vivo a /api/avisos/telefono: lo nuevo sale
 * al instante. Sin notificación fija: la abre y la cierra AvisosPlugin al entrar y salir de la
 * app. Con la app cerrada llegan por la revisión de fondo y las alarmas (Avisos).
 */
final class ConexionEnVivo {
    /** El servidor manda algo cada 40 s: sin nada en este tiempo la conexión no está viva. */
    private static final long VIVA_MS = 2 * 60 * 1000;

    static volatile boolean conectado = false;
    static volatile long ultimoDato = 0;
    private static volatile Thread hilo;
    private static volatile HttpURLConnection conexion;

    private ConexionEnVivo() {
    }

    static boolean viva() {
        return conectado && System.currentTimeMillis() - ultimoDato < VIVA_MS;
    }

    static synchronized void iniciar(Context c) {
        if (hilo != null && hilo.isAlive()) return;
        Context app = c.getApplicationContext();
        hilo = new Thread(() -> bucle(app), "avisos-en-vivo");
        hilo.start();
    }

    static synchronized void detener() {
        Thread h = hilo;
        hilo = null;
        conectado = false;
        HttpURLConnection c = conexion;
        if (c != null) c.disconnect();
        if (h != null) h.interrupt();
    }

    private static boolean sigue() {
        return hilo == Thread.currentThread() && !Thread.currentThread().isInterrupted();
    }

    private static void bucle(Context c) {
        long espera = 3000;
        while (sigue()) {
            int codigo;
            try {
                codigo = escuchar(c);
            } catch (Exception e) {
                codigo = -1;
            }
            conectado = false;
            if (!sigue()) break;
            if (codigo == 0) espera = 3000;   // estuvo conectado: se cortó, se vuelve ya
            if (codigo == 401) break;          // sin sesión: la página lo pide
            try {
                Thread.sleep(espera);
            } catch (InterruptedException e) {
                break;
            }
            espera = Math.min(espera * 2, 60000);
        }
    }

    /** 0 si estuvo conectado y se cortó; 401 sin sesión; otro código si el servidor no quiso. */
    private static int escuchar(Context ctx) throws Exception {
        String base = Avisos.prefs(ctx).getString("base", Avisos.BASE);
        HttpURLConnection c = (HttpURLConnection) new URL(base + "/api/avisos/telefono").openConnection();
        conexion = c;
        try {
            c.setConnectTimeout(15000);
            c.setReadTimeout(100000);   // el servidor manda un latido cada 40 s
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("Accept", "text/event-stream");
            String cookie = CookieManager.getInstance().getCookie(base);
            if (cookie != null) c.setRequestProperty("Cookie", cookie);
            c.setRequestProperty(com.neboai.jarvis.actualizacion.Actualizador.CABECERA,
                    String.valueOf(com.neboai.jarvis.actualizacion.Actualizador.versionInstalada(ctx)));
            int codigo = c.getResponseCode();
            if (codigo == 401 || codigo == 403 || (codigo >= 300 && codigo < 400)) return 401;
            if (codigo != 200) return codigo;
            conectado = true;
            ultimoDato = System.currentTimeMillis();
            BufferedReader lector = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8));
            StringBuilder datos = new StringBuilder();
            String linea;
            while (sigue() && (linea = lector.readLine()) != null) {
                ultimoDato = System.currentTimeMillis();
                if (linea.startsWith("data:")) {
                    datos.append(linea.substring(5).trim());
                } else if (linea.isEmpty() && datos.length() > 0) {
                    try {
                        Avisos.aplicar(ctx, new JSONObject(datos.toString()).optJSONArray("avisos"));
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
}
