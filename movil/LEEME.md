# Jarvis para Android

App de Capacitor que abre el Jarvis de siempre (`server.url` =
`https://asistente.neboaiconsulting.com`, la sesión es la misma cookie) y suma
dos cosas nativas: **grabar reuniones presenciales con la pantalla apagada** y
**escuchar las notas de voz de WhatsApp por el auricular** al acercar el teléfono
a la oreja.

- `NotaVozPlugin.java`: el puente `NotaVoz` (`reproducir`, `pausar`, `ir`,
  `detener`; eventos `progreso`, `fin`, `salida`) que usa `web/apps/whatsapp.js`
  dentro de la app. Reproduce como voz de llamada y, con el sensor de cercanía,
  al acercarlo a la oreja pone la pantalla negra y pasa al auricular; al quitarlo prende la pantalla y pausa (como WhatsApp). En el
  navegador no se puede: ahí sigue el `<audio>` de siempre, por el altavoz.

- `AgendaPlugin.java`: el puente `Agenda` (`permiso`, `leer`) que usa `web/agenda.js`.
  Con el permiso de Contactos devuelve nombre y número de cada contacto; la página
  los manda a `/api/apps/whatsapp/agenda` al abrir (como mucho una vez al día) para
  que los chats de WhatsApp usen el nombre con que la persona guardó a cada uno
  (`backend/whatsapp_agenda.py`). Se borran desde Integraciones.
- `AvisosServicio.java` + `AvisosPlugin.java` (puente `Avisos`, usado por `web/notificaciones.js`,
  desde la v6): notificaciones de los avisos importantes de WhatsApp. Se encienden en
  Integraciones > Avisos. Servicio en primer plano (tipo `specialUse`, notificación fija y
  silenciosa) conectado a `/api/avisos/telefono` con la cookie de la app; muestra los avisos
  sin ver y los quita cuando se leen (READ de Evolution o Jarvis). Al tocar uno, la página
  recibe el evento `abrir` y abre el chat. `ArranqueReceptor` lo vuelve a conectar al prender
  el teléfono. En Xiaomi hace falta «Autoinicio» y batería «Sin restricciones».
- `android/app/src/main/java/com/neboai/jarvis/GrabadoraServicio.java`: servicio
  en primer plano (tipo `microphone`, notificación «Jarvis está grabando» con
  «Terminar»). Graba OGG/Opus mono 16 kHz en pedazos de 5 min y los sube él mismo
  a `/api/reuniones/{id}/audio` con el token de la reunión; si no hay red, quedan
  en `files/cola/` y se reintentan.
- `GrabadoraPlugin.java`: el puente `GrabadoraPresencial` (`iniciar`, `terminar`,
  `estado`) que usa `web/apps/grabadora.js` cuando corre dentro de la app.
- Como la interfaz viene del servidor, los cambios de pantalla no piden otro APK;
  solo los cambios en esta carpeta.

**Compilar:** GitHub Actions (`.github/workflows/apk.yml`) en cada push a `main`
que toque `movil/`, en los PR y a mano; el APK queda en el run → Artifacts →
`jarvis-apk`. Es de depuración, sin tienda: instalarlo permitiendo «orígenes
desconocidos». Con el secreto `JARVIS_APK_FIRMA` (un keystore PKCS12 en base64, alias
`androiddebugkey`, claves `android`; creado el 2026-12-08, copia fuera del repo en
`jarvis-apk-notas-auricular/firma/`) todas salen con la misma firma y se instalan encima: el
workflow se la pasa a Gradle (`JARVIS_APK_FIRMA_ARCHIVO`) y no sube el APK si salió con otra.
Sin el secreto, cada compilación tiene otra firma y hay que desinstalar la anterior. Local: `npm ci && npx cap sync android && cd android && ./gradlew assembleDebug`
(JDK 21 + Android SDK). Android 10 o más nuevo.

Conectar Gmail/Outlook (Integraciones) conviene hacerlo desde el navegador: Google
no deja iniciar sesión dentro de una WebView.
