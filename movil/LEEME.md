# Las apps de Android (Jarvis, Odim…)

**Una app por asistente, todas de este mismo código y con la misma versión.** Lo que cambia de una a
otra está en `asistentes.json`: nombre, paquete, dirección, esquema de enlace y si lleva lentes y
reloj. Gradle saca de ahí un sabor (*flavor*) por asistente; el código usa `BuildConfig.NOMBRE`,
`BASE`, `LENTES` y `RELOJ`. Cada app tiene sus propios datos, sesión y avisos (otro paquete), así que
dos conviven en el mismo teléfono. Un cambio aquí llega a todas.

**Agregar un asistente:** una entrada en `asistentes.json` y su icono en
`android/app/src/<id>/res/` (el de Odim se dibuja con `iconos/odim/icono.py`). Su servidor
necesita `/api/movil/version` y `/api/movil/apk` (`backend/movil_version.py`) para que se actualice
sola. Los lentes piden además registrar ese paquete en Meta. **La ficha de Jarvis no se cambia**: con
otro paquete u otra firma, los teléfonos que ya la tienen no podrían actualizar.

`comprobar_apps.py` corre en cada compilación y falla si una app lleva la dirección de otra.
Este repositorio es público: aquí solo van nombre, dirección e icono de cada asistente.

## La de Jarvis

App de Capacitor que abre el Jarvis de siempre (`https://asistente.neboaiconsulting.com`, la sesión
es la misma cookie) y suma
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
- `Avisos.java` + `AvisosPlugin.java` (puente `Avisos`, usado por `web/notificaciones.js`):
  notificaciones de los avisos importantes. Se encienden en Integraciones > Avisos. Sin
  servicio en primer plano ni notificación fija (desde la v15): con la app abierta llegan por
  la conexión en vivo (`ConexionEnVivo`); cerrada, por la señal de Firebase
  (`AvisoInstantaneo`, desde la v16) y, de respaldo, por una revisión cada 15 min
  (`AvisosTrabajo` y `AvisosAlarma`). Se quitan solas cuando se leen. Al tocar una, la página
  recibe el evento `abrir`. La de un correo importante (v17) se despliega con el porqué y la
  sugerencia, y trae dos respuestas rápidas y «Responder»: abren la app con el borrador escrito
  (`respuesta` en el evento `abrir`), nunca lo envían. En Xiaomi hace falta «Autoinicio» y batería «Sin restricciones».
- `AvisoInstantaneo.java` + `JarvisApp.java`: Firebase Cloud Messaging. La señal va **sin
  contenido** («hay algo nuevo») y la app pide su lista a Jarvis con su sesión. No hay
  `google-services.json` en el repositorio: el servidor de cada asistente da los datos con los
  avisos (`JARVIS_FIREBASE_APP` y `JARVIS_FIREBASE_CUENTA`, ver `backend/push_firebase.py`), así
  que Jarvis y Odim usan proyectos distintos con el mismo código. Sin esas variables, o en un
  teléfono sin los servicios de Google, queda la revisión de cada 15 min.
- `UbicacionPlugin.java` + `UbicacionTrabajo.java` (puente `Ubicacion`, usado por `web/ubicacion.js`,
  desde la fase 2 de Jarvis pasivo): la ubicación **aproximada** para los recordatorios con lugar
  (`backend/recordatorios.py`: cuándo salir para llegar a tiempo). Se enciende en Recordatorios ›
  Ajustes › «Compartir mi ubicación». `actual` la lee una vez; `encender` guarda el interruptor y
  programa un trabajo de WorkManager (`androidx.work`) que cada 15 min la manda a
  `/api/recordatorios-ubicacion` con la cookie de la app (el servidor guarda solo la última,
  redondeada, y responde 409 si el interruptor está apagado: entonces se apaga solo). Con la app
  cerrada Android solo la da con «Permitir siempre» (`ACCESS_BACKGROUND_LOCATION`, botón «Permitir
  también con la app cerrada», que en Android 11+ abre los ajustes de la app). Sin el plugin (APK
  viejo, navegador, iPhone) la página usa la ubicación del navegador mientras Jarvis está abierto.
