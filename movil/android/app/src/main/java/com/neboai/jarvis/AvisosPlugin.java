package com.neboai.jarvis;

import android.Manifest;
import android.content.ComponentName;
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

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Puente de web/notificaciones.js a los avisos del teléfono (Avisos, v15 sin notificación
 * fija): encenderlos, apagarlos, ver cómo están y pedir que la batería no los frene. Con la
 * app en pantalla abre la conexión en vivo (ConexionEnVivo) y la cierra al salir. Al tocar
 * una notificación avisa a la página con el evento «abrir» ({aviso, jid, tipo}), también si
 * la app estaba cerrada.
 */
@CapacitorPlugin(name = "Avisos", permissions = {
        @Permission(alias = "notificaciones", strings = { Manifest.permission.POST_NOTIFICATIONS }) })
public class AvisosPlugin extends Plugin {

    @Override
    public void load() {
        Avisos.crearCanales(getContext());   // también borra el canal de la notificación fija de antes
        if (Avisos.activado(getContext())) Avisos.arrancar(getContext());
        EstadoTelefono.reportarEnOtroHilo(getContext());
        if (getActivity() != null) revisar(getActivity().getIntent());
    }

    /** Al volver a la app: conexión en vivo mientras está en pantalla y una revisión (trae lo
        programado y vuelve a poner las alarmas por si Android las borró). */
    @Override
    protected void handleOnResume() {
        super.handleOnResume();
        if (Avisos.activado(getContext())) {
            Avisos.arrancar(getContext());
            ConexionEnVivo.iniciar(getContext());
            AvisosTrabajo.revisarEnOtroHilo(getContext(), 60 * 1000L);   // también reporta los permisos
        } else {
            EstadoTelefono.reportarEnOtroHilo(getContext());
        }
    }

    /** Al salir de la app: sin conexión en vivo (lo de fondo lo llevan la revisión y las alarmas). */
    @Override
    protected void handleOnPause() {
        ConexionEnVivo.detener();
        super.handleOnPause();
    }

    @Override
    protected void handleOnNewIntent(Intent intent) {
        super.handleOnNewIntent(intent);
        revisar(intent);
    }

    private void revisar(Intent intent) {
        if (intent == null || !Avisos.ABRIR.equals(intent.getAction())) return;
        JSObject o = new JSObject();
        o.put("aviso", intent.getStringExtra("aviso"));
        o.put("jid", intent.getStringExtra("jid"));
        o.put("tipo", intent.getStringExtra("tipo"));
        if (intent.hasExtra(Avisos.ACCION)) {   // v17: un botón de un aviso que cuenta Jarvis
            o.put("accion", intent.getStringExtra(Avisos.ACCION));
            Avisos.quitar(getContext(), intent.getStringExtra("aviso"));
        }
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
        String base = call.getString("base", Avisos.BASE);
        Avisos.prefs(getContext()).edit().putBoolean("activo", true).putString("base", base).apply();
        Avisos.arrancar(getContext());
        ConexionEnVivo.iniciar(getContext());
        AvisosTrabajo.revisarEnOtroHilo(getContext(), 0);
        call.resolve(estadoActual());
    }

