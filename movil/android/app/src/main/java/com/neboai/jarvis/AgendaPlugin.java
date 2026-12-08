package com.neboai.jarvis;

import android.Manifest;
import android.database.Cursor;
import android.provider.ContactsContract.CommonDataKinds.Phone;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

import java.util.HashSet;
import java.util.Set;

/**
 * La agenda del teléfono para Jarvis: nombre y número de cada contacto, nada más.
 *
 * WhatsApp vinculado (Evolution) solo trae el nombre que cada contacto se puso; el nombre
 * con que la persona lo guardó vive en su teléfono. web/agenda.js lo pide al abrir la app
 * (una vez al día, con su permiso) y lo manda a /api/apps/whatsapp/agenda.
 *
 * "normalizado" es el número en formato internacional que calcula Android con el código de
 * país del teléfono (puede venir vacío); el servidor usa ese o el número tal cual.
 */
@CapacitorPlugin(name = "Agenda", permissions = {
        @Permission(alias = "contactos", strings = { Manifest.permission.READ_CONTACTS }) })
public class AgendaPlugin extends Plugin {

    @PluginMethod
    public void permiso(PluginCall call) {
        JSObject o = new JSObject();
        o.put("estado", getPermissionState("contactos").toString());
        call.resolve(o);
    }

    @PluginMethod
    public void leer(PluginCall call) {
        if (getPermissionState("contactos") != PermissionState.GRANTED) {
            requestPermissionForAlias("contactos", call, "trasPermiso");
            return;
        }
        leerYDevolver(call);
    }

    @PermissionCallback
    private void trasPermiso(PluginCall call) {
        if (getPermissionState("contactos") == PermissionState.GRANTED) {
            leerYDevolver(call);
        } else {
            call.reject("No diste permiso para leer los contactos.", "SIN_PERMISO");
        }
    }

    private void leerYDevolver(PluginCall call) {
        new Thread(() -> {
            String[] columnas = { Phone.DISPLAY_NAME, Phone.NUMBER, Phone.NORMALIZED_NUMBER };
            JSArray lista = new JSArray();
            Set<String> vistos = new HashSet<>();
            try (Cursor c = getContext().getContentResolver().query(Phone.CONTENT_URI, columnas, null, null, null)) {
                while (c != null && c.moveToNext()) {
                    String nombre = c.getString(0);
                    String numero = c.getString(1);
                    String normalizado = c.getString(2);
                    if (nombre == null || nombre.trim().isEmpty() || numero == null) continue;
                    String clave = nombre + "|" + (normalizado != null ? normalizado : numero.replaceAll("\\D", ""));
                    if (!vistos.add(clave)) continue;          // el mismo número repetido en varias cuentas
                    JSObject o = new JSObject();
                    o.put("nombre", nombre.trim());
                    o.put("numero", numero);
                    o.put("normalizado", normalizado != null ? normalizado : "");
                    lista.put(o);
                }
                JSObject respuesta = new JSObject();
                respuesta.put("contactos", lista);
                call.resolve(respuesta);
            } catch (Exception e) {
                call.reject("No se pudo leer la agenda: " + e.getMessage(), "ERROR", e);
            }
        }, "jarvis-agenda").start();
    }
}
