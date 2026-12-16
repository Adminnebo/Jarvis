# Jarvis en iPhone y iPad

No hay app nativa de iOS. En iPhone y iPad, Jarvis se usa desde Safari o, mejor, como **app de inicio**: Compartir › Agregar a pantalla de inicio. Al abrir Jarvis en el teléfono sale una ventanita con los pasos y un dibujo. Si la cierras, no vuelve en 30 días, pero queda el botón «Agregar a inicio» en Ajustes (menú Más) y en Integraciones › Este dispositivo.

Revisado el 16 de diciembre de 2026 para Safari 17 y 18 y la app de inicio (iOS 16.4 o más nuevo).

## Qué funciona

| Función | Safari | App de inicio | Notas |
|---|---|---|---|
| Chat escrito y respuestas en vivo | sí | sí | |
| Respuesta leída en voz | sí | sí | El primer toque habilita la voz (iOS lo exige). Con el iPhone en silencio puede no sonar. |
| Dictado (micrófono del chat) | con límites | con límites | Usa el dictado de Siri, que tiene que estar encendido. iOS lo corta seguido. |
| Manos libres con «Jarvis» | con límites | con límites | Se corta con la pantalla apagada o con Jarvis de fondo. |
| Voz en vivo | sí | sí | Con el micrófono abierto, iOS puede bajar el volumen. |
| Notificaciones | no | **sí (Web Push)** | Solo en la app de inicio, con iOS 16.4 o más nuevo. Hay que encenderlas con un toque en Ajustes › Notificaciones o en Integraciones. |
| Ubicación para recordatorios con lugar | con Jarvis abierto | con Jarvis abierto | La web no tiene segundo plano. |
| Grabadora de reuniones presenciales | sí | sí | Graba en mp4. Si se bloquea la pantalla, la grabación para. |
| Grabar notas de voz en WhatsApp | sí | sí | Salen en m4a y Evolution las convierte. |
| Escuchar notas de voz que llegan | por probar | por probar | Llegan en Ogg/Opus y sin respuesta por partes (Range). Puede que Safari no las reproduzca. Ver «Pendiente». |
| Meet | abre la app de Meet o Safari | igual | En el teléfono no hay ventanita, a propósito. |
| PDF de cotizaciones y enlaces | sí | sí | Se abren en una pestaña o en la hoja de Safari, con Compartir. |
| PDF en la vista previa de Drive | botón «Abrir el archivo completo» | igual | Dentro de un marco, iOS solo muestra la primera página. |
| Copiar al portapapeles | sí | sí | |
| Barra de abajo, notch y zonas seguras | sí | sí | Usa `env(safe-area-inset-*)`, también con el teléfono de lado. |
| Zoom al escribir | no hace zoom | no hace zoom | Los campos van a 16 px en iOS. |
| Arrastrar en el menú «Más» | sí | sí | Mantén el dedo sobre un cuadrito y arrástralo. |
| Vibración | no | no | iOS no la tiene en la web. No rompe nada. |

## Qué no se puede y por qué

| Función | Por qué | Qué haría falta |
|---|---|---|
| Reloj (Wear OS) | Es un reloj Android. El Apple Watch necesita una app nativa. | App nativa de watchOS. |
| Lentes Ray-Ban Meta | La conexión usa el SDK de Meta desde la app de Android. | App nativa de iOS con el SDK de Meta. |
| Agenda / contactos del teléfono | Safari no deja leer los contactos. | App nativa de iOS. |
| Voz o ubicación con la pantalla bloqueada | iOS congela las webs en segundo plano. | App nativa de iOS. |
| Quitar sola la notificación al leer el chat | Web Push no puede borrar una notificación ya mostrada sin mostrar otra, y iOS castiga los pushes «mudos». | App nativa de iOS. |
| Instalar con un botón | Apple no da ninguna forma de hacerlo: solo Compartir › Agregar a inicio. | Nada: así es iOS. |

**App nativa de iOS.** Haría falta la cuenta de Apple Developer (US$99 al año), una Mac con Xcode para compilar y firmar, y pasar la revisión de la App Store (o TestFlight para pruebas). Con Capacitor, la mayor parte de `movil/` se reaprovecha, pero cada plugin nativo (Avisos, Agenda, Reloj, Lentes, NotaVoz) hay que escribirlo de nuevo en Swift.

## Notificaciones Web Push

Llega lo mismo que va al APK:

- los chats de WhatsApp que cumplen tus reglas de Avisos;
- el resumen «Al día»;
- los recordatorios.

Al tocar una notificación, queda vista y se abre donde corresponde: el chat, Al día o Recordatorios. También funcionan en Chrome, Edge, Firefox y Safari de la computadora. En el APK de Android no se usan: ahí siguen las notificaciones nativas.

Código:

- `backend/push_web.py`;
- `backend/rutas_push.py`;
- `web/sw.js`: el service worker, sin caché y sin manejador de fetch;
- `web/push.js`.

### Encenderlas en el servidor

Hasta que estén las claves, todo queda apagado: no se registra el service worker y no aparece ningún botón de notificaciones.

En el EC2 de Jarvis (`ssh jarvis`), en la carpeta del `docker-compose.yml`:

1. Genera las claves **una sola vez**:

   ```sh
   docker compose exec jarvis python -m backend.push_web --generar
   ```

   Imprime las tres líneas. En local, sin Docker, el comando es `python -m backend.push_web --generar`.

2. Agrega las tres líneas a `jarvis.env` (solo root) y cambia el contacto:

   ```
   JARVIS_VAPID_PUBLICA=...    # clave pública, base64url (65 bytes)
   JARVIS_VAPID_PRIVADA=...    # clave privada, base64url (32 bytes); es un secreto
   JARVIS_VAPID_CONTACTO=mailto:alguien@neboaiconsulting.com   # o https://...; opcional
   ```

3. Vuelve a crear el contenedor para que lea el archivo: `docker compose up -d jarvis`. Un `restart` no basta.

No cambies las claves después: si cambian, todas las suscripciones dejan de servir y cada persona tiene que volver a activar las notificaciones.

## Pendiente (se puede, con trabajo)

- **Notas de voz que llegan, en iPhone.** Primero hay que confirmar en un iPhone real si suenan. Si no suenan, hay dos caminos:
  - pedirle a Evolution el audio en mp4 (`convertToMp4`) cuando el que pide es iOS;
  - servir `/api/apps/whatsapp/archivo/{id}` con Range (respuesta 206).
- **Teclado.** En iOS el teclado puede dejar la barra de abajo flotando. Se puede esconder la barra con `visualViewport` mientras el teclado está abierto, pero hay que probarlo en un iPhone.