- `lentes/` (Kotlin, desde la v7): los lentes Ray-Ban Meta, lo que antes hacía la app aparte
  Jarvis Lentes. `LentesPlugin.kt` es el puente `Lentes` que usa `web/lentes.js`: en
  Integraciones > Reloj y lentes, «Conectar lentes» va paso a paso (permisos de micrófono y
  dispositivos cercanos → registrar Jarvis en la app Meta AI, que se abre encima y vuelve sola
  → permiso de la cámara de los lentes, que también da Meta AI). Con los lentes conectados,
  «Voz en vivo» habla por ellos: `LentesServicio.kt` (servicio en primer plano `microphone` +
  `connectedDevice`, sigue con la pantalla apagada, notificación con «Terminar») corre
  `voz/SesionEnVivo.kt`, que sube el PCM del micrófono de los lentes a `/api/voz/vivo` con la
  cookie de la app (`Cuenta.kt`) y pone la respuesta en sus parlantes. Sin lentes cerca va por el
  teléfono. `audio/` y `camara/` son los de la app Jarvis Lentes, sin cambios (ver sus
  comentarios: SCO, fotos con el micrófono en pausa, el SDK en preview). Android 12 o más nuevo
  para los lentes; en Meta AI hace falta el modo desarrollador (Ajustes › Información de la app,
  5 toques en la versión) para la cámara. El SDK (`com.meta.wearable:mwdat-*` 0.9.0) se baja de
  GitHub Packages con `GITHUB_TOKEN` (en Actions el del workflow; en local `gh auth token`).
- `reloj/` (Kotlin, desde la v8): instala la app del reloj (Wear OS) desde el teléfono, sin
  Play Store ni computadora. `RelojPlugin.kt` es el puente `Reloj` que usa `web/reloj.js`
  (Integraciones > Reloj y lentes > «Instalar en el reloj»). `InstaladorReloj.kt` hace por
  Wi-Fi lo de `adb pair` + `adb connect` + `adb install` con la librería Kadb: se empareja con
  el código de 6 números de «Vincular nuevo dispositivo» del reloj (la llave ADB del teléfono
  queda en `files/adb/` y la próxima vez basta conectar), instala
  `assets/reloj/jarvis-reloj.apk` (la app del reloj compilada desde `Adminnebo/jarvis-reloj`;
  para actualizarla se reemplaza ese archivo y se sube `versionCode`), le da el micrófono, la
  abre con un código de vinculación de la cuenta (`am start … --es vinculo`, que la app del
  reloj canjea sola desde la v2.1) y apaga la depuración inalámbrica del reloj.
  `BuscadorAdb.kt` encuentra el reloj por mDNS (`_adb-tls-pairing._tcp`,
  `_adb-tls-connect._tcp`); si no lo ve, se escriben la IP y los puertos a mano. Kadb va en la
  2.1.1 (desde la 2.1.2 pide compileSdk 37) y viene compilada con Kotlin 2.3: por eso
  `-Xskip-metadata-version-check`. Su dependencia spake2-java sale de JitPack.
- `reloj/InstaladorReloj.kt` (desde la v11): al instalar Jarvis en el reloj le deja la hora
  automática y la zona horaria del teléfono (`cmd time_zone_detector suggest_manual_time_zone`,
  o `service call alarm 3` en versiones viejas). Un reloj instalado así no está emparejado con la
  app oficial y quedaba con otra zona (reporte de Carlos: 4:44 en vez de 2:42).
- `reloj/` (desde la v13): **actualizar el reloj sin APK nuevo del teléfono.** Jarvis publica
  la app del reloj que está en `assets/reloj/jarvis-reloj.apk` (`GET /api/reloj/version` y
  `/api/reloj/apk`, `backend/reloj_version.py`; la versión se lee del propio APK y las notas de
  `assets/reloj/jarvis-reloj.json`). `DescargaReloj.kt` la baja con la sesión de la página,
  comprueba sha256, paquete y versión, e `InstaladorReloj` instala la más nueva entre esa y la
  que trae el APK. «Actualizar reloj» (Integraciones) solo conecta (el reloj ya está emparejado:
  basta encender su depuración inalámbrica), no toca el vínculo y no reinstala si ya la tiene.
  Al instalar o actualizar le da a la app del reloj «Instalar apps desconocidas»
  (`appops set … REQUEST_INSTALL_PACKAGES allow`): desde la 2.3 el reloj se actualiza solo
  (Jarvis › «Actualizar» en el reloj, instalador del sistema). **Publicar una versión nueva del
  reloj = PR que reemplaza `assets/reloj/jarvis-reloj.apk` (y `jarvis-reloj.json`), sin subir
  el `versionCode` del teléfono.** Al desplegarse, a quien tenga un reloj más viejo le llega
  «Hay una actualización para tu reloj» (una vez por versión).
