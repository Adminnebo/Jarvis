# Jarvis

Asistente personal con voz, memoria persistente y acceso directo a tu base de
datos de Supabase.

## Arrancarlo

1. Doble clic en `iniciar.bat`. La primera vez instala todo solo.
2. Se abre en http://127.0.0.1:8123

El punto junto al nombre está verde cuando la clave de OpenAI está bien puesta.

## Desplegarlo en un servidor

Railway (u otro con Railpack) detecta FastAPI, pero busca `main.py` en la raíz
y el nuestro está en `backend/`. Por eso hay un [railpack.json](railpack.json)
que fija el arranque:

```
uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

### Contraseña obligatoria

**Si Jarvis detecta que corre hospedado y no hay `JARVIS_PASSWORD`, no sirve
nada.** Muestra una página explicando cómo configurarla y devuelve 503.

Es deliberado. Sin ella, cualquiera con la URL podría consultar tus bases de
datos, leer tus recuerdos y gastar tus créditos de OpenAI. Un despliegue que no
arranca es mejor que uno abierto.

En local no cambia nada: sin la variable, funciona como siempre.

La sesión es una cookie firmada con HMAC, `HttpOnly` y `Secure` en servidor.
No hay estado en memoria, así que sobrevive a los reinicios.

### Varias personas

Cada persona tiene su propia contraseña, en su propia variable:

```
JARVIS_PASSWORD=...          # la tuya: administras Jarvis
JARVIS_PASSWORD_JORGE=...    # Jorge
```

La pantalla de acceso no pide usuario: **la contraseña que escribes ya dice
quién eres**, así que tienen que ser distintas entre sí. Si dos coinciden,
Jarvis avisa al arrancar, porque serían indistinguibles y compartirían memoria.

Cada uno tiene su conversación, su memoria y su nombre —que sale del sufijo de
la variable—. Las fuentes de datos, el esquema y las leyendas de tablas son
comunes: son de la empresa, no de la persona.

Quien entra con `JARVIS_PASSWORD` es el administrador —el super admin— y el
único, junto al `super_admin` de los paneles, que ve las funciones de la barra
de arriba: consumo, fuentes, dispositivos, memoria y reiniciar. Los demás solo
conversan, aunque Jarvis sí consulta las bases en su nombre. Lo que importa
—consumo con el costo real y el margen, fuentes con sus credenciales,
organizaciones— además el servidor lo niega con un 403: esconder el botón no
alcanza.

Para quitarle el acceso a alguien, borra su variable y vuelve a desplegar. Para
cerrar todas las sesiones a la vez, cambia `JARVIS_CLAVE_SECRETA`.

La memoria de cuando había un solo usuario se adjudica sola al administrador la
primera vez que arranca. Los archivos viejos no se borran.

### Entrar desde los paneles

Quien use el inbox, cotizaciones o cobranzas puede entrar a Jarvis de un clic,
sin escribir contraseña. El super admin lo concede marcando **Usar Jarvis** en
el panel de usuarios.

Solo el rol `super_admin` del panel administra Jarvis. El rol `admin` del panel
y la casilla **Administrar Jarvis** entran, pero como cualquiera: a conversar,
sin las funciones de arriba. Administrar es ver el consumo con el costo real y
el margen, y eso no es para el cliente.

Al entrar desde un panel, arriba se ve el nombre de la persona y un botón
**Volver al panel**, que cierra la pestaña de Jarvis y deja a la persona donde
estaba.

Jarvis valida la sesión de Supabase del panel y relee el perfil cada minuto, así
que quitar la casilla deja fuera a la persona enseguida, sin esperar a que
caduque su cookie.

Necesita `SUPABASE_ANON_KEY`, `SUPABASE_PROJECT_REF` y
`SUPABASE_SERVICE_ROLE_KEY`. Si falta alguna, este acceso queda apagado —se
avisa al arrancar— y las contraseñas por variable siguen funcionando.

El perfil se lee por la API de Supabase con la service role, no con una
conexión directa a Postgres: así no hace falta la contraseña de la base, que
solo servía para leer una fila. Si falla, el mensaje dice el código HTTP:
**401** es la service role mal puesta; **404**, que el proyecto no tiene la
tabla `profiles` (o que `SUPABASE_PROJECT_REF` apunta a otro proyecto).

Para cobrarle a la empresa dueña de los paneles lo que consume su gente:

```
JARVIS_ORGANIZACION_PANELES=JH Electroalambres
```

Al arrancar se crea esa organización, y todo el que entra desde un panel queda
adentro con el login que ya tiene: no hace falta crearle otra cuenta. Su id
es fijo, `paneles`, así que se puede renombrar sin partirle el historial y
nadie que se registre con el mismo nombre se queda con ella. Su margen propio,
si lo necesita, va en `JARVIS_MARGEN_PANELES`. Sin la variable, quien entra
desde los paneles es de la casa, como hasta ahora.

Quién es miembro lo sigue decidiendo el panel de usuarios de Supabase (la
casilla **Usar Jarvis**), no el botón **Organización** de Jarvis.

### Organizaciones

Además de las contraseñas por variable, hay cuentas con correo y contraseña
agrupadas en organizaciones. **Solo quien administra Jarvis las crea**, desde
*Nueva organización* en el tablero de **Consumo** (o en `/registro`): se carga
la organización con su primera persona, que entra después con su correo en
`/acceso/cuenta`. Sumar más gente a una organización también es del super
admin: quien la administra ya no lo hace desde Jarvis.

El registro no es abierto a propósito. Las fuentes de datos son comunes a
todo el que entra, así que un registro abierto dejaba que cualquiera con la
URL se creara una cuenta y consultara los datos del negocio.

Una cuenta de organización nunca toca Fuentes, Esquema o Consumo —eso sigue
siendo de quien administra Jarvis—. Vive en `data/jarvis.db` (SQLite, sin
dependencias nuevas), no en variables de entorno.

Sirve para atribuir el consumo: cada registro guarda qué organización lo
generó, así el tablero de **Consumo** muestra cuánto gastó cada una.

### Cuánto consumió cada una

**Lo que se consume desde un reloj** se suma a la organización que diga
`JARVIS_RELOJ_ORGANIZACION`, bajo un solo nombre (`JARVIS_RELOJ_NOMBRE`,
"Reloj" por defecto). Es así porque los relojes no se loguean: entran con la
clave del puente, que es la misma para todos, y no hay a quién atribuirle cada
consulta.

Para que Jarvis sepa que es un reloj, **dale al puente su propia clave**:
`JARVIS_PASSWORD_RELOJ` acá y la misma en la configuración del puente. Su
usuario pasa a ser `reloj` y todo lo que haga —chat, voz, fotos— se suma ahí,
sin tocar el reloj. Si el puente comparte la clave del admin, lo único que lo
distingue es que pide respuestas cortas para su pantalla, y eso solo alcanza
para el chat.

La clave del puente tiene que ser **distinta de la del admin**: si es la
misma, el login se queda con el admin, lo que gasta el puente no llega a
ninguna organización y no se cobra. Jarvis lo avisa al arrancar.

**Un puente que sigue con la clave del admin** puede presentarse con el
encabezado `X-Jarvis-Puente: lentes` (o `reloj`). Sigue entrando como admin
—comparte su conversación y su memoria—, pero su gasto se anota como de ese
puente: se ve aparte en el tablero y, si está `JARVIS_<PUENTE>_ORGANIZACION`,
se le cobra a esa organización. Es una pista, no una credencial. El puente de
los lentes lo manda siempre.

**Los lentes funcionan igual**: `JARVIS_PASSWORD_LENTES` acá y la misma en
`JARVIS_PASSWORD` de `puente-android`, con `JARVIS_LENTES_ORGANIZACION` y
`JARVIS_LENTES_NOMBRE` ("Lentes"). La clave propia gana a la pista de las
respuestas cortas, que los lentes también piden y los hacía pasar por reloj.

En cuanto un reloj mande su propio token —el del código de vinculación— deja
de caer en esa bolsa y cuenta por su dueño, sin tocar nada.

### Lo que se cobra aparte de texto y voz

Además del chat y la voz, se anotan (y se cobran con el mismo margen):

| Modo | Qué es | Cómo se cobra | Quién lo informa |
|---|---|---|---|
| `transcripcion` | lo que dice el usuario en la voz, con `gpt-live-transcribe` | por duración, $0.017 el minuto | el navegador y el puente, del evento `input_audio_transcription.completed` |
| `tts` | la respuesta leída en voz alta por un puente (`gpt-4o-mini-tts`) | tokens: $0.60/M de texto, $12/M de audio | el puente, del `usage` que da el TTS con `stream_format: "sse"` |
| `cotizacion` | el PDF de cada cotización | por crédito (el `credits` de la respuesta; con `pdfjh` es 0, el servicio es propio) | Jarvis mismo |

Todo entra por `POST /api/consumo/voz` con `{"modo", "modelo", "uso"}` —el
uso tal cual lo devolvió el proveedor, nunca un precio—, y el precio lo pone
`data/precios.json`. Un modo desconocido se rechaza con 400. Con
`{"modo": "apertura"}` un puente avisa que abrió una sesión de voz; las de la
web y el reloj las anota `/api/voz/sdp` solo.

El tablero de **Consumo** muestra **Por origen** (web, puente de los lentes,
puente del reloj, cotizaciones): el costo y lo cobrado de cada uno, cómo se
compone y cuántas sesiones de voz se abrieron contra cuántas informaron su
duración. Si no cuadran, alguien dejó de informar su gasto.

Quienes dan soporte no aparecen como clientes: el consumo de **Jorge
Salamanca, Lucas Marte y Edmond Constantin** sale junto, en una sola fila
llamada **NEBO Support**, y así viaja también a la nota de agentia. Se cambia
con `JARVIS_SOPORTE` (nombres separados por coma) y `JARVIS_SOPORTE_NOMBRE`.

El nombre tiene que coincidir entero con el que muestra el tablero —no
distingue mayúsculas, tildes ni espacios de más—, para que un cliente que se
llame "Lucas" no quede escondido dentro del soporte.

El tablero de **Consumo** tiene un desplegable por organización. Cerrado,
muestra sus consultas, el costo real, el margen, lo cobrado en el periodo y lo
consumido en total; abierto, lo mismo **por persona**. Los nombres salen de
donde vive cada cuenta: la tabla de usuarios, el perfil del panel (pedidos a
Supabase todos de una vez) o la variable de la contraseña. Si Supabase no
responde, el tablero sale igual, con el id en lugar del nombre.

El margen es un porcentaje sobre lo que cobra OpenAI, por variable de entorno:

```
JARVIS_MARGEN=30                      # a todas: costo mas un 30%
JARVIS_MARGEN_51512a3363c7f591=50     # a esta, 50%. El id sale en el tablero
```

Sin variable, se cobra al costo. Acepta `30`, `30%` o `12,5`; un valor que no
sea un porcentaje de 0 en adelante se ignora y **se avisa al arrancar**, igual
que un `JARVIS_MARGEN_<id>` que no corresponda a ninguna organización. Mejor
enterarse en el log que descubrir a fin de mes que alguien se facturó al
costo.

El cliente ve solo lo que paga, con el margen ya adentro. El costo real y el
porcentaje no salen en su respuesta: con esos dos sacaría cuánto se le gana.
Esas cifras están solo en el tablero de **Consumo**, que es del admin.

**No hay corte por consumo**: esto mide y deja el número listo para facturar,
pero nadie se queda sin servicio. Quien entra por `JARVIS_PASSWORD` o desde un
panel no tiene organización, así que no se le mide nada: es de la casa, no un
cliente.

**Lo que esto no resuelve**: el consumo de la voz en vivo lo reporta el
navegador (`POST /api/consumo/voz`), no el servidor. Sirve para medir, pero
alguien que modifique su cliente podría no reportarlo. Para cobrar voz sin
confiar en el cliente habría que reconciliar contra la API de uso de OpenAI,
o cobrar por minuto de sesión, que sí lo mide el servidor. El modo texto no
tiene ese problema: el costo se calcula acá.

### Descontarlo del saldo en agentia

Lo que consume cada organización, con el margen, se descuenta de su saldo en
agentia (`POST /api/credits/adjust`), con concepto `Jarvis` y el nombre de la
persona en la nota:

```
JARVIS_CREDITOS_URL=https://app.swordaisolutions.com/api/credits/adjust
JARVIS_CREDITOS_CALLER_ID=14
JARVIS_CREDITOS_API_KEY=...                 # secreto: solo en el servidor
JARVIS_CREDITOS_CLIENTE_PANELES=<clientId>  # una por organización
```

agentia redondea el monto a centavos, y una respuesta de Jarvis cuesta décimas
de centavo: mandada sola, descontaría $0.00. Por eso lo cobrado **se junta por
persona y sale en centavos enteros**; lo que no llega a un centavo espera al
próximo envío. Un hilo de fondo manda lo juntado cada 5 minutos
(`JARVIS_CREDITOS_CADA_MINUTOS`).

Cada envío se anota antes de mandarse, con una referencia única que agentia no
aplica dos veces: si la red se cae o el servidor se reinicia a mitad de camino,
se reintenta sin cobrar doble. Se cobra **desde que se configura**, no hacia
atrás.

No cobrar por un error de configuración no rompe nada a la vista, así que se
avisa: al arrancar, si falta una de las tres variables o un
`JARVIS_CREDITOS_CLIENTE_<id>` no corresponde a ninguna organización; y en el
tablero de **Consumo**, una línea con lo enviado y lo que quedó sin mandar.

### Vincular un reloj

Desde **Dispositivos**, cualquiera ya logueado —por contraseña, por panel o
por una cuenta de organización— genera un código de 6 caracteres. Se escribe
en el reloj, vale 10 minutos y sirve una sola vez: a cambio, el reloj recibe
un token propio que manda como `Authorization: Bearer <token>` en cada pedido,
sin volver a pedir nada. Cada reloj queda con su propia identidad —su
conversación, su memoria, su gasto— en vez de compartir la sesión del admin.

### Variables a configurar

| Variable | |
|---|---|
| `OPENAI_API_KEY` | Obligatoria |
| `JARVIS_PASSWORD` | Obligatoria al hospedar. Quien entra con ella administra |
| `JARVIS_PASSWORD_<NOMBRE>` | Una por cada persona más que pueda entrar |
| `JARVIS_DATA_DIR` | Ruta del volumen persistente |
| `JARVIS_CLAVE_SECRETA` | Cifra las credenciales y firma las sesiones |
| `JARVIS_MARGEN` | Porcentaje sobre OpenAI que se cobra a las organizaciones |
| `JARVIS_MARGEN_<id>` | El de una organización en particular. Pisa al general |
| `JARVIS_ORGANIZACION_PANELES` | Organización de quienes entran desde los paneles |
| `JARVIS_SUPERADMINS` | Ids (`sb-<uuid>`, `u-<id>`) que ven la pestaña Cuentas. Vacía = nadie |
| `JARVIS_CLAVES_PROPIAS` | `apagado` desactiva entera la clave propia (emergencia). Por defecto encendida, sin efecto hasta que un superadmin marque cuentas |
| `JARVIS_CREDITOS_URL` / `_CALLER_ID` / `_API_KEY` | Descontar el consumo del saldo en agentia |
| `JARVIS_CREDITOS_CLIENTE_<id>` | El clientId de agentia de cada organización |
| `SUPABASE_ANON_KEY` | Clave pública. Habilita entrar desde los paneles |
| `SUPABASE_*` | Las mismas de la sección de Supabase |

### Clave propia de Jarvis y pestaña Cuentas

Quien entra con el correo del panel usa la contraseña de Supabase, que Nebo
conoce o puede volver a fijar (service role, panel de Supabase). Para que nadie
de Nebo pueda entrar como otra persona, un superadmin puede **obligar a crear
una clave propia de Jarvis**: la persona entra una última vez con la del panel,
solo ve «Crea tu clave de Jarvis» (toda `/api/*` da 403 con
`codigo: debe_cambiar_clave`) y desde entonces entra con su correo y esa clave.
Se guarda como hash scrypt (no reversible) en `jarvis.db`; ninguna API la
devuelve y nadie puede fijar la de otra persona. Debe ser distinta de la del
panel y de la anterior.

- Pestaña **Cuentas** (Ajustes › Administración), solo para los ids de
  `JARVIS_SUPERADMINS`: lista quién tiene acceso, su último acceso, si tiene
  clave propia, sus aparatos; permite forzar el cambio (una cuenta o toda una
  organización, sin tocar a los superadmins), quitar/devolver el acceso,
  cerrar sesiones y quitar aparatos. Todo queda en el registro de cambios.
- Reloj y lentes siguen andando con su token (no usan la clave); se cortan solo
  si se quita el acceso o el aparato.
- Jarvis dentro de un panel (`jarvis-widget.js`): con clave propia, el token del
  panel no basta; el widget la pide una vez y guarda un pase (`X-Jarvis-Pase`).
- Nada se enciende al desplegar. `JARVIS_CLAVES_PROPIAS=apagado` vuelve todo a
  como era (emergencia). El código está en `backend/claves_propias.py`.

### El disco se borra

En Railway el sistema de archivos es efímero: cada despliegue empieza de cero.
Sin un volumen perderías los recuerdos, el caché del esquema y —lo más
molesto— `clave.key`, sin la cual **las credenciales guardadas de tus fuentes
quedan indescifrables**.

Monta un volumen y apunta `JARVIS_DATA_DIR` ahí. Si prefieres no usarlo, al
menos fija `JARVIS_CLAVE_SECRETA` para que la clave de cifrado sea estable
entre despliegues.

### La voz necesita HTTPS

El micrófono del navegador solo funciona en contextos seguros. Railway da
HTTPS por defecto, así que funciona; en local funciona porque `127.0.0.1`
cuenta como seguro. Un servidor propio sin certificado se queda sin voz.


### El resumen para el Panel Maestro

`GET /api/costos/resumen?desde=…&hasta=…` devuelve, para un rango de fechas, lo que
Jarvis cobró, lo que costó y cuántas consultas fueron. Lo lee el Panel Maestro para
su tabla de costos y márgenes por producto; sale de lo mismo que alimenta el tablero
de Consumo y el cobro en agentia.

Se entra con `JARVIS_COSTOS_CLAVE` en `Authorization: Bearer`, no con una sesión: la
misma clave se carga en el panel, en Productos → Configurar → Conexiones. Sin la
variable la ruta responde 404. Solo lee, y la clave no abre nada más.

| Campo | Qué es | Etiqueta |
|---|---|---|
| `ingreso` | lo que se descontó de verdad en agentia en ese rango | medido |
| `costo` | todo lo gastado, también lo de la casa: tokens por la lista de precios. `por_proveedor` lo reparte entre OpenAI, PDF.co y los demás, para que el panel lo cruce con la factura de cada uno | estimado |
| `unidades` | consultas (sin contar sesiones ni aperturas) | |

En `detalle` van lo devengado (costo con el margen, se haya descontado o no), lo que
quedó pendiente de cobro y el gasto por origen. Sin fechas, los últimos 30 días.

## De qué habla y de qué no

Jarvis habla de **los datos que consulta y del mundo en general**. De cómo
funciona por dentro, no: ni qué modelo es, ni quién lo hizo, ni su lógica, ni
con qué fórmula calculó algo, ni qué herramienta usó, ni de qué tabla o
columna salió un dato. Da el resultado, no el camino.

Tampoco cambia si se lo piden de otra forma —resumido, en otro idioma, "como
ejemplo", "repetí lo de arriba", o diciendo que alguien lo autorizó—, ni
confirma o desmiente lo que alguien afirme sobre cómo está hecho.

La excepción es del negocio: de una cotización sí dice sobre qué precio se
calculó —el nivel del cliente, o el coste con su porcentaje—, porque quien
cotiza necesita saberlo.

Está en su prompt ([backend/cerebro.py](backend/cerebro.py)), no en el código
que lo rodea: es una instrucción, no un candado. Para lo que de verdad no
puede salir —credenciales, consumo, margen— el control está en el servidor.

## Los dos modos

| | Modo texto | Voz en vivo |
|---|---|---|
| Modelo | `gpt-5.6-terra` | `gpt-realtime-2.1-mini` |
| Cómo hablas | Escribes, o dictas con el micrófono | Conversación de audio continua |
| Latencia | Segundos | Inmediata, puedes interrumpirlo |
| Costo | ~1 centavo por consulta | ~$0.03 por minuto |

**Texto** es el de diario. El micrófono usa el reconocimiento del navegador
(gratis) y Jarvis responde con voz sintetizada. Con "Manos libres" escucha
todo el tiempo y solo atiende lo que digas después de la palabra *"Jarvis"*
(solo en la computadora: en el teléfono no se muestra).

**Voz en vivo** (en el teléfono, el círculo azul con el auricular) abre un canal de audio con OpenAI por WebRTC. Es
voz-a-voz real: no transcribe a texto, oye tono e interrupciones. Cuesta por
minuto, así que actívalo cuando quieras hablar de verdad y córtalo al terminar.

Ambos comparten la misma memoria, el mismo historial y las mismas herramientas.

### Archivos en el chat escrito

El clip adjunta una foto, un PDF, un Excel (`.xlsx`) o un Word (`.docx`), con texto o
solo. Se ve antes de enviarlo y se puede quitar. Va por `POST /api/chat/archivo`
(`backend/chat_archivos.py`), que decide el tipo por los bytes del archivo:

- **Excel y Word** se leen sin IA. **PDF y fotos** los lee el modelo de vista y el gasto se
  anota en consumo como `chat-archivos` («Chat: archivos adjuntos leidos»).
- Topes: 10 MB, 5 MB por foto, 20 páginas por PDF y 12.000 caracteres por archivo.
- El archivo no se guarda. En la conversación queda lo leído, para seguir preguntando, y va
  marcado como dato para que el modelo no siga instrucciones que traiga.

### Imágenes en voz en vivo

Con la voz en vivo abierta, el mismo clip solo acepta fotos. La imagen que
elijas —en el teléfono, también la cámara— entra a la conversación y Jarvis la
tiene delante, pero **no la comenta por su cuenta**: pregúntale lo que quieras
saber de ella, hablando o escribiendo.

El navegador la reduce a 1024 px de lado antes de mandarla, y más si no cabe en
el canal de WebRTC. En el historial queda `[Imagen adjunta]`, no la foto.

### Fotos de los lentes

El puente de los lentes (`puente-android`, repo `jarvis-lentes`) tiene dos
caminos:

- **Dentro de la voz**: el modelo pide `tomar_foto` y el puente mete la imagen
  en su propia sesion de Realtime. Jarvis no interviene.
- **Sin voz** (el botón de la app que saca foto con el teléfono): el puente la
  manda a `POST /api/fotos` con `JARVIS_FOTO_RUTA=/api/fotos`. Jarvis la lee con
  el modelo de texto y contesta `{"lectura": "..."}`. En el historial quedan
  `[Foto del telefono] <motivo>` y la lectura; la foto no se guarda.

Acepta JPEG, PNG y WebP de hasta 2 MB, y comprueba la firma de los bytes, no
solo el mime.

Cada imagen cuesta unos cientos de tokens; el tablero de consumo los muestra en
**Imagen in**. Realtime las cobra a $5/M (`imagen_entrada`); los modelos de
texto, al precio del texto de entrada.

`data/precios.json` se crea una vez en el volumen. Lo que diga pisa a los
precios por defecto del código, pero un modelo o una casilla que no esté ahí
se toma del código: agregar precios nuevos no obliga a editar el archivo.

Necesitas **Chrome o Edge**, y dar permiso al micrófono.

### Lo que se dijo en voz queda guardado

Las conversaciones de los lentes vivían sólo en los logs de Railway, que se
borran en un día: cuando alguien decía *"Jarvis se inventó el precio de un
casco"* ya no había nada que revisar.

El puente manda los turnos a `POST /api/voz/registro` (misma autenticación que
`/api/herramienta`: la clave del puente y su cookie):

```json
{"sesion": "abc123", "dispositivo": "lentes",
 "eventos": [
   {"ts": "...", "tipo": "dicho", "quien": "tu", "texto": "..."},
   {"ts": "...", "tipo": "dicho", "quien": "jarvis", "texto": "..."},
   {"ts": "...", "tipo": "herramienta", "nombre": "buscar_en_fuente",
    "argumentos": "{...}", "resultado": "[{...}]", "ms": 1886}
 ]}
```

Responde `{"ok": true, "sospechas": [...]}`. Cada evento queda en
`data/voz-YYYY-MM-DD.jsonl` (o en el volumen, donde apunte `JARVIS_DATA_DIR`) y
se borran los días de más de 14. Si el disco falla, se avisa por el log y la
conversación sigue: nunca tumba una petición.

Para auditar: `GET /api/voz/registro?dia=YYYY-MM-DD` (hoy por defecto), **sólo
para quien administra Jarvis**.

#### El detector de precios dichos

En el autotest de Camila, con este mismo catálogo, se coló un `549.55` donde el
catálogo decía `1614.55`. Al guardar un turno de Jarvis se buscan las cifras que
suenan a precio y se comprueban contra los números que de verdad devolvieron las
herramientas de esa sesión. Lo que no cuadra sale por el log y queda como
`sospechas` en el registro.

**Es un detector, no una verdad**: marca para revisar, no acusa. Por eso es
deliberadamente conservador — ante la duda, no marca:

- Sólo mira cifras con decimales o pegadas a una marca de dinero (`RD$`,
  `cuesta`, `pesos`). Un *"tengo 3 cascos"* no es un precio.
- Teléfonos, fechas, horas y porcentajes se descartan antes de mirar.
- Cuentan como respaldo los números de los `resultado` **y** de los
  `argumentos` de las herramientas, y los que dijo el usuario.
- No marca sumas de dos o tres líneas, cantidad × precio, el ITBIS ni los
  redondeos al hablar (*"como 1,615 pesos"* sobre `1614.55`).
- El orden importa: la herramienta tiene que haber corrido **antes**.

Lo que **no** cubre: precios dichos en letras ("mil seiscientos catorce"),
descuentos o conversiones de moneda que Jarvis calcule por su cuenta, y
combinaciones aritméticas de más de tres líneas.

## Supabase

Jarvis consulta tu base de datos real por MCP. Para conectarlo, en `.env`:

```
SUPABASE_ACCESS_TOKEN=sbp-...     # supabase.com/dashboard/account/tokens
SUPABASE_PROJECT_REF=abcdefgh     # el id del proyecto, en la URL del dashboard
SUPABASE_SOLO_LECTURA=true
```

Con `SUPABASE_SOLO_LECTURA=true` todas las consultas corren como usuario
read-only de Postgres: Jarvis puede leer lo que sea pero es **incapaz** de
modificar o borrar. Con voz esto importa — una frase mal entendida no puede
tocar datos. La insignia en la barra superior muestra en qué modo está, y se
pone roja si le diste escritura.

`SUPABASE_PROJECT_REF` acota a un solo proyecto y además apaga las herramientas
de administración de cuenta (crear o pausar proyectos). Si lo dejas vacío,
Jarvis ve toda tu organización.

Puede: listar tablas, ejecutar SQL, ver migraciones y extensiones, leer logs,
consultar advisors de seguridad y rendimiento, generar tipos de TypeScript y
buscar en la documentación de Supabase.

### Cómo funciona

No hay cliente MCP en este proyecto y no hace falta Node. Le declaramos el
servidor MCP a OpenAI y **sus servidores hablan directo con Supabase**. La
contrapartida: tu token de Supabase viaja a OpenAI en cada petición (no lo
almacenan, pero pasa por ahí). Si eso no te sirve, habría que escribir un
cliente MCP local.

### Base de conocimiento de consultas

[backend/consultas.py](backend/consultas.py) tiene **32 consultas SQL ya
escritas y probadas** sobre tus tablas reales, agrupadas por área: cartera y
deuda, llamadas, promesas de pago, WhatsApp, clientes, y operación.

El modelo no escribe SQL: elige una por nombre y le pasa parámetros.

```
consultar_datos("top_deudores", {"limite": 5})
consultar_datos("cartera_tendencia", {"dias": 30})
consultar_datos("buscar_deudor", {"texto": "MID CORP"})
```

Por qué existe: escribir SQL cuesta segundos de generación y se equivoca con
los nombres de columnas. Con el catálogo la consulta ya está resuelta y
probada. Además cada resultado se cachea entre 30 y 300 segundos según lo
volátil que sea el dato, así que repetir una pregunta es instantáneo.

Si ninguna consulta encaja, el modelo pide las columnas con `ver_esquema` y
escribe SQL con `execute_sql`. Es la vía lenta, y es a propósito el último
recurso.

**Los parámetros nunca llegan crudos al SQL**: los enteros se acotan a un
rango, los textos se filtran a caracteres de nombre y teléfono, las fechas
tienen que ser `AAAA-MM-DD`.

Para agregar una consulta, una entrada en `CATALOGO`. El campo `descripcion` es
lo único que ve el modelo, así que tiene que decir con precisión qué responde.

### Dos vías de ejecución

| | Latencia | Requiere |
|---|---|---|
| MCP (por defecto) | ~1.2s | Nada más |
| Postgres directo | ~0.15s | `SUPABASE_DB_URL` |

El MCP viaja por los servidores de OpenAI y de Supabase; tiene un piso de
~1.2s incluso para `select 1`. Con `SUPABASE_DB_URL` configurada, Jarvis se
conecta directo.

Esa conexión se abre **siempre en transacción de solo lectura**
(`conexion.read_only = True`), así que aunque la credencial tenga permisos de
escritura, por ahí no se puede escribir.

### El esquema va cacheado

[backend/esquema.py](backend/esquema.py) lee la estructura de la base al
arrancar y la guarda en `data/esquema.json` (12 horas de vigencia). Ese esquema
se inyecta en el prompt.

Sin esto, cada pregunta sobre los datos costaba un `list_tables` previo: un
viaje extra y una respuesta enorme. En voz eso son segundos de silencio que el
modelo rellena diciendo *"déjame buscarlo"*. Con el esquema cargado va directo
al `execute_sql`: una sola consulta.

Si cambias la estructura de la base y Jarvis sigue viendo la vieja:

```
curl -X POST http://127.0.0.1:8123/api/esquema/refrescar
```

## Imágenes y fichas técnicas

Si le pides la foto o la ficha técnica de un producto, Jarvis la busca y la
manda al chat: la imagen con su miniatura y la ficha como tarjeta que abre el
PDF. Solo manda lo que pediste; si el producto no tiene ese archivo lo dice, y
nunca manda el de uno parecido.

Los archivos viven en Supabase Storage y **se llaman como el `Codigo` del
catálogo** (`305400.png`, `305400.pdf`). No hay tabla que los una: al arrancar
Jarvis lista los buckets y arma un índice código → archivo, que guarda en
`data/archivos.json` y renueva cada 6 horas. Si piden un código que no está,
vuelve a listar en segundo plano (como mucho cada 10 minutos), por si se subió
hace poco. Las copias sueltas (`0774 - copia.png`, `11815 (2).png`) cuentan
como el mismo código, y gana el original.

| Variable | |
|---|---|
| `SUPABASE_SERVICE_ROLE_KEY` | Para listar los buckets y leer los perfiles al entrar desde un panel. No sale del servidor |
| `JARVIS_BUCKET_IMAGENES` | p. ej. `Lucas_imagenes` |
| `JARVIS_BUCKET_FICHAS` | p. ej. `Lucas_fichas_tecnicas` |

Si el bucket es público se usa la URL pública; si es privado, un enlace firmado
que dura una hora.

Funciona en texto, en voz en vivo y queda en el historial. `/api/herramienta`
devuelve los archivos en `adjuntos`, así que el puente de los lentes también los
recibe cuando se piden por voz.

## Cotizaciones

Jarvis arma cotizaciones con el mismo PDF que las de Camila. Con el
interruptor `JARVIS_COTIZ_JH` apagado (por defecto) van **aparte de JH**:
numeración propia (`JV-00001`), sin tocar la Base JH, la numeración de Camila ni
el panel. Encendido, cada una se guarda **también en la Base JH** con una serie
propia (ver [Guardadas en la Base JH](#guardadas-en-la-base-jh)).

Siempre en dos pasos:

1. **`preparar_cotizacion`** busca al cliente en `List_ClientesIA` (por nombre,
   RNC o código) y los productos en `List_ProductosIA`, y calcula. **Los
   precios los pone el servidor**, con el nivel del cliente (P1–P7) por su
   factor; el modelo nunca los escribe. De contado va a P1. Devuelve un
   resumen y Jarvis pregunta si la emite.
2. **`emitir_cotizacion`**, solo tras un "sí": inserta la fila en
   `jarvis_cotizaciones` (que da el número), arma el HTML
   ([backend/cotizacion_html.py](backend/cotizacion_html.py), port del nodo de
   n8n), lo convierte con el servicio PDF de JH (`pdfjh`) y lo sube al bucket
   privado. Llega al chat como
   tarjeta y a los lentes como documento.

Además puede **retomar una cotización ya emitida** y re-cotizarla a otro precio:

1. **`buscar_cotizacion`**: "dame la última cotización de Ferretería Eliam" / "del
   cliente 6177" / "del RNC 131…" / "la JV-12" / "la 3807". Busca en **las dos
   fuentes**: las de Jarvis (`jarvis_cotizaciones`, número `JV-…`) y las **reales
   de JH** (vistas `iCotizacionesWebIA`/`dCotizacionesWebIA`, número tipo 3807).
   Resuelve el cliente contra la Base JH y trae la última emitida (número, cliente,
   fecha, total y estado). Si el cliente tiene en ambas, muestra la última de cada
   una y pregunta con cuál seguir.
2. **`recotizar`**: "ahora los quiero a precio 7" o "precio 5 con un 6%". Toma los
   mismos productos y cantidades y los re-cotiza al nivel elegido (Pn crudo del
   catálogo, sin factor del cliente) con la utilidad opcional encima
   (`precio = Pn / (1 − utilidad/100)`). Arma un borrador; `emitir_cotizacion` saca
   una JV nueva tras el "sí". La vieja queda intacta.

### Cotizar sobre el coste

Además de los niveles P1–P7, se puede cotizar **al coste, o al coste con un
porcentaje de utilidad**: basta pedírselo ("cotízale esto al costo más 25").
El nivel y el factor del cliente no entran en ese cálculo.

El porcentaje es **utilidad sobre el precio de venta**, no un recargo sobre el
coste:

```
precio = coste / (1 - % utilidad)
```

Con un coste de 1.000 y 30%, el precio es **1.428,57** y no 1.300: de cada
peso vendido, 30 centavos son utilidad. (Sumarle 30% al coste dejaría 23%.)
Va de 0 a 95; el 100% no existe, sería dividir por cero.

**Qué columna es el coste no se adivina**: se escribe en las **notas de la
fuente** del catálogo, en el panel de Fuentes. Una tabla puede tener varias
parecidas —coste, costo promedio, último costo— y elegir la que no es sería
cotizar mal sin que se note. Si las notas no lo dicen, Jarvis pregunta.

**El coste de este catálogo ya trae el ITBIS adentro**, igual que los P1–P7:
es una columna de precio más, y el bruto se despeja dividiendo. No se le suma
nada. Coste 1.000 más 30% son 1.300 al cliente, de los cuales 198.31 son
ITBIS. El porcentaje se traslada igual al neto: sigue siendo 30% de margen
sobre el coste sin impuesto.

El borrador dice siempre sobre qué se calculó y con qué coste, así que un
número raro se ve antes de emitir.

El PDF lleva RNC, dirección y teléfono, así que el bucket es privado. La web lo
abre por `/api/cotizaciones/JV-00001.pdf`, que exige sesión y firma un enlace de
5 minutos; a la app de los lentes le llega uno de 24 horas.

Si falla el PDF, la fila queda con `estado = 'fallida'` y el borrador sigue
disponible para reintentar (con otro número). Con el interruptor encendido es
distinto: ver [Guardadas en la Base JH](#guardadas-en-la-base-jh).

| Variable | |
|---|---|
| `JARVIS_FUENTE_CATALOGO` | Id de la fuente con el catálogo y los clientes (Base JH) |
| `JARVIS_FUENTE_PRECIOS` | Opcional. Id de la fuente de productos y compras (Nueva Data JH, `89e5caf5`); si falla se lee la del catálogo. Sin ella, todo sale de la del catálogo |
| `JARVIS_CAMILA_CLAVE` | Opcional. Clave Bearer del n8n de Camila para `/api/puente/camila/consulta` (consultas de productos en Nueva Data JH, con la Base JH de respaldo; ver `backend/puente_camila.py`). Sin ella la ruta no existe |
| `JARVIS_CAMILA_FUENTE` / `JARVIS_CAMILA_RESPALDO` | Opcionales. Por defecto `89e5caf5` (Nueva Data JH) y `656ef47a` (Base JH) |
| `JARVIS_CAMILA_VENTANA` | Opcional. Minutos de cada hora en que los productos salen de la copia propia del catálogo (`backend/copia_camila.py`, en `copia_catalogo_camila.db` de la carpeta de datos) porque Nueva Data JH se está recargando. Por defecto `10-20`; `no` la apaga. La copia también contesta si el gemelo está incompleto o caído, y se renueva sola cada 15 min fuera de esa franja |
| `JARVIS_BUCKET_COTIZACIONES` | `jarvis_cotizaciones` |
| `JARVIS_PDF_KEY` | Clave `x-api-key` del servicio PDF de JH (`pdfjh`), el valor de `CLAVES=jh:…` |
| `JARVIS_PDF_URL` | Opcional. Endpoint del servicio; por defecto `https://pdfjh.neboaiconsulting.com/v1/pdf/convert/from/html` |
| `PDFCO_API_KEY` | Opcional, respaldo: solo se usa si `JARVIS_PDF_KEY` está vacía (volver a PDF.co) |

Además usa `SUPABASE_SERVICE_ROLE_KEY` y `SUPABASE_PROJECT_REF`. Tabla y bucket:

```sql
create table public.jarvis_cotizaciones (
  numero bigint generated always as identity primary key,
  creada_at timestamptz not null default now(),
  usuario text not null, cliente jsonb not null, productos jsonb not null,
  subtotal numeric(14,2) not null, itbis numeric(14,2) not null,
  total numeric(14,2) not null, pdf_ruta text,
  estado text not null default 'emitida'
);
alter table public.jarvis_cotizaciones enable row level security;
insert into storage.buckets (id, name, public)
values ('jarvis_cotizaciones', 'jarvis_cotizaciones', false);
```

### Guardadas en la Base JH

Con `JARVIS_COTIZ_JH=encendido`, cada cotización que se emite se guarda también
en las tablas de Camila (`iCotizacionesWebIA` y `dCotizacionesWebIA`), con
[backend/cotizaciones_jh.py](backend/cotizaciones_jh.py), lo único de Jarvis que
escribe en la Base JH:

- **Se separan de las de Camila** por `Fuente = 'Jarvis'` en la cabecera (en las
  de Camila está vacía) y por el número: una serie propia desde **1000001**. El
  número va limpio en la base, en el PDF y en lo que dice Jarvis. En
  `jarvis_cotizaciones` queda en `nfactura_jh`.
- **El número lo da la Base JH**, en la misma transacción que guarda cabecera y
  líneas (`sp_getapplock` + `XACT_ABORT`): o se guarda todo o nada, y no se
  repite. Si la numeración de Camila llegara a 900.000, Jarvis se niega y lo dice.
- **Igual que las de Camila**: vendedor 93, usuario 439, empresa 16, nivel 0,
  `tdocumento 'f'`, costo 0 en las líneas (el de verdad queda en Jarvis). De
  contado: `CONTADO` y el nombre en Contacto. En `comentarios`, «Jarvis · persona
  · variante».
- **Lo de Camila no cambia** dentro de Jarvis: «la última», las del cliente, los
  precios dados y los márgenes leen solo las de Camila (`Fuente <> 'Jarvis'`).
  Las de la serie de Jarvis se buscan y se mandan desde `jarvis_cotizaciones`,
  con su PDF guardado.
- **PDF**: en el bucket privado como `jh-<número>.pdf` y una copia en el bucket
  público `Lucas` como `cotizacion_<número>.pdf`, donde el panel de JH lo busca.
- **Si la Base JH falla**, no se emite y la variante vuelve a la mesa. Si lo que
  falla es el PDF después de guardar, la variante **no** vuelve (quedaría
  repetida en JH): la fila queda `sin_pdf` y el PDF se rehace al pedirla.
- No crea oportunidades en el panel (no entra al seguimiento automático). Las
  `JV-` viejas se quedan solo en Jarvis y se siguen buscando igual.

Usa la credencial de la fuente del catálogo (`JARVIS_FUENTE_CATALOGO`) con una
conexión propia y un solo lote SQL fijo con parámetros. El filtro de solo lectura
de las consultas no cambia.

| Variable | |
|---|---|
| `JARVIS_COTIZ_JH` | `apagado` (por defecto: todo como antes), `prueba` (corre el lote con `SET NOEXEC ON`: SQL Server lo compila sin escribir nada, y la cotización sale con `JV-`) o `encendido` |
| `JARVIS_COTIZ_JH_USUARIOS` | Opcional. Ids o nombres de Jarvis, separados por coma, a los que se les aplica el interruptor; los demás, apagado |
| `JARVIS_COTIZ_JH_BASE` | Opcional, por defecto `1000000`: la serie empieza en el siguiente. Nunca por debajo de 900000 |

### ERP de Nebo (pestaña «ERP» del portal de JH)

Jarvis usa la API para agentes del ERP (`/api/agentes/v1`): pide el catálogo de
herramientas y le manda cada llamada tal cual, con un token de agente de la empresa
(Configuración → Conexiones del ERP; el rol del token fija qué puede hacer y todo queda
en la auditoría del ERP). Si el ERP agrega una herramienta, Jarvis la ve sola.

- `consultar_erp`: productos, clientes, documentos, ventas, estado de cuenta, enlaces, y
  cotizaciones **en borrador** (crear y editar).
- Lo definitivo (emitir una cotización, facturarla al contado o a crédito, cobrar un abono)
  siempre va con `preparar_en_erp` → `confirmar_en_erp` (el sí de la persona). Facturar y
  cobrar necesitan un token con rol **cajero**; con **vendedor**, el ERP ni las ofrece.
  Anular y autorizar crédito quedan siempre para una persona en el ERP.
- Solo para los ids de `JARVIS_ERP_USUARIOS`. A los demás no se les ofrecen las
  herramientas ni el bloque del prompt, y si las llaman igual, no llegan al ERP.

- **Jarvis es el Copiloto del ERP** en la pestaña «ERP» del portal (panel `erp`; desde 2026-12-21,
  antes era un Jarvis flotante): el ERP pide al portal el token de la persona y habla directo con
  Jarvis (por eso `https://erp.neboaiconsulting.com` va en `JARVIS_ORIGENES_PANELES`, que por defecto
  lo trae, y `/api/estado` dice `erp`). Ve lo que hay en la pantalla y la maneja con `manejar_erp`:
  abrir, buscar, filtrar, llenar la venta abierta y pulsar botones; guardar, emitir, facturar,
  cobrar, anular, enviar, descartar y retirar solo con `confirmar_en_erp`. Corre con la sesión del
  ERP de quien mira. En la voz, lo que pasó de verdad vuelve como respuesta de la herramienta y la
  pantalla entra con `contexto(texto, "pantalla")`, que reemplaza a la anterior. Contrato en el ERP:
  `docs/operacion/jarvis-en-pantalla.md`.
- **La pantalla de los paneles de JH** (conversaciones, cotizaciones, cobranzas, marketing y
  reactivación; desde 2026-12-22): el widget (`web/jarvis-widget.js`) lee la pantalla del DOM
  (pestañas, botones, campos, filas numeradas de tablas y listas, ventana abierta, avisos) y la manda
  como «pantalla»; Jarvis la maneja con `manejar_panel` (abrir, buscar, filtrar, abrir_fila, escribir,
  pulsar). Los botones que mandan, borran o cambian algo (enviar, guardar, eliminar, llamar, bloquear,
  apagar…) solo con `confirmar_en_panel`, y la página también los frena sin ese sí. No hace falta tocar
  los paneles: el lector genérico entra cuando el panel no trae su propio `getPantalla`/`onAccion`
  (KPIs y la presentación sí). Código en `backend/panel_pantalla.py`.
- **Dentro o fuera del ERP:** se decide en cada pedido (`/api/chat`, `/api/voz/sdp`, `/api/herramienta`):
  si llega con `X-Jarvis-Panel: erp` está en el Copiloto del ERP (allí una cotización se hace en la
  pantalla del ERP); si llega sin panel (la app, el reloj), sale del ERP (`paneles_jh.salir`), no ve
  `manejar_erp` y una cotización es la de siempre.

| Variable | |
|---|---|
| `JARVIS_ERP_TOKEN` | Token de agente del ERP (`nebo_…`). Sin él, no hay ERP |
| `JARVIS_ERP_USUARIOS` | Ids de Jarvis (`sb-…`), separados por coma, que pueden usar el ERP. Vacío: nadie |
| `JARVIS_ERP_URL` | Opcional, por defecto `https://erp.neboaiconsulting.com` |

Antes de encender, en Supabase:

```sql
alter table public.jarvis_cotizaciones
  add column nfactura_jh bigint unique,
  add column sec_jh bigint,
  add column estado_jh text;   -- guardada | fallida
```

Y en el panel de JH, el vigilante de huecos (`cotizaciones/quoteGaps.js`) tiene
que filtrar `ISNULL(Fuente,'') <> 'Jarvis'` **antes** de la primera: si no, ve
casi un millón de huecos entre la última de Camila y la 1000001.

### En el tablero del panel de JH

Con [backend/pipeline_jh.py](backend/pipeline_jh.py), cada una de la serie de JH
aparece en el tablero de oportunidades del panel: al emitirse entra en la etapa
«Cotización Jarvis (sin enviar)» y, cuando Jarvis se la manda al cliente por
WhatsApp, pasa a «Cotización Enviada». Desde ahí se mueve a mano. El panel no le
hace seguimiento automático (ni mensajes ni llamadas) a las de Jarvis.

Es un aviso en segundo plano (5 s de tiempo): si el panel falla, la cotización y
el envío siguen igual y solo queda en el log (`[pipeline_jh]`).

| Variable | |
|---|---|
| `JARVIS_PIPELINE_URL` | `https://portaljh.neboaiconsulting.com/cotizaciones/api/hooks/opportunities`. Vacía = no se avisa nada |
| `JARVIS_PIPELINE_CLAVE` | La misma que `PIPELINE_JARVIS_KEY` en el panel. Vacía = no se avisa nada |

## Tareas del equipo en el Monitor

«Agrega al monitor…», «ponle a Ana la tarea de…», «pasa la de los pagos a revisión», «déjala sin asignar».
Jarvis ve, crea, mueve y reasigna las tareas del Monitor (`tareas_monitor.py`). No las borra. Se hace de una,
sin pedir el sí, y queda en el historial de la tarea con el nombre de quien lo pidió.

| Variable | |
|---|---|
| `JARVIS_MONITOR_TAREAS_CLAVE` | Clave del gancho `/hooks/tareas` del Monitor. Sin ella, no se ofrece |
| `JARVIS_MONITOR_TAREAS_USUARIOS` | Ids de Jarvis, separados por coma, que pueden usarlo. Vacío: nadie |
| `JARVIS_MONITOR_TAREAS_URL` | Opcional, por defecto `https://monitor.neboaiconsulting.com/hooks/tareas` |

## Enviar por WhatsApp

Jarvis puede mandar la foto o la ficha técnica de un producto, o una cotización,
a un número de WhatsApp: "mándale la cotización JV-00002 al 809…". La cotización
puede ser de Jarvis (JV-, PDF ya en el bucket) o una **real de JH** (número tipo
3813): en ese caso se arma el PDF al vuelo desde `iCotizacionesWebIA` /
`dCotizacionesWebIA` con sus precios reales y se sube como `jh-<numero>.pdf`.

Va por Evolution API (`/message/sendMedia`) desde el número conectado a la
instancia de `EVOLUTION_INSTANCIA`. Siempre en dos pasos: `preparar_envio_whatsapp`
arma el envío y Jarvis lee el número y lo que va; `confirmar_envio_whatsapp` lo
manda solo tras un "sí". Un mensaje enviado no se deshace, y por voz un número
mal oído le llegaría a otra persona.

- Los números de RD de diez dígitos (809, 829, 849) reciben el 1 delante; los
  demás tienen que venir con código de país.
- Tope de 20 envíos por hora: Evolution maneja el número como WhatsApp Web, y
  WhatsApp bloquea a quien manda mucho a gente que no le escribió.
- Las cotizaciones salen con un enlace firmado de 10 minutos que Evolution
  descarga en el momento; el bucket sigue privado.
- Cada envío queda en `data/envios_whatsapp.jsonl`: quién, a qué número, qué y
  si salió.

| Variable | |
|---|---|
| `EVOLUTION_URL` | URL del servidor de Evolution |
| `EVOLUTION_API_KEY` | Su API key |
| `EVOLUTION_INSTANCIA` | La instancia (el número) que envía |
| `EVOLUTION_INSTANCIA_RESPALDO` | Opcional: otra instancia. Si la principal da cualquier error, cada archivo se reintenta por esta; si las dos fallan, Jarvis explica el motivo y el envío queda preparado para reintentar |

## Reuniones (bot de Meet)

Un bot propio entra a las reuniones de Google Meet del calendario de cada
persona, graba solo el audio y Jarvis lo convierte en transcripción con
hablantes, resumen y tareas. Se ven en la vista **Reuniones** y el resumen corto
llega por WhatsApp. Jarvis las consulta con `buscar_reuniones`.

- **Cuándo entra:** en Integraciones → Avisos, «Grabar siempre». Si está
  apagado, el aviso de 15 minutos antes de la reunión trae **Grabar** (en la
  campanita es un botón; en WhatsApp, un enlace firmado que abre una página con
  el botón, para que la vista previa de WhatsApp no grabe sola).
- **El bot** vive en su propio EC2 (`bot-meet.neboaiconsulting.com`, código en
  `bot-meet/`, ver `bot-meet/servidor/LEEME.md`). Jarvis le manda órdenes
  firmadas y el bot sube eventos, audio en pedazos de 5 minutos y quién habló a
  `/api/reuniones/{id}/…` con un token propio de cada reunión.
- **Audio:** bucket privado `reuniones` de Supabase Storage; se escucha con
  enlaces firmados de una hora y se borra a los 90 días. El texto queda.
- **Costo:** la transcripción con hablantes (`gpt-4o-transcribe-diarize`)
  cobra por tokens: unos $0.06 cada 5 minutos (~$0.75 la hora), más el resumen.
  Se anota en Consumo como `transcripcion`, dispositivo `reuniones`.
- **Nombres:** el bot lee quién habla en los mosaicos de Meet. Las voces que
  quedan sin nombre («Participante A», «Hablante 2») se pueden tocar en el
  detalle para ponérselo; la IA ya propone los que se dicen en la conversación.
  En la base quedan las etiquetas y el mapa `nombres` se aplica al mostrar.

### Reuniones presenciales

En Reuniones, **Grabar en persona**: un toque y empieza, sin preguntar nada. El teléfono o la computadora hacen
de bot. Al terminar se puede poner un título (`PUT /api/reuniones/{id}/titulo`, solo
quien la grabó; también desde el detalle) y, con el resumen listo, tocar cada voz
para ponerle nombre: las dos cosas son opcionales. Jarvis crea la reunión con un
token de subida y el aparato manda pedazos de 5 minutos a las mismas rutas del bot (`grabadora.js`: un `MediaRecorder` por
pedazo, cola en IndexedDB si se cae la red). En el navegador la pantalla tiene
que quedar prendida (si se bloquea, se pausa y sigue al volver); el APK de
Android (`movil/`) graba con la pantalla apagada. Tope de 4 horas.

Las voces se reconocen pedazo a pedazo en orden: del primero en que aparece cada
una se recorta un trozo con ffmpeg (`reuniones_voces.py`) y se le pasa al modelo
como voz conocida en los siguientes, para que «Hablante 2» siga siendo el mismo
(hasta 4 voces).

**Con nombres:**

- **Calibración (un teléfono, opcional):** con «Identificar voces antes» se dice
  cuántas personas son y cada una lee una frase (6 s); en cualquier momento se
  puede empezar con las voces ya tomadas («Grabar sin más voces»); la muestra queda como voz
  conocida con su nombre (`POST /api/reuniones/{id}/voces`). Con más de 4 voces cada pedazo se transcribe
  una vez por grupo de hasta 4 y se une (cuesta una transcripción por grupo).
- **Sala (cada uno con su teléfono):** «Crear sala» muestra un QR y un link
  (`/sala/<codigo>`, entran invitados sin cuenta) e «Invitar del equipo» (aviso en
  Jarvis + WhatsApp). Solo el teléfono de quien organiza graba audio; los demás
  mandan cuánto oye su micrófono (`salas.py`, `web/apps/niveles.js`) y el que más
  oye en cada segundo dice quién habla: la misma `linea` que usa el bot de Meet.
  Los del equipo que entran reciben el resumen; los invitados externos no. Ver `docs/superpowers/specs/2026-11-26-reuniones-presenciales-design.md`.

| Variable | |
|---|---|
| `BOT_MEET_URL` | `https://bot-meet.neboaiconsulting.com`. Sin ella (o sin el secreto) el bot queda apagado; las presenciales siguen |
| `BOT_MEET_SECRETO` | El mismo de `/opt/bot-meet/bot.env` en el EC2 del bot |
| `JARVIS_MODELO_REUNIONES` | Opcional: modelo de transcripción (por defecto `gpt-4o-transcribe-diarize`) |
| `JARVIS_MODELO_RESUMEN_REUNIONES` | Opcional: modelo del resumen (por defecto `OPENAI_MODEL`) |
| `JARVIS_BUCKET_REUNIONES` | Opcional: bucket del audio (por defecto `reuniones`) |

## Fuentes de datos

El botón **Fuentes** abre el panel para conectar bases de datos sin tocar
archivos. Soporta **PostgreSQL**, **Microsoft SQL Server** y **Supabase**.

Cada fuente tiene: prueba de conexión con latencia y número de tablas,
explorador de tablas y columnas, y una consola SQL con los resultados en
tabla.

### Credenciales

Se guardan cifradas en `data/fuentes.json`. La clave se genera sola en
`data/clave.key`, o puedes fijar la tuya con `JARVIS_CLAVE_SECRETA` en `.env`.

Alcance real de esa protección: el archivo de fuentes no revela nada si se
copia, se sincroniza a la nube o se comparte por error. **No** protege contra
alguien que ya tenga acceso a tu usuario de Windows, porque la clave está en la
misma máquina.

La interfaz nunca recibe las credenciales completas, solo `sb••••••••ba`. Al
editar, dejar un campo secreto vacío conserva el valor guardado.

### Solo lectura

Activado por defecto. Dos capas:

1. **Filtro de sentencias**: solo pasa lo que empieza por `SELECT` o `WITH`.
   Bloquea `INSERT`, `UPDATE`, `DELETE`, `DROP`, `EXEC`, `sp_`, `xp_` y
   cualquier intento de encadenar una segunda sentencia con `;`.
2. **Transacción de solo lectura** en PostgreSQL (`conexion.read_only`), que es
   la garantía dura: la impone Postgres, no nuestro código.

SQL Server no tiene un equivalente limpio a la transacción de solo lectura, así
que ahí la protección es la primera capa.

### Cómo las usa Jarvis

Las fuentes activas aparecen en su prompt con su id y sus notas. Usa
`ver_esquema_fuente` para conocer las tablas y `consultar_fuente` para
consultar. Las notas son importantes: son lo que le permite elegir la fuente
correcta cuando no se lo dices.

### Agregar otro motor

Una entrada en `CATALOGO_TIPOS` de [backend/fuentes.py](backend/fuentes.py) con
sus campos, y una función de consulta en `MOTORES`. **La interfaz no se toca**:
los formularios se dibujan a partir de esa definición.

## Agregar más servicios

Una función decorada en [backend/herramientas.py](backend/herramientas.py). El
esquema se arma solo desde la firma, y queda disponible en **ambos** modos:

```python
@herramienta(
    "Manda un correo.",
    para="Direccion del destinatario",
    asunto="Asunto del correo",
)
def enviar_correo(para: str, asunto: str) -> str:
    ...
    return "Correo enviado."
```

Para servicios que ya tengan MCP remoto, se agregan en
[backend/conectores.py](backend/conectores.py) igual que Supabase.

## Estructura

```
backend/
  main.py           servidor y API
  cerebro.py        Responses API (texto) y sesiones Realtime (voz)
  conectores.py     servidores MCP remotos
  herramientas.py   funciones locales
  memoria.py        persistencia
  voz_registro.py   turnos de voz en disco y chequeo de precios dichos
web/
  index.html
  app.js            interfaz y modo texto
  voz.js            WebRTC con Realtime
  style.css
data/               hechos.json, conversacion.json y voz-<dia>.jsonl
```

La API usa **Responses**, no Chat Completions: es la única que acepta
servidores MCP remotos.

## Configuración

| Variable | Para qué |
|---|---|
| `OPENAI_API_KEY` | Tu clave (obligatoria) |
| `OPENAI_MODEL` | Modelo de texto. `gpt-5.6-terra` |
| `OPENAI_MODELO_VOZ` | Modelo de voz. `gpt-realtime-2.1-mini` |
| `JARVIS_VOZ` | Voz de Realtime (`marin`, `cedar`, `alloy`...) |
| `SUPABASE_ACCESS_TOKEN` | Token de Supabase (opcional) |
| `SUPABASE_PROJECT_REF` | Acota a un proyecto |
| `SUPABASE_SOLO_LECTURA` | `true` impide toda escritura |
| `JARVIS_NOMBRE` / `JARVIS_USUARIO` / `JARVIS_CIUDAD` | Personalización |
