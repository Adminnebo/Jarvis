package com.neboai.jarvis;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * Al prender el teléfono (o al instalar una versión nueva) vuelve a conectar los avisos y
 * programa el respaldo de cada 15 min (AvisosTrabajo). Android deja arrancar un servicio en
 * primer plano desde aquí (también en 14+; el tipo specialUse no tiene la restricción de
 * Android 15 al prender). QUICKBOOT_POWERON: algunos Xiaomi y otros mandan este en vez de
 * BOOT_COMPLETED al reiniciar rápido.
 */
public class ArranqueReceptor extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String accion = intent.getAction();
        boolean arranque = Intent.ACTION_BOOT_COMPLETED.equals(accion)
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(accion)
                || "android.intent.action.QUICKBOOT_POWERON".equals(accion);
        if (arranque && AvisosServicio.activado(context)) {
            AvisosServicio.arrancar(context);
        }
    }
}
