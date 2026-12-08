package com.neboai.jarvis;

import android.Manifest;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;

import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

/**
 * Puente de web/notificaciones.js al servicio de avisos (AvisosServicio): encenderlo,
 * apagarlo, ver cómo está y pedir que la batería no lo mate. Al tocar una notificación
 * avisa a la página con el evento «abrir» ({aviso, jid}), también si la app estaba cerrada.
 */
@CapacitorPlugin(name = "Avisos", permissions = {
        @Permission(alias = "notificaciones", strings = { Manifest.permission.POST_NOTIFICATIONS }) })
public class AvisosPlugin extends Plugin {

    @Override
    public void load() {
        if (AvisosServicio.activado(getContext())) AvisosServicio.arrancar(getContext());
        if (getActivity() != null) revisar(getActivity().getIntent());
    }

    @Override
    protected void handleOnNewIntent(Intent intent) {
        super.handleOnNewIntent(intent);
        revisar(intent);
    }

    private void revisar(Intent intent) {
        if (intent == null || !AvisosServicio.ABRIR.equals(intent.getAction())) return;
        JSObject o = new JSObject();
        o.put("aviso", intent.getStringExtra("aviso"));
        o.put("jid", intent.getStringExtra("jid"));
        notifyListeners("abrir", o, true);   // se guarda hasta que la página escuche
        intent.setAction(Intent.ACTION_MAIN);   // que girar la pantalla no lo repita
    }

    @PluginMethod
    public void activar(PluginCall call) {
        if (Build.VERSION.SDK_INT >= 33 && getPermissionState("notificaciones") != PermissionState.GRANTED) {
            requestPermissionForAlias("notificaciones", call, "trasPermiso");
            return;
        }
        encender(call);
    }

    @PermissionCallback
    private void trasPermiso(PluginCall call) {
        if (getPermissionState("notificaciones") == PermissionState.GRANTED) encender(call);
        else call.reject("Sin permiso de notificaciones", "SIN_PERMISO");
    }

    private void encender(PluginCall call) {
        String base = call.getString("base", AvisosServicio.BASE);
        AvisosServicio.prefs(getContext()).edit().putBoolean("activo", true).putString("base", base).apply();
        AvisosServicio.arrancar(getContext());
        call.resolve(estadoActual());
    }

    @PluginMethod
    public void desactivar(PluginCall call) {
        AvisosServicio.prefs(getContext()).edit().putBoolean("activo", false).apply();
        AvisosServicio.detener(getContext());
        call.resolve(estadoActual());
    }

    @PluginMethod
    public void estado(PluginCall call) {
        call.resolve(estadoActual());
    }

    /** El diálogo de Android para que la batería no lo duerma (en Xiaomi además: Autoinicio). */
    @PluginMethod
    public void bateria(PluginCall call) {
        try {
            getActivity().startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getContext().getPackageName())));
        } catch (Exception e) {
            ajustesDeLaApp();
        }
        call.resolve();
    }

    /** Los ajustes de Jarvis (en Xiaomi ahí están «Autoinicio» y «Ahorro de batería»). */
    @PluginMethod
    public void ajustes(PluginCall call) {
        ajustesDeLaApp();
        call.resolve();
    }

    private void ajustesDeLaApp() {
        try {
            getActivity().startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                    Uri.parse("package:" + getContext().getPackageName())));
        } catch (Exception e) {
            // sin pantalla de ajustes: nada que hacer
        }
    }

    private JSObject estadoActual() {
        JSObject o = new JSObject();
        o.put("activo", AvisosServicio.activado(getContext()));
        o.put("conectado", AvisosServicio.conectado);
        o.put("situacion", AvisosServicio.situacion);
        o.put("permiso", Build.VERSION.SDK_INT < 33 || getPermissionState("notificaciones") == PermissionState.GRANTED);
        PowerManager pm = getContext().getSystemService(PowerManager.class);
        o.put("bateria", pm != null && pm.isIgnoringBatteryOptimizations(getContext().getPackageName()));
        return o;
    }
}
