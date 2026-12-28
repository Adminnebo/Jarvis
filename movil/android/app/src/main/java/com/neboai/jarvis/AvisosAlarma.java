package com.neboai.jarvis;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

import org.json.JSONObject;

/**
 * Lo que hace cada alarma de Alarmas (v15):
 *
 *  - MOSTRAR: un recordatorio o una reunión a su hora. Sale sin red, con lo que mandó el
 *    servidor al programarla; si ya había salido (misma clave), nada. El «Al día» («buscar»)
 *    no trae texto: a su hora se piden los avisos (el servidor lo acaba de escribir) y, si
 *    todavía no está, se vuelve a mirar en 4 min (hasta 3 veces).
 *  - REVISAR: la revisión de cada 15 min, también con el teléfono dormido.
 *
 * Android da ~10 s de red al despertar por una alarma: la consulta va con tiempos cortos.
 */
public class AvisosAlarma extends BroadcastReceiver {
    private static final int MAX_INTENTOS = 3;

    @Override
    public void onReceive(Context context, Intent intent) {
        Context c = context.getApplicationContext();
        if (!Avisos.activado(c)) return;
        String accion = intent.getAction();
        if (Alarmas.REVISAR.equals(accion)) {
            Alarmas.programarRevision(c);   // la próxima, antes que nada
            enOtroHilo(() -> AvisosTrabajo.revisar(c, 10 * 60 * 1000L));
            return;
        }
        if (!Alarmas.MOSTRAR.equals(accion)) return;
        String clave = intent.getStringExtra("clave");
        if (clave == null || clave.isEmpty()) return;
        if (!intent.getBooleanExtra("buscar", false)) {
            Avisos.mostrarProgramado(c, clave, texto(intent, "titulo", BuildConfig.NOMBRE), texto(intent, "texto", ""),
                    texto(intent, "tipo", ""));
            Alarmas.cancelar(c, clave);
            return;
        }
        // «Al día»: el texto lo tiene el servidor.
        int intento = intent.getIntExtra("intento", 0);
        enOtroHilo(() -> {
            AvisosTrabajo.revisar(c, 0);
            if (Avisos.yaMostrada(c, clave)) {
                Alarmas.cancelar(c, clave);
            } else if (intento + 1 < MAX_INTENTOS) {
                try {
                    JSONObject item = new JSONObject().put("clave", clave).put("cuando", "2000-01-01T00:00:00Z")
                            .put("titulo", texto(intent, "titulo", "Al día")).put("texto", "")
                            .put("tipo", texto(intent, "tipo", "")).put("buscar", true);
                    Alarmas.poner(c, item, intento + 1);
                } catch (Exception e) {
                    // sin reintento: lo trae la revisión
                }
            }
        });
    }

    private static String texto(Intent i, String clave, String siNo) {
        String v = i.getStringExtra(clave);
        return v == null ? siNo : v;
    }

    /** La red no se toca en el hilo principal; goAsync deja terminar sin que Android corte. */
    private void enOtroHilo(Runnable trabajo) {
        PendingResult pendiente = goAsync();
        new Thread(() -> {
            try {
                trabajo.run();
            } catch (Exception e) {
                // la próxima vuelta
            } finally {
                pendiente.finish();
            }
        }, "avisos-alarma").start();
    }
}
