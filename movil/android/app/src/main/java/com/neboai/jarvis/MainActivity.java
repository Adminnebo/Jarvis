package com.neboai.jarvis;

import android.os.Bundle;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(GrabadoraPlugin.class);   // grabar reuniones presenciales con la pantalla apagada
        registerPlugin(NotaVozPlugin.class);     // notas de voz por el auricular al acercar el teléfono a la oreja
        super.onCreate(savedInstanceState);
        // Que una nota pueda sonar aunque el play no venga pegado a un toque (el respaldo de
        // NotaVoz arranca después de esperar al reproductor nativo).
        getBridge().getWebView().getSettings().setMediaPlaybackRequiresUserGesture(false);
    }
}
