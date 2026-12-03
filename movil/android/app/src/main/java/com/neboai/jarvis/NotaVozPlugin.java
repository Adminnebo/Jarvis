package com.neboai.jarvis;

import android.content.Context;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Base64;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.File;
import java.io.FileOutputStream;

/**
 * Notas de voz como en WhatsApp: suenan por el altavoz; al acercar el teléfono a la oreja
 * (sensor de cercanía) la pantalla se pone negra y pasan al auricular de llamadas (un poco
 * más atrás, para no perder lo que se dijo mientras se acercaba); al quitarlo de la oreja,
 * la pantalla se prende y la nota se pausa.
 *
 * Una página web no puede elegir el auricular, por eso lo hace la app: web/apps/whatsapp.js
 * usa este plugin cuando corre dentro del APK y el <audio> de siempre en el navegador.
 * Se reproduce siempre como voz de llamada (USAGE_VOICE_COMMUNICATION) y solo se cambia la
 * salida, así el audio no se corta al acercarlo. Cambiar la salida pide MODIFY_AUDIO_SETTINGS.
 *
 * La página baja la nota con su sesión y la pasa en base64 ("datos"); aquí se guarda en la
 * caché y se reproduce desde el archivo (bajarla desde aquí con la cookie se quedaba colgado
 * sin llegar nunca al servidor).
 *
 * Eventos: "progreso" {id, segundos, duracion} cada 250 ms, "fin" {id, motivo} (terminó,
 * pausa, error), "salida" {id, auricular} y "paso" {id, paso} para el diagnóstico.
 */
@CapacitorPlugin(name = "NotaVoz")
public class NotaVozPlugin extends Plugin implements SensorEventListener {

    private final Handler hilo = new Handler(Looper.getMainLooper());
    private MediaPlayer reproductor;
    private String actual;            // id de la nota que suena (o está en pausa)
    private boolean listo;
    private boolean auricular;
    private double duracionDada;      // la que conoce la página, por si el archivo no la dice
    private int modoAntes = AudioManager.MODE_NORMAL;
    private PowerManager.WakeLock pantallaApagada;

    private final Runnable avance = new Runnable() {
        @Override
        public void run() {
            if (reproductor != null && listo) {
                JSObject o = base();
                int total = reproductor.getDuration();
                o.put("segundos", reproductor.getCurrentPosition() / 1000.0);
                o.put("duracion", total > 0 ? total / 1000.0 : duracionDada);
                notifyListeners("progreso", o);
                if (reproductor.isPlaying()) hilo.postDelayed(this, 250);
            }
        }
    };

    private AudioManager audio() {
        return (AudioManager) getContext().getSystemService(Context.AUDIO_SERVICE);
    }

    private JSObject base() {
        JSObject o = new JSObject();
        o.put("id", actual);
        return o;
    }

    private void paso(String id, String que) {
        JSObject o = new JSObject();
        o.put("id", id);
        o.put("paso", que);
        notifyListeners("paso", o);
    }

    /** {id, datos (base64), desde y duracion (segundos)}: si es la misma nota en pausa, sigue. */
    @PluginMethod
    public void reproducir(PluginCall call) {
        String id = call.getString("id");
        String datos = call.getString("datos");
        if (id == null || datos == null) {
            call.reject("falta id o datos");
            return;
        }
        paso(id, "recibida " + datos.length());
        Double desde = call.getDouble("desde");
        Double duracion = call.getDouble("duracion");
        if (duracion != null && duracion > 0) duracionDada = duracion;
        if (id.equals(actual) && reproductor != null && listo) {
            if (desde != null) reproductor.seekTo((int) (desde * 1000));
            empezar();
            call.resolve();
            return;
        }
        soltar("cambio");
        if (duracion == null || duracion <= 0) duracionDada = 0;
        actual = id;
        listo = false;
        try {
            reproductor = new MediaPlayer();
            reproductor.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
            File archivo = new File(getContext().getCacheDir(), "nota-voz.ogg");
            try (FileOutputStream salida = new FileOutputStream(archivo)) {
                salida.write(Base64.decode(datos, Base64.DEFAULT));
            }
            paso(id, "guardada " + archivo.length());
            reproductor.setDataSource(archivo.getAbsolutePath());
            reproductor.setOnPreparedListener(mp -> {
                paso(id, "preparada " + mp.getDuration());
                listo = true;
                if (desde != null && desde > 0) mp.seekTo((int) (desde * 1000));
                empezar();
                call.resolve();
            });
            reproductor.setOnCompletionListener(mp -> soltar("termino"));
            reproductor.setOnErrorListener((mp, que, extra) -> {
                paso(id, "error " + que + "/" + extra);
                if (!listo) call.reject("no se pudo reproducir (" + que + "/" + extra + ")");
                soltar("error");
                return true;
            });
            reproductor.prepareAsync();
        } catch (Exception e) {
            paso(id, "excepcion " + e);
            soltar("error");
            call.reject("no se pudo reproducir: " + e.getMessage());
        }
    }

