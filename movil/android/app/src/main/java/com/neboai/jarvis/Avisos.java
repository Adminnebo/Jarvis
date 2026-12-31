package com.neboai.jarvis;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import androidx.core.app.NotificationCompat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Las notificaciones de Jarvis en el teléfono (avisos importantes de WhatsApp, «Al día»,
 * recordatorios, reuniones), SIN notificación fija (decisión de Ed, 2026-12-17: nada
 * permanente). Desde la v15 no hay servicio en primer plano; llegan por estos caminos:
 *
 *  - la revisión de fondo (Revision: WorkManager cada 15 min y una alarma cada 15 min que
 *    sí corre con el teléfono dormido): trae la lista de avisos sin ver y lo que tiene hora;
 *  - alarmas locales exactas (Alarmas) para lo que tiene hora: recordatorios, reuniones y el
 *    «Al día» salen a su hora aunque el teléfono duerma;
 *  - con la app abierta, la conexión en vivo (ConexionEnVivo): al instante;
 *  - con la app cerrada, la señal de Firebase (AvisoInstantaneo, v16): en segundos.
 *
 * Todo pasa por aquí: «mostrados» (ids) y «claves» (tipo:ref, la misma en la alarma y en lo
 * que entrega el servidor) hacen que nada salga dos veces, venga por donde venga.
 */
final class Avisos {
    static final String PREFS = "avisos";
    static final String ABRIR = "com.neboai.jarvis.ABRIR_AVISO";
    /** La direccion de este asistente (movil/asistentes.json). */
    static final String BASE = BuildConfig.BASE;
    /** El canal de la notificación fija de la v6–v14: se borra para que desaparezca de Ajustes. */
    private static final String CANAL_FIJO_VIEJO = "avisos-conexion";
    private static final int FIJA_VIEJA = 7001;
    static final String CANAL_AVISOS = "avisos-whatsapp";
    // Lo que Jarvis entrega por su cuenta (backend/entrega.py: el «Al día», recordatorios) y las
    // reuniones: "canal": "jarvis".
    static final String CANAL_JARVIS = "avisos-jarvis";
    static final int AVISO = 7002;   // cada aviso va con su id (o «p:» + clave) como etiqueta
    /** El botón tocado en un aviso que cuenta Jarvis: la clave de una acción, o RESPONDER. */
    static final String ACCION = "accion";
    static final String RESPONDER = "responder";
    private static final int MAX_ACCIONES = 2;   // Android enseña 3 botones: dos acciones y «Responder»
    private static final int MAX_CLAVES = 300;
    private static final Object CANDADO = new Object();

    private Avisos() {
    }

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean activado(Context c) {
        return prefs(c).getBoolean("activo", false);
    }

    /** Pone en marcha lo de fondo: la revisión periódica, su alarma y las alarmas guardadas. */
    static void arrancar(Context c) {
        crearCanales(c);
        AvisosTrabajo.programar(c);
        Alarmas.programarRevision(c);
        Alarmas.rearmar(c);
    }

    /** Lo apaga todo y quita de la barra lo que había puesto. */
    static void detener(Context c) {
        AvisosTrabajo.cancelar(c);
        Alarmas.cancelarTodo(c);
        ConexionEnVivo.detener();
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        SharedPreferences p = prefs(c);
        for (String id : p.getStringSet("mostrados", new HashSet<>())) nm.cancel(id, AVISO);
        for (String par : p.getStringSet("pares", new HashSet<>())) {
            String[] partes = par.split("\n", 2);
            if (partes.length == 2) nm.cancel("p:" + partes[1], AVISO);
        }
        p.edit().remove("mostrados").remove("pares").apply();
    }

