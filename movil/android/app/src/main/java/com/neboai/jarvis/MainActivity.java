package com.neboai.jarvis;

import android.graphics.Color;
import android.os.Bundle;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebView;

import androidx.activity.OnBackPressedCallback;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    /** El fondo de Jarvis (--fondo en web/estructura.css): las franjas de las barras del sistema. */
    private static final int FONDO = Color.parseColor("#0a0a0b");

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(GrabadoraPlugin.class);   // grabar reuniones presenciales con la pantalla apagada
        registerPlugin(NotaVozPlugin.class);     // notas de voz por el auricular al acercar el teléfono a la oreja
        registerPlugin(AgendaPlugin.class);      // los nombres de la agenda del teléfono para los chats de WhatsApp
        registerPlugin(AvisosPlugin.class);      // notificaciones de los mensajes importantes de WhatsApp
        registerPlugin(UbicacionPlugin.class);   // ubicación aproximada para los recordatorios con lugar
        registerPlugin(com.neboai.jarvis.lentes.LentesPlugin.class);   // conectar los lentes y hablar por ellos
        registerPlugin(com.neboai.jarvis.reloj.RelojPlugin.class);     // instalar y vincular la app del reloj por Wi-Fi
        super.onCreate(savedInstanceState);
        WebView web = getBridge().getWebView();
        // Que una nota pueda sonar aunque el play no venga pegado a un toque (el respaldo de
        // NotaVoz arranca después de esperar al reproductor nativo).
        web.getSettings().setMediaPlaybackRequiresUserGesture(false);
        ajustarABarrasDelSistema(web);
        atrasPasaPorLaPagina(web);
    }

    /**
     * El boton (o gesto) atras primero le pregunta a la pagina si tiene algo que cerrar: el
     * menu «Más» de cuadritos, su pagina de Ajustes, el modo de editar la barra, el menu de
     * avisos (window.jarvisAtras en web/estructura.js). Si no habia nada abierto, o la pagina
     * es vieja y no lo sabe, hace lo de siempre (Jarvis pasa a segundo plano).
     */
    private void atrasPasaPorLaPagina(WebView web) {
        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                web.evaluateJavascript(
                        "(function(){try{return !!(window.jarvisAtras&&window.jarvisAtras());}catch(e){return false;}})()",
                        valor -> {
                            if ("true".equals(valor)) return;
                            setEnabled(false);
                            getOnBackPressedDispatcher().onBackPressed();
                            setEnabled(true);
                        });
            }
        });
    }

    /**
     * Desde Android 15 la app se dibuja debajo de la barra de notificaciones y de la de
     * navegación, y tapaban la parte de arriba y de abajo de Jarvis. Aquí la página se corre
     * lo que miden esas barras (y el recorte de la cámara), y abajo también lo que mide el
     * teclado cuando está abierto, en cualquier teléfono y orientación. Las franjas quedan
     * del color de Jarvis, con los íconos del sistema en claro.
     */
    private void ajustarABarrasDelSistema(WebView web) {
        // En todas las versiones igual (antes de Android 15 no era así por defecto): la app
        // ocupa toda la pantalla y la página se corre sola, también por el teclado.
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(Color.TRANSPARENT);
        getWindow().getDecorView().setBackgroundColor(FONDO);
        View contenedor = (View) web.getParent();
        contenedor.setBackgroundColor(FONDO);
        WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView())
                .setAppearanceLightStatusBars(false);
        WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView())
                .setAppearanceLightNavigationBars(false);
        ViewCompat.setOnApplyWindowInsetsListener(web, (v, insets) -> {
            Insets barras = insets.getInsets(WindowInsetsCompat.Type.systemBars()
                    | WindowInsetsCompat.Type.displayCutout());
            Insets teclado = insets.getInsets(WindowInsetsCompat.Type.ime());
            ViewGroup.MarginLayoutParams m = (ViewGroup.MarginLayoutParams) v.getLayoutParams();
            m.leftMargin = barras.left;
            m.topMargin = barras.top;
            m.rightMargin = barras.right;
            m.bottomMargin = Math.max(barras.bottom, teclado.bottom);
            v.setLayoutParams(m);
            return WindowInsetsCompat.CONSUMED;   // la página ya no está debajo de nada
        });
        ViewCompat.requestApplyInsets(web);
    }
}
