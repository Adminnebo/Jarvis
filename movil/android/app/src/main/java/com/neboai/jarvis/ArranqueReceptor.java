package com.neboai.jarvis;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Al prender el teléfono (o al instalar una versión nueva) vuelve a conectar los avisos. */
public class ArranqueReceptor extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        String accion = intent.getAction();
        if ((Intent.ACTION_BOOT_COMPLETED.equals(accion) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(accion))
                && AvisosServicio.activado(context)) {
            AvisosServicio.arrancar(context);
        }
    }
}
