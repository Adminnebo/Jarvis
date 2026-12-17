package com.neboai.jarvis;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.time.OffsetDateTime;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Set;

/**
 * Las alarmas locales de los avisos (v15, sin notificación fija):
 *
 *  - una por cada cosa con hora que da el servidor (backend/telefono_programados.py:
 *    recordatorios, reuniones, el «Al día»): exacta y también con el teléfono dormido
 *    (setExactAndAllowWhileIdle; USE_EXACT_ALARM en Android 13+, SCHEDULE_EXACT_ALARM en
 *    12). Si Android no deja exactas, se pone inexacta (puede salir unos minutos tarde);
 *  - la «revisión»: cada 15 min (setAndAllowWhileIdle, también dormido; Android la deja
 *    como mucho cada ~9 min en reposo) trae los avisos nuevos (AvisosTrabajo.revisar).
 *
 * Las de cosas con hora se guardan (prefs «programados») para volver a ponerlas al prender
 * el teléfono o al actualizar la app (Android las borra). Al sincronizar se quitan las que
 * el servidor ya no manda (recordatorio cancelado o hecho, reunión movida).
 */
final class Alarmas {
    static final String MOSTRAR = "com.neboai.jarvis.ALARMA_AVISO";
    static final String REVISAR = "com.neboai.jarvis.ALARMA_REVISAR";
    static final long REVISAR_CADA_MS = 15 * 60 * 1000;
    private static final Object CANDADO = new Object();

    private Alarmas() {
    }

    static boolean exactasPermitidas(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        return am != null && (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms());
    }

    // ------------------------------------------------------------------ la revisión periódica

    static void programarRevision(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        if (am == null) return;
        PendingIntent pi = PendingIntent.getBroadcast(c, 1, new Intent(c, AvisosAlarma.class).setAction(REVISAR),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        try {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, System.currentTimeMillis() + REVISAR_CADA_MS, pi);
        } catch (Exception e) {
            // sin alarma: queda WorkManager
        }
    }

    private static void cancelarRevision(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        PendingIntent pi = PendingIntent.getBroadcast(c, 1, new Intent(c, AvisosAlarma.class).setAction(REVISAR),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_NO_CREATE);
        if (am != null && pi != null) {
            am.cancel(pi);
            pi.cancel();
        }
    }

    // ------------------------------------------------------------------ las de cosas con hora

    private static Intent intento(Context c, String clave) {
        // La clave va en la dirección: así cada alarma es distinta para Android.
        return new Intent(c, AvisosAlarma.class).setAction(MOSTRAR)
                .setData(Uri.parse("jarvis-alarma://aviso/" + Uri.encode(clave)));
    }

    private static JSONObject guardados(SharedPreferences p) {
        try {
            return new JSONObject(p.getString("programados", "{}"));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    /** La lista que mandó el servidor (programados): pone las nuevas, mueve las cambiadas y quita las que ya no están. */
    static void sincronizar(Context c, JSONArray lista) {
        if (lista == null) return;
        // Fuera del candado: Avisos toma el suyo y luego llama a cancelar (mismo orden siempre).
        Set<String> yaSalieron = new HashSet<>();
        for (int i = 0; i < lista.length(); i++) {
            JSONObject item = lista.optJSONObject(i);
            if (item != null && Avisos.yaMostrada(c, item.optString("clave"))) yaSalieron.add(item.optString("clave"));
        }
        synchronized (CANDADO) {
            SharedPreferences p = Avisos.prefs(c);
            JSONObject antes = guardados(p);
            JSONObject ahora = new JSONObject();
            for (int i = 0; i < lista.length(); i++) {
                JSONObject item = lista.optJSONObject(i);
                if (item == null) continue;
                String clave = item.optString("clave");
                if (clave.isEmpty() || yaSalieron.contains(clave)) continue;
                try {
                    ahora.put(clave, item);
                } catch (Exception e) {
                    // esa no
                }
            }
            for (Iterator<String> it = antes.keys(); it.hasNext(); ) {
                String clave = it.next();
                if (!ahora.has(clave)) quitarAlarma(c, clave);
            }
            for (Iterator<String> it = ahora.keys(); it.hasNext(); ) {
                String clave = it.next();
                poner(c, ahora.optJSONObject(clave), 0);
            }
            p.edit().putString("programados", ahora.toString()).apply();
        }
    }

    /** Al prender el teléfono o actualizar la app: Android borró las alarmas, se vuelven a poner. */
    static void rearmar(Context c) {
        synchronized (CANDADO) {
            JSONObject guardados = guardados(Avisos.prefs(c));
            for (Iterator<String> it = guardados.keys(); it.hasNext(); ) {
                poner(c, guardados.optJSONObject(it.next()), 0);
            }
        }
    }

    /** Ya salió (por el servidor o por la alarma): fuera de la lista y sin alarma. */
    static void cancelar(Context c, String clave) {
        synchronized (CANDADO) {
            SharedPreferences p = Avisos.prefs(c);
            JSONObject guardados = guardados(p);
            if (!guardados.has(clave)) return;
            guardados.remove(clave);
            quitarAlarma(c, clave);
            p.edit().putString("programados", guardados.toString()).apply();
        }
    }

    static void cancelarTodo(Context c) {
        synchronized (CANDADO) {
            SharedPreferences p = Avisos.prefs(c);
            JSONObject guardados = guardados(p);
            Set<String> claves = new HashSet<>();
            for (Iterator<String> it = guardados.keys(); it.hasNext(); ) claves.add(it.next());
            for (String clave : claves) quitarAlarma(c, clave);
            p.edit().remove("programados").apply();
        }
        cancelarRevision(c);
    }

    /** intento > 0: reintento del «Al día» (aún no estaba listo) unos minutos después. */
    static void poner(Context c, JSONObject item, int intento) {
        if (item == null) return;
        long cuando;
        try {
            cuando = OffsetDateTime.parse(item.optString("cuando")).toInstant().toEpochMilli();
        } catch (Exception e) {
            return;
        }
        if (intento > 0) cuando = System.currentTimeMillis() + 4 * 60 * 1000L;
        if (cuando <= System.currentTimeMillis() - 60 * 1000L) return;   // ya pasó: lo trae la revisión
        String clave = item.optString("clave");
        Intent i = intento(c, clave)
                .putExtra("clave", clave)
                .putExtra("titulo", item.optString("titulo"))
                .putExtra("texto", item.optString("texto"))
                .putExtra("tipo", item.optString("tipo"))
                .putExtra("buscar", item.optBoolean("buscar"))
                .putExtra("intento", intento);
        PendingIntent pi = PendingIntent.getBroadcast(c, 0, i,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        AlarmManager am = c.getSystemService(AlarmManager.class);
        if (am == null) return;
        try {
            if (exactasPermitidas(c)) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, cuando, pi);
            } else {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, cuando, pi);
            }
        } catch (SecurityException e) {
            try {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, cuando, pi);
            } catch (Exception otra) {
                // sin alarma: lo trae la revisión
            }
        }
    }

    private static void quitarAlarma(Context c, String clave) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        PendingIntent pi = PendingIntent.getBroadcast(c, 0, intento(c, clave),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_NO_CREATE);
        if (am != null && pi != null) {
            am.cancel(pi);
            pi.cancel();
        }
    }
}
