package com.neboai.jarvis;

import android.Manifest;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Build;
import android.net.Uri;
import android.os.Bundle;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebView;

import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.content.ContextCompat;
import androidx.core.graphics.Insets;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;

import com.getcapacitor.BridgeActivity;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

public class MainActivity extends BridgeActivity {
    /** El fondo de Jarvis (--fondo en web/estructura.css): las franjas de las barras del sistema. */
    private static final int FONDO = Color.parseColor("#0a0a0b");
    /** Se piden una sola vez: la primera vez que se abre esta version (o una mas nueva). */
    private static final String PERMISOS_PEDIDOS = "permisos_iniciales_v10";
    /** «Batería sin restricciones» se pide una sola vez desde la v15 (también a quien venía de la v14). */
    private static final String BATERIA_PEDIDA = "bateria_pedida_v15";

    private ActivityResultLauncher<String[]> pedirPermisos;

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(GrabadoraPlugin.class);   // grabar reuniones presenciales con la pantalla apagada
        registerPlugin(NotaVozPlugin.class);     // notas de voz por el auricular al acercar el teléfono a la oreja
        registerPlugin(AgendaPlugin.class);      // los nombres de la agenda del teléfono para los chats de WhatsApp
        registerPlugin(AvisosPlugin.class);      // notificaciones de los mensajes importantes de WhatsApp
        registerPlugin(UbicacionPlugin.class);   // ubicación aproximada para los recordatorios con lugar
        // Sin registrar, la pagina no ve el puente y no muestra esa parte (web/lentes.js, web/reloj.js).
        if (BuildConfig.LENTES) registerPlugin(com.neboai.jarvis.lentes.LentesPlugin.class);   // conectar los lentes y hablar por ellos
        if (BuildConfig.RELOJ) registerPlugin(com.neboai.jarvis.reloj.RelojPlugin.class);     // instalar y vincular la app del reloj por Wi-Fi
        registerPlugin(com.neboai.jarvis.actualizacion.ActualizacionPlugin.class);   // la app se actualiza sola (v14+)
        super.onCreate(savedInstanceState);
        pedirPermisos = registerForActivityResult(new ActivityResultContracts.RequestMultiplePermissions(),
                this::trasLosPermisosIniciales);
        WebView web = getBridge().getWebView();
        // Que una nota pueda sonar aunque el play no venga pegado a un toque (el respaldo de
        // NotaVoz arranca después de esperar al reproductor nativo).
        web.getSettings().setMediaPlaybackRequiresUserGesture(false);
        ajustarABarrasDelSistema(web);
        atrasPasaPorLaPagina(web);
        pedirPermisosIniciales();
    }

    /**
     * Al abrir la app por primera vez se piden juntos el micrófono (hablar con Jarvis) y las
     * notificaciones (avisos, Al día, recordatorios), y con el permiso de notificaciones se
     * enciende solo el servicio de avisos: antes habia que buscarlo en Integraciones. El resto
     * (ubicacion, contactos, bluetooth y camara del reloj y los lentes) se sigue pidiendo
     * cuando hace falta. Si la persona dice que no, no se le vuelve a preguntar aqui.
     */
    private void pedirPermisosIniciales() {
        SharedPreferences prefs = Avisos.prefs(this);
        if (prefs.getBoolean(PERMISOS_PEDIDOS, false)) {
            pedirBateriaUnaVez();
            return;
        }
        List<String> faltan = new ArrayList<>();
        if (!concedido(Manifest.permission.RECORD_AUDIO)) faltan.add(Manifest.permission.RECORD_AUDIO);
        if (Build.VERSION.SDK_INT >= 33 && !concedido(Manifest.permission.POST_NOTIFICATIONS)) {
            faltan.add(Manifest.permission.POST_NOTIFICATIONS);
        }
        if (faltan.isEmpty()) {
            trasLosPermisosIniciales(java.util.Collections.emptyMap());
            return;
        }
        pedirPermisos.launch(faltan.toArray(new String[0]));
    }

    private void trasLosPermisosIniciales(Map<String, Boolean> resultado) {
        SharedPreferences prefs = Avisos.prefs(this);
        prefs.edit().putBoolean(PERMISOS_PEDIDOS, true).apply();
        boolean notificaciones = Build.VERSION.SDK_INT < 33 || concedido(Manifest.permission.POST_NOTIFICATIONS);
        if (notificaciones && !Avisos.activado(this)) {
            prefs.edit().putBoolean("activo", true).putString("base", Avisos.BASE).apply();
            Avisos.arrancar(this);
        }
        pedirBateriaUnaVez();
    }

    /**
     * v15: el ahorro de batería cortaba los avisos en segundo plano (no llegaba el «Al día»).
     * Con los avisos encendidos, la primera vez que se abre la v15 se pide el diálogo de
     * Android «¿Permitir que Jarvis se ejecute en segundo plano?». Una sola vez: si dice que
     * no, queda el botón «Batería sin restricciones» en Integraciones › Avisos.
     */
    private void pedirBateriaUnaVez() {
        SharedPreferences prefs = Avisos.prefs(this);
        if (prefs.getBoolean(BATERIA_PEDIDA, false) || !Avisos.activado(this)) return;
        PowerManager pm = getSystemService(PowerManager.class);
        if (pm == null || pm.isIgnoringBatteryOptimizations(getPackageName())) {
            prefs.edit().putBoolean(BATERIA_PEDIDA, true).apply();
            return;
        }
        prefs.edit().putBoolean(BATERIA_PEDIDA, true).apply();
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName())));
        } catch (Exception e) {
            // sin ese diálogo en este teléfono: queda el botón de Integraciones
        }
    }

    private boolean concedido(String permiso) {
        return ContextCompat.checkSelfPermission(this, permiso) == PackageManager.PERMISSION_GRANTED;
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