- `actualizacion/` (Kotlin, desde la v14): **la app se actualiza sola, sin mandar APKs.** Al
  unir a `main` un cambio de `movil/` con el `versionCode` más alto, el workflow (job
  `publicar`, `movil/publicar_apk.py`) crea el Release `movil-v<versionCode>` con `<id>.apk`
  y `<id>-movil.json` de cada asistente (sha256, tamaño, notas de `movil/novedades.json`). Jarvis lo lee cada
  10 min, baja el APK, lo comprueba y lo sirve en `/api/movil/version` y `/api/movil/apk`
  (`backend/movil_version.py`). La app dice su versión (cabecera `X-Jarvis-Movil-Version`, la
  página al abrir y `AvisosServicio`) y a quien tenga una vieja le llega «Hay una versión nueva
  de Jarvis» (una vez por versión). En Integraciones › App de Jarvis › «Actualizar la app»,
  `ActualizacionPlugin` (puente `Actualizacion`, `web/app-movil.js`) pide una sola vez
  «Instalar apps desconocidas», baja el APK, comprueba sha256, paquete, versión más alta y
  la MISMA firma que la instalada, y abre el instalador de Android: la persona toca
  «Actualizar» (Android siempre lo pregunta). Un APK de antes de la v14 recibe un enlace para
  bajar la nueva una vez con Chrome (`https://asistente.neboaiconsulting.com/descargar/jarvis.apk`,
  servido por Jarvis; el Release de GitHub es solo de donde el servidor la copia).
  **Publicar una versión = subir `versionCode`/`versionName` en `app/build.gradle` (y las notas
  en `novedades.json`) y unir a `main`.** Sin subir el `versionCode` no se
  publica nada, salvo la app de un asistente que todavía no tenga ninguna: esa se agrega al Release
  de la versión actual sin tocar a las demás.
- `MainActivity.java` (desde la v10): la primera vez que se abre pide juntos el micrófono y las
  notificaciones, y con el permiso de notificaciones enciende solo el servicio de avisos
  (`AvisosServicio`), sin tener que ir a Integraciones. Se pregunta una sola vez (marca
  `permisos_iniciales_v10`); lo demás (ubicación, contactos, bluetooth, cámara) se sigue pidiendo
  cuando hace falta.
- `MainActivity.java` (desde la v9): el botón (o gesto) atrás primero le pregunta a la página
  (`window.jarvisAtras` en `web/estructura.js`) si hay algo que cerrar —el menú «Más» de
  cuadritos, su página de Ajustes, el modo de editar la barra, el menú de avisos— y lo cierra por
  capas. Si no había nada abierto, hace lo de siempre (Jarvis pasa a segundo plano). Con un APK
  más viejo la página funciona igual, solo que atrás sale de la app como antes.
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
`apps-android`. Son de depuración, sin tienda: se instalan permitiendo «orígenes
desconocidos». Con el secreto `JARVIS_APK_FIRMA` (un keystore PKCS12 en base64, alias
`androiddebugkey`, claves `android`; creado el 2026-12-08, copia fuera del repo en
`jarvis-apk-notas-auricular/firma/`) todas salen con la misma firma y se instalan encima: el
workflow se la pasa a Gradle (`JARVIS_APK_FIRMA_ARCHIVO`) y no sube el APK si salió con otra.
Sin el secreto, cada compilación tiene otra firma y hay que desinstalar la anterior. Local: `npm ci && npx cap sync android && cd android && ./gradlew assembleDebug`
(JDK 21 + Android SDK; para el SDK de los lentes, `GITHUB_TOKEN=$(gh auth token)`). Android 10 o más nuevo (los lentes, 12).

Conectar Gmail/Outlook (Integraciones) conviene hacerlo desde el navegador: Google
no deja iniciar sesión dentro de una WebView.