    @PluginMethod
    public void desactivar(PluginCall call) {
        Avisos.prefs(getContext()).edit().putBoolean("activo", false).apply();
        Avisos.detener(getContext());
        EstadoTelefono.reportarEnOtroHilo(getContext());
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

    /**
     * La pantalla de la marca que más se acerca a lo que hace falta para que no corten los
     * avisos (v15). que: «autoinicio» o «bateria» (Xiaomi/Redmi/POCO), «nunca» (Samsung: la
     * lista de «Apps que nunca se suspenden» está en Batería). Esas pantallas no son públicas
     * y cambian con cada versión del sistema: se prueba cada una y, si ninguna abre, se abren
     * los ajustes de Jarvis. Devuelve {pantalla: "marca" | "app"} para que la página explique.
     */
    @PluginMethod
    public void ajustesDeLaMarca(PluginCall call) {
        String que = call.getString("que", "");
        String paquete = getContext().getPackageName();
        List<Intent> intentos = new ArrayList<>();
        String marca = marca();
        if ("xiaomi".equals(marca) && "autoinicio".equals(que)) {
            intentos.add(componente("com.miui.securitycenter",
                    "com.miui.permcenter.autostart.AutoStartManagementActivity"));
        } else if ("xiaomi".equals(marca) && "bateria".equals(que)) {
            intentos.add(new Intent("miui.intent.action.HIDDEN_APPS_CONFIG_ACTIVITY")
                    .putExtra("package_name", paquete).putExtra("package_label", BuildConfig.NOMBRE));
            intentos.add(componente("com.miui.powerkeeper", "com.miui.powerkeeper.ui.HiddenAppsConfigActivity")
                    .putExtra("package_name", paquete).putExtra("package_label", BuildConfig.NOMBRE));
        } else if ("samsung".equals(marca) && "nunca".equals(que)) {
            intentos.add(componente("com.samsung.android.lool", "com.samsung.android.sm.battery.ui.BatteryActivity"));
            intentos.add(componente("com.samsung.android.lool", "com.samsung.android.sm.ui.battery.BatteryActivity"));
            intentos.add(componente("com.samsung.android.sm", "com.samsung.android.sm.ui.battery.BatteryActivity"));
        }
        for (Intent intento : intentos) {
            try {
                getActivity().startActivity(intento.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                JSObject o = new JSObject();
                o.put("pantalla", "marca");
                call.resolve(o);
                return;
            } catch (Exception e) {
                // no existe en esta versión del sistema o no se deja abrir: la siguiente
            }
        }
        ajustesDeLaApp();
        JSObject o = new JSObject();
        o.put("pantalla", "app");
        call.resolve(o);
    }

    private static Intent componente(String paquete, String clase) {
        return new Intent().setComponent(new ComponentName(paquete, clase));
    }

    /** «xiaomi» (también Redmi y POCO), «samsung» u «otra». */
    static String marca() {
        String m = (Build.MANUFACTURER + " " + Build.BRAND).toLowerCase(Locale.ROOT);
        if (m.contains("xiaomi") || m.contains("redmi") || m.contains("poco")) return "xiaomi";
        if (m.contains("samsung")) return "samsung";
        return "otra";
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
        o.put("activo", Avisos.activado(getContext()));
        o.put("conectado", ConexionEnVivo.viva());   // solo con la app en pantalla
        long revision = Avisos.prefs(getContext()).getLong("ultima_revision", 0);
        o.put("revisadoHaceMin", revision == 0 ? -1 : (System.currentTimeMillis() - revision) / 60000);
        o.put("alarmasExactas", Alarmas.exactasPermitidas(getContext()));
        o.put("permiso", Build.VERSION.SDK_INT < 33 || getPermissionState("notificaciones") == PermissionState.GRANTED);
        PowerManager pm = getContext().getSystemService(PowerManager.class);
        o.put("bateria", pm != null && pm.isIgnoringBatteryOptimizations(getContext().getPackageName()));
        o.put("marca", marca());
        o.put("fabricante", Build.MANUFACTURER);
        // Si Android deja mostrar notificaciones de Jarvis y cada canal (la persona puede
        // apagar uno solo, p. ej. «Resúmenes y recordatorios», desde los ajustes del sistema).
        androidx.core.app.NotificationManagerCompat nmc = androidx.core.app.NotificationManagerCompat.from(getContext());
        o.put("notificacionesApp", nmc.areNotificationsEnabled());
        android.app.NotificationManager nm = getContext().getSystemService(android.app.NotificationManager.class);
        o.put("canalJarvis", Avisos.canalEncendido(nm, "avisos-jarvis"));
        o.put("canalWhatsapp", Avisos.canalEncendido(nm, "avisos-whatsapp"));
        o.put("alMomento", !AvisoInstantaneo.token(getContext()).isEmpty());   // v16+: señal de Firebase
        o.put("respaldo", true);   // v15+: revisión cada 15 min y alarmas, sin notificación fija
        return o;
    }
}