    /** Los canales. También borra el de la notificación fija de antes (v6–v14). */
    static void crearCanales(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        try {
            nm.cancel(FIJA_VIEJA);
            nm.deleteNotificationChannel(CANAL_FIJO_VIEJO);
        } catch (Exception e) {
            // nada que borrar
        }
        NotificationChannel avisos = new NotificationChannel(CANAL_AVISOS, "Mensajes importantes de WhatsApp",
                NotificationManager.IMPORTANCE_HIGH);
        avisos.setDescription("Los chats que " + BuildConfig.NOMBRE + " marca como importantes según tus reglas de Avisos.");
        nm.createNotificationChannel(avisos);
        NotificationChannel jarvis = new NotificationChannel(CANAL_JARVIS, "Resúmenes y recordatorios de " + BuildConfig.NOMBRE,
                NotificationManager.IMPORTANCE_HIGH);
        jarvis.setDescription("El resumen «Al día», tus recordatorios y las reuniones que empiezan.");
        nm.createNotificationChannel(jarvis);
    }

    /** Un canal que todavía no existe cuenta como encendido (se crea encendido). */
    static boolean canalEncendido(NotificationManager nm, String id) {
        if (nm == null) return true;
        NotificationChannel canal = nm.getNotificationChannel(id);
        return canal == null || canal.getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    // ------------------------------------------------------------------ claves ya mostradas

    private static List<String> claves(SharedPreferences p) {
        List<String> lista = new ArrayList<>();
        try {
            JSONArray a = new JSONArray(p.getString("claves", "[]"));
            for (int i = 0; i < a.length(); i++) lista.add(a.optString(i));
        } catch (Exception e) {
            // vacía
        }
        return lista;
    }

    private static void guardarClaves(SharedPreferences.Editor e, List<String> lista) {
        while (lista.size() > MAX_CLAVES) lista.remove(0);
        e.putString("claves", new JSONArray(lista).toString());
    }

    static boolean yaMostrada(Context c, String clave) {
        synchronized (CANDADO) {
            return !clave.isEmpty() && claves(prefs(c)).contains(clave);
        }
    }

    // ------------------------------------------------------------------ lo que trae el servidor

    /**
     * La lista entera de avisos sin ver: muestra los nuevos y quita los que ya no están (se
     * leyeron en el teléfono o en Jarvis). Si uno ya salió por una alarma (misma clave), no
     * se repite: solo se recuerda para quitarlo de la barra cuando se lea.
     */
    static void aplicar(Context ctx, JSONArray lista) {
        if (lista == null) return;
        List<String> sinAlarma = new ArrayList<>();
        synchronized (CANDADO) {
            NotificationManager nm = ctx.getSystemService(NotificationManager.class);
            SharedPreferences p = prefs(ctx);
            Set<String> mostrados = new HashSet<>(p.getStringSet("mostrados", new HashSet<>()));
            Set<String> pares = new HashSet<>(p.getStringSet("pares", new HashSet<>()));
            List<String> claves = claves(p);
            Set<String> vigentes = new HashSet<>();
            for (int i = 0; i < lista.length(); i++) {
                JSONObject a = lista.optJSONObject(i);
                if (a == null) continue;
                String id = a.optString("id");
                if (id.isEmpty()) continue;
                vigentes.add(id);
                String clave = a.optString("clave");
                // Una vez mostrado no se vuelve a mostrar (aunque la persona lo haya quitado con el dedo).
                if (!mostrados.add(id)) continue;
                if (!clave.isEmpty() && claves.contains(clave)) {
                    pares.add(id + "\n" + clave);   // salió por la alarma: sin repetir
                    continue;
                }
                nm.notify(id, AVISO, aviso(ctx, a));
                if (!clave.isEmpty()) {
                    claves.add(clave);
                    sinAlarma.add(clave);   // la alarma de lo mismo ya no hace falta
                }
            }
            for (String id : new HashSet<>(mostrados)) {
                if (!vigentes.contains(id)) {
                    nm.cancel(id, AVISO);
                    mostrados.remove(id);
                }
            }
            for (String par : new HashSet<>(pares)) {
                String[] partes = par.split("\n", 2);
                if (partes.length == 2 && !vigentes.contains(partes[0])) {
                    nm.cancel("p:" + partes[1], AVISO);   // lo que salió por la alarma, ya leído
                    pares.remove(par);
                }
            }
            SharedPreferences.Editor e = p.edit().putStringSet("mostrados", mostrados).putStringSet("pares", pares);
            guardarClaves(e, claves);
            e.apply();
        }
        for (String clave : sinAlarma) Alarmas.cancelar(ctx, clave);   // fuera del candado de aquí
    }

    /** Lo que avisa una alarma local (Alarmas): a su hora, sin red. False si ya había salido. */
    static boolean mostrarProgramado(Context ctx, String clave, String titulo, String texto, String tipo) {
        synchronized (CANDADO) {
            SharedPreferences p = prefs(ctx);
            List<String> claves = claves(p);
            if (clave.isEmpty() || claves.contains(clave)) return false;
            crearCanales(ctx);
            JSONObject a = new JSONObject();
            try {
                a.put("id", "").put("jid", "").put("nombre", titulo).put("texto", texto)
                        .put("canal", "jarvis").put("tipo", tipo);
            } catch (Exception e) {
                return false;
            }
            ctx.getSystemService(NotificationManager.class).notify("p:" + clave, AVISO, aviso(ctx, a));
            claves.add(clave);
            SharedPreferences.Editor e = p.edit();
            guardarClaves(e, claves);
            e.apply();
            return true;
        }
    }

    private static Notification aviso(Context ctx, JSONObject a) {
        String id = a.optString("id");
        String texto = a.optString("texto");
        String tipo = a.optString("tipo");
        Intent abrir = new Intent(ctx, MainActivity.class).setAction(ABRIR)
                .putExtra("aviso", id).putExtra("jid", a.optString("jid")).putExtra("tipo", tipo)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        int codigo = (id.isEmpty() ? a.optString("nombre") + texto : id).hashCode();
        PendingIntent alTocar = PendingIntent.getActivity(ctx, codigo, abrir,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        boolean deJarvis = "jarvis".equals(a.optString("canal"));
        NotificationCompat.Builder b = new NotificationCompat.Builder(ctx, deJarvis ? CANAL_JARVIS : CANAL_AVISOS)
                .setSmallIcon(deJarvis ? android.R.drawable.ic_dialog_info : android.R.drawable.stat_notify_chat)
                .setContentTitle(a.optString("nombre", "WhatsApp"))
                .setCategory(deJarvis ? NotificationCompat.CATEGORY_REMINDER : NotificationCompat.CATEGORY_MESSAGE)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(alTocar)
                .setAutoCancel(true);
        String detalle = a.optString("detalle", texto);   // v17: al desplegarla, entero
        if (!texto.isEmpty() || !detalle.isEmpty()) {
            b.setContentText(texto).setStyle(new NotificationCompat.BigTextStyle().bigText(detalle));
        }
        JSONArray acciones = a.optJSONArray("acciones");
        if (acciones != null && !id.isEmpty()) {
            for (int i = 0; i < Math.min(acciones.length(), MAX_ACCIONES); i++) {
                JSONObject accion = acciones.optJSONObject(i);
                if (accion != null) b.addAction(0, accion.optString("texto"), alPulsar(ctx, a, accion.optString("clave")));
            }
            b.addAction(0, "Responder", alPulsar(ctx, a, RESPONDER));
        }
        return b.build();
    }

    /** Un botón de un aviso. NO manda nada a nadie: abre la app en Jarvis con ese aviso o, para preparar la
        respuesta, en el correo o el chat con el borrador escrito. Va la clave: el texto lo da el servidor. */
    private static PendingIntent alPulsar(Context ctx, JSONObject a, String accion) {
        String id = a.optString("id");
        Intent abrir = new Intent(ctx, MainActivity.class).setAction(ABRIR)
                .putExtra("aviso", id).putExtra("jid", a.optString("jid")).putExtra("tipo", a.optString("tipo"))
                .putExtra(ACCION, accion)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        // El código distinto separa cada botón (y el toque normal): Android no compara los extras.
        return PendingIntent.getActivity(ctx, (id + "#" + accion).hashCode(), abrir,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    /** Tocar un botón no quita la notificación (solo tocarla entera lo hace). */
    static void quitar(Context ctx, String id) {
        ctx.getSystemService(NotificationManager.class).cancel(id, AVISO);
    }
}
