package com.neboai.jarvis;

import android.app.Application;

/** El arranque del proceso: Firebase tiene que estar listo antes de que llegue una señal. */
public class JarvisApp extends Application {
    @Override
    public void onCreate() {
        super.onCreate();
        AvisoInstantaneo.preparar(this);
    }
}