    @PluginMethod
    public void pausar(PluginCall call) {
        if (reproductor != null && listo && reproductor.isPlaying()) {
            reproductor.pause();
            quieto();
            JSObject o = base();
            o.put("motivo", "pausa");
            notifyListeners("fin", o);
        }
        call.resolve();
    }

    /** {segundos}: mueve la nota que está sonando o en pausa. */
    @PluginMethod
    public void ir(PluginCall call) {
        Double s = call.getDouble("segundos");
        if (reproductor != null && listo && s != null) reproductor.seekTo((int) (s * 1000));
        call.resolve();
    }

    @PluginMethod
    public void detener(PluginCall call) {
        soltar("pausa");
        call.resolve();
    }

    private void empezar() {
        AudioManager am = audio();
        if (am.getMode() != AudioManager.MODE_IN_COMMUNICATION) {
            modoAntes = am.getMode();
            am.setMode(AudioManager.MODE_IN_COMMUNICATION);
        }
        auricular = false;
        salida(false);
        SensorManager sm = (SensorManager) getContext().getSystemService(Context.SENSOR_SERVICE);
        Sensor cerca = sm.getDefaultSensor(Sensor.TYPE_PROXIMITY);
        if (cerca != null) sm.registerListener(this, cerca, SensorManager.SENSOR_DELAY_NORMAL);
        reproductor.start();
        hilo.removeCallbacks(avance);
        hilo.post(avance);
    }

    /** Pausa: suelta el sensor, la pantalla y el modo llamada, pero guarda la nota. */
    private void quieto() {
        hilo.removeCallbacks(avance);
        ((SensorManager) getContext().getSystemService(Context.SENSOR_SERVICE)).unregisterListener(this);
        pantalla(false);
        AudioManager am = audio();
        if (Build.VERSION.SDK_INT >= 31) am.clearCommunicationDevice();
        else am.setSpeakerphoneOn(false);
        am.setMode(modoAntes);
    }

    private void soltar(String motivo) {
        boolean habia = reproductor != null;
        if (habia) {
            quieto();
            try {
                reproductor.release();
            } catch (Exception ignorado) { /* ya estaba suelto */ }
            reproductor = null;
        }
        listo = false;
        if (habia && actual != null) {
            JSObject o = base();
            o.put("motivo", motivo);
            notifyListeners("fin", o);
        }
        actual = null;
    }

    /** true = auricular de llamadas (teléfono en la oreja), false = altavoz. */
    private void salida(boolean alOido) {
        AudioManager am = audio();
        if (Build.VERSION.SDK_INT >= 31) {
            int buscado = alOido ? AudioDeviceInfo.TYPE_BUILTIN_EARPIECE : AudioDeviceInfo.TYPE_BUILTIN_SPEAKER;
            for (AudioDeviceInfo d : am.getAvailableCommunicationDevices()) {
                if (d.getType() == buscado) {
                    am.setCommunicationDevice(d);
                    break;
                }
            }
        } else {
            am.setSpeakerphoneOn(!alOido);
        }
        pantalla(alOido);
        JSObject o = base();
        o.put("auricular", alOido);
        notifyListeners("salida", o);
    }

    private void pantalla(boolean apagar) {
        if (apagar) {
            if (pantallaApagada == null) {
                PowerManager pm = (PowerManager) getContext().getSystemService(Context.POWER_SERVICE);
                if (!pm.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)) return;
                pantallaApagada = pm.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "jarvis:notavoz");
            }
            if (!pantallaApagada.isHeld()) pantallaApagada.acquire(10 * 60 * 1000L);
        } else if (pantallaApagada != null && pantallaApagada.isHeld()) {
            pantallaApagada.release();
        }
    }

    @Override
    public void onSensorChanged(SensorEvent e) {
        if (reproductor == null || !listo) return;
        boolean cerca = e.values[0] < Math.min(5f, e.sensor.getMaximumRange());
        if (cerca == auricular) return;
        auricular = cerca;
        if (cerca) {
            // En la oreja: pantalla negra, auricular y un segundo atrás (como WhatsApp).
            reproductor.seekTo(Math.max(0, reproductor.getCurrentPosition() - 1000));
            salida(true);
        } else if (reproductor.isPlaying()) {
            // Se quitó de la oreja: se prende la pantalla y la nota se pausa.
            reproductor.pause();
            quieto();
            JSObject o = base();
            o.put("motivo", "pausa");
            notifyListeners("fin", o);
        }
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int precision) { }

    @Override
    protected void handleOnPause() {
        // Con la pantalla apagada por cercanía la app no pasa a segundo plano; si el usuario
        // cambia de app, la nota se pausa como en WhatsApp.
        if (!auricular && reproductor != null && listo && reproductor.isPlaying()) {
            reproductor.pause();
            quieto();
            JSObject o = base();
            o.put("motivo", "pausa");
            notifyListeners("fin", o);
        }
    }

    @Override
    protected void handleOnDestroy() {
        soltar("pausa");
    }
}
