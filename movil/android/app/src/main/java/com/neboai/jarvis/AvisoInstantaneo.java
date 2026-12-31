package com.neboai.jarvis;

import android.content.Context;
import android.content.SharedPreferences;

import androidx.annotation.NonNull;

import com.google.android.gms.tasks.Tasks;
import com.google.firebase.FirebaseApp;
import com.google.firebase.FirebaseOptions;
import com.google.firebase.messaging.FirebaseMessaging;
import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;

import org.json.JSONObject;

import java.util.concurrent.TimeUnit;

/**
 * Los avisos al momento con la app cerrada (v16): Firebase trae una señal SIN contenido («hay
 * algo nuevo») y la app pide su lista a Jarvis con su sesión, como en la revisión de cada 15
 * min (AvisosTrabajo), que queda de respaldo. Nada fijo en la barra.
 *
 * Los datos de Firebase no van en el APK (ni en el repositorio): los da el servidor de cada
 * asistente junto con los avisos, y se guardan aquí para cuando Android despierta la app. Sin
 * ellos, o en un teléfono sin los servicios de Google, todo sigue con la revisión de siempre.
 */
public class AvisoInstantaneo extends FirebaseMessagingService {
    private static final String DATOS = "firebase";
    private static final String TOKEN = "token_push";

    /** Al arrancar el proceso (JarvisApp), también cuando lo despierta una señal. */
    static void preparar(Context c) {
        try {
            String guardado = Avisos.prefs(c).getString(DATOS, "");
            if (guardado.isEmpty() || !FirebaseApp.getApps(c).isEmpty()) return;
            JSONObject o = new JSONObject(guardado);
            FirebaseApp.initializeApp(c, new FirebaseOptions.Builder()
                    .setProjectId(o.getString("proyecto")).setGcmSenderId(o.getString("remitente"))
                    .setApplicationId(o.getString("app")).setApiKey(o.getString("clave")).build());
        } catch (Throwable t) {
            // sin Firebase: queda la revisión de cada 15 min
        }
    }

    /** Con lo que dijo el servidor (AvisosTrabajo). Si cambió, vale desde el próximo arranque. */
    static void configurar(Context c, JSONObject datos) {
        if (datos == null) return;   // un servidor sin Firebase
        SharedPreferences p = Avisos.prefs(c);
        if (!datos.toString().equals(p.getString(DATOS, ""))) {
            p.edit().putString(DATOS, datos.toString()).remove(TOKEN).apply();   // otro proyecto: otro token
        }
        preparar(c);
        if (!token(c).isEmpty()) return;
        try {
            // Este proceso arrancó con otro proyecto: el token bueno se pide en el próximo arranque.
            if (!datos.optString("app").equals(FirebaseApp.getInstance().getOptions().getApplicationId())) return;
            // Se espera aquí (esto corre en un hilo de fondo): en una revisión con la app cerrada, Android
            // cierra el proceso al terminar y el token se perdía hasta que alguien abriera la app.
            guardarToken(c, Tasks.await(FirebaseMessaging.getInstance().getToken(), 10, TimeUnit.SECONDS));
        } catch (Throwable t) {
            // sin servicios de Google: la revisión de siempre
        }
    }

    /** El de este teléfono, para que Jarvis sepa a dónde mandar la señal (EstadoTelefono). */
    static String token(Context c) {
        return Avisos.prefs(c).getString(TOKEN, "");
    }

    private static void guardarToken(Context c, String token) {
        if (token == null || token.equals(token(c))) return;
        Avisos.prefs(c).edit().putString(TOKEN, token).apply();
        EstadoTelefono.reportarEnOtroHilo(c);
    }

    @Override
    public void onNewToken(@NonNull String token) {
        guardarToken(getApplicationContext(), token);
    }

    /** La señal. Corre en un hilo de fondo y Android da unos segundos: se revisa aquí mismo. */
    @Override
    public void onMessageReceived(@NonNull RemoteMessage mensaje) {
        Context c = getApplicationContext();
        if (Avisos.activado(c)) AvisosTrabajo.revisar(c, 0);
    }
}
