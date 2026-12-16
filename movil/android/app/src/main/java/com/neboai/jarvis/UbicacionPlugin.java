package com.neboai.jarvis;

import android.Manifest;
import android.content.Context;
import android.content.SharedPreferences;
import android.location.Location;
import android.os.Build;

import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

/**
 * Puente de web/ubicacion.js para los recordatorios con lugar (backend/recordatorios.py).
 *
 * Solo ubicación APROXIMADA (ACCESS_COARSE_LOCATION, unos cientos de metros): alcanza para
 * calcular cuánto se tarda en llegar. «encender» guarda el interruptor y programa
 * UbicacionTrabajo (WorkManager, cada 15 minutos) que la manda al servidor con la cookie de
 * la app; con «siempre» además pide ACCESS_BACKGROUND_LOCATION («Permitir siempre»), sin el
 * cual Android no la da con la app cerrada. «apagar» lo cancela. «actual» la lee una vez.
 */
@CapacitorPlugin(name = "Ubicacion", permissions = {
        @Permission(alias = "ubicacion", strings = { Manifest.permission.ACCESS_COARSE_LOCATION }),
        @Permission(alias = "siempre", strings = { Manifest.permission.ACCESS_BACKGROUND_LOCATION }) })
public class UbicacionPlugin extends Plugin {
    static final String PREFS = "ubicacion";

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static boolean activa(Context c) {
        return prefs(c).getBoolean("activa", false);
    }

    @Override
    public void load() {
        // Por si la app se actualizó o WorkManager perdió el trabajo: KEEP no duplica.
        if (activa(getContext())) UbicacionTrabajo.programar(getContext());
    }

    @PluginMethod
    public void estado(PluginCall call) {
        call.resolve(estadoActual());
    }

    @PluginMethod
    public void encender(PluginCall call) {
        if (getPermissionState("ubicacion") != PermissionState.GRANTED) {
            requestPermissionForAlias("ubicacion", call, "trasPermiso");
            return;
        }
        seguir(call);
    }

    @PermissionCallback
    private void trasPermiso(PluginCall call) {
        if (getPermissionState("ubicacion") == PermissionState.GRANTED) seguir(call);
        else call.reject("No diste permiso de ubicación.", "SIN_PERMISO");
    }

    /** Con permiso de ubicación: guarda, programa y, si se pidió, va por «Permitir siempre». */
    private void seguir(PluginCall call) {
        String base = call.getString("base", AvisosServicio.BASE);
        prefs(getContext()).edit().putBoolean("activa", true).putString("base", base).apply();
        UbicacionTrabajo.programar(getContext());
        boolean siempre = Boolean.TRUE.equals(call.getBoolean("siempre", false));
        if (siempre && Build.VERSION.SDK_INT >= 29 && getPermissionState("siempre") != PermissionState.GRANTED) {
            // Desde Android 11 esto abre los ajustes de la app en «Ubicación».
            requestPermissionForAlias("siempre", call, "trasSiempre");
            return;
        }
        call.resolve(estadoActual());
    }

    @PermissionCallback
    private void trasSiempre(PluginCall call) {
        call.resolve(estadoActual());
    }

    @PluginMethod
    public void apagar(PluginCall call) {
        prefs(getContext()).edit().putBoolean("activa", false).apply();
        UbicacionTrabajo.cancelar(getContext());
        call.resolve(estadoActual());
    }

    @PluginMethod
    public void actual(PluginCall call) {
        if (getPermissionState("ubicacion") != PermissionState.GRANTED) {
            requestPermissionForAlias("ubicacion", call, "trasPermisoActual");
            return;
        }
        leer(call);
    }

    @PermissionCallback
    private void trasPermisoActual(PluginCall call) {
        if (getPermissionState("ubicacion") == PermissionState.GRANTED) leer(call);
        else call.reject("No diste permiso de ubicación.", "SIN_PERMISO");
    }

    private void leer(PluginCall call) {
        new Thread(() -> {
            Location l = UbicacionTrabajo.leer(getContext());
            if (l == null) {
                call.reject("No se pudo saber dónde estás (¿ubicación apagada en el teléfono?).", "SIN_UBICACION");
                return;
            }
            JSObject o = new JSObject();
            o.put("lat", l.getLatitude());
            o.put("lon", l.getLongitude());
            o.put("precision", l.hasAccuracy() ? l.getAccuracy() : null);
            o.put("cuando", l.getTime());
            call.resolve(o);
        }, "ubicacion-actual").start();
    }

    private JSObject estadoActual() {
        JSObject o = new JSObject();
        o.put("activa", activa(getContext()));
        o.put("permiso", getPermissionState("ubicacion") == PermissionState.GRANTED);
        o.put("siempre", Build.VERSION.SDK_INT < 29 || getPermissionState("siempre") == PermissionState.GRANTED);
        return o;
    }
}
