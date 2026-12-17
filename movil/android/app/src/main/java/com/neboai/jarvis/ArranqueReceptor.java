package com.neboai.jarvis;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Al prender el teléfono (o al instalar una versión nueva) Android borró las alarmas: se
 * vuelven a poner las de los avisos (recordatorios, reuniones, «Al día», la revisión de cada
 * 15 min) y se programa WorkManager. Al actualizar desde una versión con notificación fija
 * (v6–v14), además se borra su canal. QUICKBOOT_POWERON: algunos Xiaomi y otros mandan este
 * en vez de BOOT_COMPLETED al reiniciar rápido.
 */
public class ArranqueReceptor extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String accion = intent.getAction();
        boolean arranque = Intent.ACTION_BOOT_COMPLETED.equals(accion)
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(accion)
                || "android.intent.action.QUICKBOOT_POWERON".equals(accion);
        if (!arranque) return;
        Avisos.crearCanales(context);
        if (Avisos.activado(context)) {
            Avisos.arrancar(context);
            AvisosTrabajo.revisarEnOtroHilo(context, 0);
        }
    }
}
