"""Conexion SQLite compartida para cuentas, organizaciones y dispositivos.

Todo lo demas en el proyecto vive en JSON plano bajo data/ (fuentes.json,
esquema.json...), pero aqui hay relaciones reales -organizacion -> usuarios ->
dispositivos- y una restriccion real (email unico), asi que conviene una base
de datos de verdad en vez de otro catalogo plano. sqlite3 es de la libreria
estandar: no agrega dependencias.
"""

import sqlite3
import threading
from contextlib import contextmanager

from . import rutas

# Bases a las que ya se les aplico el esquema en este proceso. Sin esto, cada
# conexion volvia a correr el script entero: son ocho sentencias por cada
# respuesta anotada, y se notaba.
_preparadas: set[str] = set()
_candado = threading.Lock()


_ESQUEMA = """
    CREATE TABLE IF NOT EXISTS organizaciones (
        id TEXT PRIMARY KEY,
        nombre TEXT NOT NULL,
        creada TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS usuarios (
        id TEXT PRIMARY KEY,
        organizacion_id TEXT NOT NULL REFERENCES organizaciones(id),
        nombre TEXT NOT NULL,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        es_admin_org INTEGER NOT NULL DEFAULT 0,
        creado TEXT NOT NULL
    );

    -- usuario_id no lleva llave foranea: el dueno de un dispositivo puede ser
    -- una cuenta de organizacion (tabla usuarios) o una persona de
    -- JARVIS_PASSWORD_<NOMBRE> / un panel de Supabase, que no viven aqui.
    CREATE TABLE IF NOT EXISTS dispositivos (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        nombre TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        creado TEXT NOT NULL,
        ultimo_uso TEXT
    );

    -- Cuando se vinculo y desvinculo cada aparato (dispositivos.py, 2026-12-17): para saber que
    -- paso si un reloj aparece desvinculado. origen: 'aparato' (desde el propio reloj o lentes),
    -- 'app' (Integraciones, en el telefono o la web) o 'cuentas' (un superadmin).
    CREATE TABLE IF NOT EXISTS dispositivos_historial (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario_id TEXT NOT NULL,
        dispositivo_id TEXT NOT NULL,
        nombre TEXT NOT NULL,
        tipo TEXT NOT NULL,
        accion TEXT NOT NULL,
        origen TEXT NOT NULL,
        actor TEXT,
        cuando TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_dispositivos_historial ON dispositivos_historial (usuario_id, cuando);

    CREATE TABLE IF NOT EXISTS codigos_vinculo (
        codigo TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        expira TEXT NOT NULL
    );

    -- El gasto, que antes vivia en consumo.jsonl. Aqui porque de esto sale la
    -- factura: un archivo plano en un disco efimero no es base para cobrar.
    CREATE TABLE IF NOT EXISTS consumo (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cuando TEXT NOT NULL,
        modo TEXT NOT NULL,
        modelo TEXT NOT NULL,
        usuario_id TEXT,
        organizacion_id TEXT,
        dispositivo TEXT,
        entrada_texto INTEGER NOT NULL DEFAULT 0,
        entrada_audio INTEGER NOT NULL DEFAULT 0,
        entrada_imagen INTEGER NOT NULL DEFAULT 0,
        cache_texto INTEGER NOT NULL DEFAULT 0,
        cache_audio INTEGER NOT NULL DEFAULT 0,
        cache_imagen INTEGER NOT NULL DEFAULT 0,
        salida_texto INTEGER NOT NULL DEFAULT 0,
        salida_audio INTEGER NOT NULL DEFAULT 0,
        tokens INTEGER NOT NULL DEFAULT 0,
        segundos REAL,
        costo REAL NOT NULL DEFAULT 0
    );

    CREATE INDEX IF NOT EXISTS idx_consumo_organizacion
        ON consumo (organizacion_id, cuando);

    -- Cobro en agentia (creditos.py). Hasta donde ya se miro el consumo, lo
    -- que cada persona debe y todavia no llega a un centavo, y cada envio con
    -- su referencia: se anota antes de mandarlo, asi un reintento no cobra
    -- dos veces.
    CREATE TABLE IF NOT EXISTS creditos_estado (
        clave TEXT PRIMARY KEY,
        valor TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS creditos_pendientes (
        organizacion_id TEXT NOT NULL,
        usuario_id TEXT NOT NULL,
        pendiente REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (organizacion_id, usuario_id)
    );

    CREATE TABLE IF NOT EXISTS creditos_envios (
        referencia TEXT PRIMARY KEY,
        cliente_id INTEGER NOT NULL,
        organizacion_id TEXT NOT NULL,
        usuario_id TEXT NOT NULL,
        monto REAL NOT NULL,
        nota TEXT,
        creado TEXT NOT NULL,
        enviado TEXT,
        ultimo_error TEXT
    );

    -- El asistente de cada organizacion: su nombre y su foto. Sin fila, o con
    -- nombre NULL, se usa JARVIS_NOMBRE. Ver asistente.py.
    CREATE TABLE IF NOT EXISTS asistentes (
        organizacion_id TEXT PRIMARY KEY REFERENCES organizaciones(id) ON DELETE CASCADE,
        nombre TEXT,
        foto TEXT,
        actualizado TEXT NOT NULL
    );

    -- Los tres videos del avatar. `archivo` es el que se muestra; `trabajo_*`
    -- el que se esta generando en Higgsfield (el viejo sigue a la vista hasta
    -- que el nuevo termina bien).
    CREATE TABLE IF NOT EXISTS asistente_videos (
        organizacion_id TEXT NOT NULL REFERENCES organizaciones(id) ON DELETE CASCADE,
        estado TEXT NOT NULL CHECK (estado IN ('reposo', 'escuchando', 'hablando')),
        archivo TEXT,
        trabajo_id TEXT,
        trabajo_estado TEXT CHECK (trabajo_estado IN ('generando', 'listo', 'error')),
        trabajo_desde TEXT,
        error TEXT,
        actualizado TEXT NOT NULL,
        PRIMARY KEY (organizacion_id, estado)
    );

    -- Accesos directos: preguntas frecuentes con su consulta lista, por fuente.
    -- fuente_id apunta a fuentes.json (no a una tabla). Ver accesos.py.
    CREATE TABLE IF NOT EXISTS accesos_directos (
        id TEXT PRIMARY KEY,
        fuente_id TEXT NOT NULL,
        pregunta TEXT NOT NULL,
        descripcion TEXT NOT NULL,
        sql TEXT NOT NULL,
        parametros TEXT NOT NULL,
        activo INTEGER NOT NULL DEFAULT 1,
        ultimo_error TEXT,
        creado TEXT NOT NULL,
        actualizado TEXT NOT NULL
    );

    -- La mesa de cotizaciones de cada persona (original + variantes sin
    -- emitir), en JSON. Aqui y no en memoria: cada despliegue reinicia Jarvis
    -- y se perdia lo que alguien estaba armando. Ver mesa.py.
    CREATE TABLE IF NOT EXISTS mesas_cotizacion (
        usuario_id TEXT PRIMARY KEY,
        datos TEXT NOT NULL,
        actualizado REAL NOT NULL
    );

    -- Apps que cada persona conecta (hoy solo Gmail). `token` es el refresh
    -- token cifrado con secretos.cifrar; `cursor`, el ultimo historyId de Gmail
    -- ya revisado. Ver integraciones.py.
    CREATE TABLE IF NOT EXISTS integraciones (
        usuario_id TEXT NOT NULL,
        app TEXT NOT NULL,
        cuenta TEXT,
        token TEXT,
        cursor TEXT,
        estado TEXT NOT NULL CHECK (estado IN ('conectado', 'desconectado')),
        error TEXT,
        conectado TEXT NOT NULL,
        PRIMARY KEY (usuario_id, app)
    );

    -- Que correos le importan a cada persona (texto libre para la IA). Ver avisos.py.
    -- whatsapp: ya no se usa (los avisos llegan solo por la app desde 2026-12-30).
    CREATE TABLE IF NOT EXISTS reglas_aviso (
        usuario_id TEXT PRIMARY KEY,
        reglas TEXT NOT NULL DEFAULT '',
        whatsapp TEXT,
        activo INTEGER NOT NULL DEFAULT 1
    );

    -- Los avisos de la campanita. UNIQUE evita avisar dos veces del mismo correo.
    CREATE TABLE IF NOT EXISTS avisos (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        app TEXT NOT NULL,
        ref TEXT NOT NULL,
        hilo TEXT,
        remitente TEXT,
        asunto TEXT,
        resumen TEXT,
        tipo TEXT NOT NULL DEFAULT 'correo',
        creado TEXT NOT NULL,
        visto INTEGER NOT NULL DEFAULT 0,
        whatsapp TEXT NOT NULL DEFAULT 'no_aplica',
        enviado TEXT,
        intentos INTEGER NOT NULL DEFAULT 0,
        UNIQUE (usuario_id, app, ref)
    );

    CREATE INDEX IF NOT EXISTS idx_avisos_usuario ON avisos (usuario_id, visto, creado);

    -- Una sola notificacion por varios avisos que llegaron juntos (avisos_juntos.py). Los suyos llevan su id
    -- en avisos.resumen_id; orden: sus ids, como se cuentan (JSON).
    CREATE TABLE IF NOT EXISTS avisos_resumenes (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        texto TEXT NOT NULL,
        orden TEXT NOT NULL,
        creado TEXT NOT NULL,
        visto INTEGER NOT NULL DEFAULT 0
    );

    CREATE INDEX IF NOT EXISTS idx_avisos_resumenes_usuario ON avisos_resumenes (usuario_id, visto, creado);

    -- Correos importantes que piden algo: a su hora se mira si alguien contesto (avisos_seguimiento.py).
    -- Uno por hilo: el correo nuevo reemplaza al anterior.
    CREATE TABLE IF NOT EXISTS avisos_seguimiento (
        usuario_id TEXT NOT NULL,
        app TEXT NOT NULL,
        hilo TEXT NOT NULL,
        ref TEXT NOT NULL,
        desde TEXT NOT NULL,
        revisar_en TEXT NOT NULL,
        estado TEXT NOT NULL DEFAULT 'pendiente',
        intentos INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (usuario_id, app, hilo)
    );

    -- Correos que el revisor ya resolvio (o lleva intentando), para no volver
    -- a pagar la IA por el mismo correo si el cursor no avanzo.
    CREATE TABLE IF NOT EXISTS correos_vistos (
        usuario_id TEXT NOT NULL,
        ref TEXT NOT NULL,
        intentos INTEGER NOT NULL DEFAULT 0,
        resuelto INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (usuario_id, ref)
    );

    -- Leido / no leido de cada correo, por persona, dentro de Jarvis (correos_leidos.py).
    -- Solo lo que la persona marco (o abrio) en Jarvis; lo demas sale del proveedor.
    -- `mensaje` es el id del correo; en Outlook por Zernio (sin ids de correo en la
    -- lista) es el del hilo. `marcado` en milisegundos. Se borra lo de mas de 120 dias.
    CREATE TABLE IF NOT EXISTS correos_leidos (
        usuario_id TEXT NOT NULL,
        buzon TEXT NOT NULL,
        mensaje TEXT NOT NULL,
        hilo TEXT NOT NULL,
        leido INTEGER NOT NULL,
        marcado INTEGER NOT NULL,
        PRIMARY KEY (usuario_id, buzon, mensaje)
    );

    CREATE INDEX IF NOT EXISTS idx_correos_leidos_hilo ON correos_leidos (usuario_id, buzon, hilo);
    CREATE INDEX IF NOT EXISTS idx_correos_leidos_marcado ON correos_leidos (marcado);

    -- WhatsApp por Zernio (ver whatsapp_chats.py). El perfil de Zernio de cada
    -- persona (uno por numero, lo exige Zernio) y la cuenta conectada en el.
    CREATE TABLE IF NOT EXISTS zernio_cuentas (
        usuario_id TEXT PRIMARY KEY,
        perfil_id TEXT NOT NULL,
        cuenta_id TEXT,
        actualizado TEXT NOT NULL
    );

    CREATE UNIQUE INDEX IF NOT EXISTS idx_zernio_cuenta ON zernio_cuentas (cuenta_id);

    -- Eventos de webhook ya procesados: Zernio entrega "al menos una vez".
    CREATE TABLE IF NOT EXISTS zernio_eventos (
        id TEXT PRIMARY KEY,
        recibido TEXT NOT NULL
    );

    -- Mensajes entrantes esperando a que su chat se calme para clasificarlos.
    -- Se borran al clasificarlos: Jarvis no guarda copia de los chats.
    CREATE TABLE IF NOT EXISTS whatsapp_pendientes (
        usuario_id TEXT NOT NULL,
        conversacion TEXT NOT NULL,
        mensaje_id TEXT NOT NULL,
        remitente TEXT,
        telefono TEXT,
        texto TEXT,
        recibido TEXT NOT NULL,
        PRIMARY KEY (usuario_id, mensaje_id)
    );

    -- Archivos de los chats de WhatsApp leidos por Jarvis (whatsapp_medios.py): la
    -- transcripcion de una nota de voz, lo que se ve en una foto, de que trata un PDF.
    -- Se leen una sola vez (estado 'leyendo' reclama la lectura) y se borran a los 30 dias.
    -- costo: lo que costo leerlo (en dolares, sin margen); el registro completo esta en consumo.
    CREATE TABLE IF NOT EXISTS whatsapp_medios (
        usuario_id TEXT NOT NULL,
        mensaje_id TEXT NOT NULL,
        tipo TEXT,
        mime TEXT,
        nombre TEXT,
        segundos INTEGER,
        tamano INTEGER,
        estado TEXT NOT NULL DEFAULT 'pendiente',
        texto TEXT,
        motivo TEXT,
        intentos INTEGER NOT NULL DEFAULT 0,
        costo REAL NOT NULL DEFAULT 0,
        creado TEXT NOT NULL,
        actualizado TEXT NOT NULL,
        PRIMARY KEY (usuario_id, mensaje_id)
    );

    -- Nombre que cada contacto se puso en su WhatsApp (pushName) y numero, por chat, para los
    -- chats que Evolution deja sin ellos. NULL = ya se miro y no habia (whatsapp_nombres.py).
    CREATE TABLE IF NOT EXISTS whatsapp_nombres (
        instancia TEXT NOT NULL,
        jid TEXT NOT NULL,
        nombre TEXT,
        probado REAL NOT NULL,
        telefono TEXT,
        PRIMARY KEY (instancia, jid)
    );

    -- Entregado / leido de lo que cada persona mando, para la lista de chats (whatsapp_lista.py).
    CREATE TABLE IF NOT EXISTS whatsapp_marcas (
        usuario_id TEXT NOT NULL,
        mensaje_id TEXT NOT NULL,
        estado TEXT NOT NULL,
        cuando REAL NOT NULL,
        PRIMARY KEY (usuario_id, mensaje_id)
    );

    -- La agenda del telefono de cada persona (la manda la app de Android): el nombre con
    -- que ella guardo cada numero. Va por encima del que se puso el contacto (whatsapp_agenda.py).
    CREATE TABLE IF NOT EXISTS whatsapp_agenda (
        usuario_id TEXT NOT NULL,
        numero TEXT NOT NULL,
        nombre TEXT NOT NULL,
        actualizado REAL NOT NULL,
        PRIMARY KEY (usuario_id, numero)
    );

    -- Nombres puestos a mano en la app de WhatsApp (boton del lapiz): ganan sobre la agenda
    -- y sobre el que se puso el contacto. clave = numero con codigo de pais, o el jid si el
    -- chat no tiene numero. No se tocan al sincronizar ni al borrar la agenda.
    CREATE TABLE IF NOT EXISTS whatsapp_renombres (
        usuario_id TEXT NOT NULL,
        clave TEXT NOT NULL,
        nombre TEXT NOT NULL,
        actualizado REAL NOT NULL,
        PRIMARY KEY (usuario_id, clave)
    );

    -- WhatsApp por Evolution (ver evolution_wa.py): la instancia de cada persona
    -- y el secreto que lleva su webhook (?clave=), que dice de quien es cada evento.
    CREATE TABLE IF NOT EXISTS evolution_instancias (
        usuario_id TEXT PRIMARY KEY,
        instancia TEXT NOT NULL UNIQUE,
        clave TEXT NOT NULL UNIQUE,
        numero TEXT,
        actualizado TEXT NOT NULL
    );

    -- Outlook por Zernio (ver outlook.py): la cuenta de Microsoft de cada
    -- persona, en el mismo perfil de Zernio que su WhatsApp. El accountId va en
    -- claro: sin la clave de Zernio no sirve, y hace falta para saber de quien
    -- es un webhook.
    CREATE TABLE IF NOT EXISTS outlook_cuentas (
        usuario_id TEXT PRIMARY KEY,
        cuenta_id TEXT NOT NULL UNIQUE,
        actualizado TEXT NOT NULL
    );

    -- Outlook con la app propia de Microsoft: el id de hilo de Graph es largo
    -- (~130 caracteres); al modelo y a los avisos se les da uno corto.
    CREATE TABLE IF NOT EXISTS outlook_hilos (
        usuario_id TEXT NOT NULL,
        corto TEXT NOT NULL,
        conversacion TEXT NOT NULL,
        PRIMARY KEY (usuario_id, corto)
    );

    -- Quien dio permiso al calendario de Google al conectar Gmail (la casilla
    -- es opcional). Ver google_calendario.py.
    CREATE TABLE IF NOT EXISTS google_calendario (
        usuario_id TEXT PRIMARY KEY,
        concedido TEXT NOT NULL
    );

    -- Horario laboral para los huecos libres (ver calendario.py). Sin fila =
    -- lunes a viernes de 8 a 6 en Santo Domingo. dias: 1 = lunes ... 7 = domingo.
    CREATE TABLE IF NOT EXISTS horario_laboral (
        usuario_id TEXT PRIMARY KEY,
        inicio TEXT NOT NULL,
        fin TEXT NOT NULL,
        dias TEXT NOT NULL,
        zona TEXT NOT NULL
    );

    -- Reuniones de Meet que graba el bot (docs/superpowers/specs/2026-11-24-bot-grabacion-meet-design.md).
    CREATE TABLE IF NOT EXISTS reuniones (
        id TEXT PRIMARY KEY,
        clave TEXT NOT NULL UNIQUE,
        meet_url TEXT NOT NULL,
        titulo TEXT NOT NULL,
        inicio TEXT NOT NULL,
        fin TEXT NOT NULL,
        estado TEXT NOT NULL,
        motivo TEXT,
        token_hash TEXT,
        linea TEXT,
        transcripcion TEXT,
        resumen TEXT,
        puntos TEXT,
        tareas TEXT,
        duracion_s INTEGER,
        terminada TEXT,
        incompleta INTEGER NOT NULL DEFAULT 0,
        audio_borrado INTEGER NOT NULL DEFAULT 0,
        creada TEXT NOT NULL,
        grabando_desde TEXT,
        tipo TEXT,
        nombres TEXT,
        sala TEXT
    );

    CREATE TABLE IF NOT EXISTS reunion_interesados (
        reunion_id TEXT NOT NULL REFERENCES reuniones (id) ON DELETE CASCADE,
        usuario_id TEXT NOT NULL,
        quiere INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (reunion_id, usuario_id)
    );

    CREATE TABLE IF NOT EXISTS reunion_pedazos (
        reunion_id TEXT NOT NULL REFERENCES reuniones (id) ON DELETE CASCADE,
        n INTEGER NOT NULL,
        estado TEXT NOT NULL,
        intentos INTEGER NOT NULL DEFAULT 0,
        segmentos TEXT,
        formato TEXT,
        inicio_s INTEGER,
        PRIMARY KEY (reunion_id, n)
    );

    -- Sala de una presencial (salas.py): quién entró con su teléfono y cuánto oyó
    -- su micrófono en cada segundo (para saber quién habla). Los niveles se borran
    -- al cerrar la reunión.
    CREATE TABLE IF NOT EXISTS reunion_participantes (
        id TEXT PRIMARY KEY,
        reunion_id TEXT NOT NULL REFERENCES reuniones (id) ON DELETE CASCADE,
        nombre TEXT NOT NULL,
        usuario_id TEXT,
        token_hash TEXT NOT NULL,
        unido TEXT NOT NULL,
        visto TEXT
    );

    CREATE TABLE IF NOT EXISTS reunion_niveles (
        reunion_id TEXT NOT NULL,
        participante_id TEXT NOT NULL,
        segundo INTEGER NOT NULL,
        nivel REAL NOT NULL,
        PRIMARY KEY (reunion_id, participante_id, segundo)
    );

    -- Tareas de una reunión que cada persona ya mandó a su Google Tasks (google_tareas.py),
    -- para que el botón no las duplique. indice = posición en reuniones.tareas.
    CREATE TABLE IF NOT EXISTS reunion_tareas_google (
        reunion_id TEXT NOT NULL REFERENCES reuniones (id) ON DELETE CASCADE,
        usuario_id TEXT NOT NULL,
        indice INTEGER NOT NULL,
        tarea_id TEXT NOT NULL,
        creada TEXT NOT NULL,
        PRIMARY KEY (reunion_id, usuario_id, indice)
    );

    CREATE TABLE IF NOT EXISTS reuniones_preferencias (
        usuario_id TEXT PRIMARY KEY,
        grabar_siempre INTEGER NOT NULL DEFAULT 0
    );

    -- Grupos para mandar el master plan de la presentacion de una vez (grupos_envio.py).
    -- correos y whatsapp son listas JSON. Los comparte todo el que presenta desde el panel de JH.
    CREATE TABLE IF NOT EXISTS grupos_envio (
        id TEXT PRIMARY KEY,
        nombre TEXT NOT NULL,
        correos TEXT NOT NULL DEFAULT '[]',
        whatsapp TEXT NOT NULL DEFAULT '[]',
        creado TEXT NOT NULL,
        actualizado TEXT NOT NULL,
        actualizado_por TEXT
    );

    -- Jarvis pasivo (entrega.py): lo que Jarvis le manda a cada persona por su cuenta
    -- (el resumen «Al día», recordatorios...). Una fila por (persona, tipo, ref): lo repetido
    -- no se entrega dos veces. El id es el mismo del aviso de la campanita (si lo hay).
    CREATE TABLE IF NOT EXISTS entregas (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        tipo TEXT NOT NULL,
        ref TEXT NOT NULL,
        titulo TEXT NOT NULL,
        texto TEXT NOT NULL,
        enlace TEXT,
        urgente INTEGER NOT NULL DEFAULT 0,
        creado TEXT NOT NULL,
        visto INTEGER NOT NULL DEFAULT 0,
        app INTEGER NOT NULL DEFAULT 1,
        telefono INTEGER NOT NULL DEFAULT 1,
        whatsapp TEXT NOT NULL DEFAULT 'no_aplica',
        enviado TEXT,
        intentos INTEGER NOT NULL DEFAULT 0,
        UNIQUE (usuario_id, tipo, ref)
    );

    CREATE INDEX IF NOT EXISTS idx_entregas_usuario ON entregas (usuario_id, visto, creado);

    -- Por donde le llega a cada persona lo de entrega.py. Sin fila: campanita y telefono si.
    -- whatsapp: ya no se usa (2026-12-30).
    CREATE TABLE IF NOT EXISTS entrega_canales (
        usuario_id TEXT PRIMARY KEY,
        app INTEGER NOT NULL DEFAULT 1,
        telefono INTEGER NOT NULL DEFAULT 1,
        whatsapp INTEGER NOT NULL DEFAULT 0,
        actualizado TEXT NOT NULL
    );

    -- Notificaciones Web Push (push_web.py): un navegador (o la app de inicio del iPhone) por
    -- fila. Se borra sola cuando el servicio de push responde 404/410.
    CREATE TABLE IF NOT EXISTS push_suscripciones (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        endpoint TEXT NOT NULL UNIQUE,
        p256dh TEXT NOT NULL,
        auth TEXT NOT NULL,
        agente TEXT,
        creado TEXT NOT NULL,
        ultimo_uso TEXT,
        fallos INTEGER NOT NULL DEFAULT 0
    );

    CREATE INDEX IF NOT EXISTS idx_push_usuario ON push_suscripciones (usuario_id);

    -- «Al día» (al_dia.py): cuando y con que arma cada persona su resumen, y los resumenes
    -- hechos. ref = fecha local + hora del turno (2026-12-16T08:00): un turno, un resumen.
    -- estado 'armando' reserva el turno (dos vueltas a la vez no lo arman dos veces).
    CREATE TABLE IF NOT EXISTS al_dia_ajustes (
        usuario_id TEXT PRIMARY KEY,
        activo INTEGER NOT NULL DEFAULT 1,
        horas TEXT NOT NULL,
        dias TEXT NOT NULL,
        zona TEXT NOT NULL,
        incluir TEXT NOT NULL,
        actualizado TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS al_dia_resumenes (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        ref TEXT NOT NULL,
        origen TEXT NOT NULL,
        estado TEXT NOT NULL DEFAULT 'listo',
        creado TEXT NOT NULL,
        titulo TEXT NOT NULL,
        texto TEXT NOT NULL,
        detalle TEXT NOT NULL,
        faltan TEXT NOT NULL DEFAULT '[]',
        voto INTEGER,
        comentario TEXT,
        entrega_id TEXT,
        UNIQUE (usuario_id, ref)
    );

    CREATE INDEX IF NOT EXISTS idx_al_dia_usuario ON al_dia_resumenes (usuario_id, creado);

    -- La barra de abajo del celular y el menu «Más» de cada persona (barra.py): que va en
    -- los espacios del medio de la barra y en que orden van los cuadritos del menu. Listas
    -- JSON de ids; lo que ya no existe o no le toca se ignora al leer.
    CREATE TABLE IF NOT EXISTS estructura_barra (
        usuario_id TEXT PRIMARY KEY,
        barra TEXT NOT NULL,
        orden TEXT NOT NULL,
        actualizado TEXT NOT NULL
    );

    -- Tickets de soporte que Jarvis mando al tablero del Monitor de Nebo (tickets.py), uno por
    -- fila. estado: 'enviado' (el Monitor lo acepto, id_monitor es su id) o 'error'. Sirve para
    -- «mis tickets», el tope diario y no mandar dos veces el mismo.
    CREATE TABLE IF NOT EXISTS tickets_enviados (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        id_monitor TEXT,
        titulo TEXT NOT NULL,
        prioridad TEXT NOT NULL,
        categoria TEXT,
        canal TEXT,
        creado TEXT NOT NULL,
        estado TEXT NOT NULL,
        error TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_tickets_usuario ON tickets_enviados (usuario_id, creado);

    -- La clave propia de Jarvis de cada persona y lo que de ella maneja el superadmin
    -- (claves_propias.py). clave_hash es scrypt: no se puede revertir y ninguna API lo
    -- devuelve. sello: entra en la firma de la cookie; cambiarlo cierra sus sesiones.
    CREATE TABLE IF NOT EXISTS cuentas_jarvis (
        usuario_id TEXT PRIMARY KEY,
        nombre TEXT,
        email TEXT,
        organizacion_id TEXT,
        rol TEXT,
        primer_acceso TEXT,
        ultimo_acceso TEXT,
        clave_hash TEXT,
        clave_cambiada TEXT,
        debe_cambiar INTEGER NOT NULL DEFAULT 0,
        desactivada INTEGER NOT NULL DEFAULT 0,
        sello TEXT NOT NULL DEFAULT ''
    );

    CREATE INDEX IF NOT EXISTS idx_cuentas_jarvis_email ON cuentas_jarvis (email);

    -- Organizaciones a las que un superadmin les exigio clave propia: quien entra por
    -- primera vez despues tambien la tiene que crear.
    CREATE TABLE IF NOT EXISTS claves_organizacion (
        organizacion_id TEXT PRIMARY KEY,
        desde TEXT NOT NULL,
        por TEXT NOT NULL
    );

    -- Quien hizo que en la pestana Cuentas (y cuando cada persona creo su clave).
    CREATE TABLE IF NOT EXISTS auditoria_cuentas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cuando TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        actor_nombre TEXT,
        accion TEXT NOT NULL,
        objetivo_id TEXT,
        objetivo_nombre TEXT,
        detalle TEXT
    );
    -- La version de la app de Android de cada persona (movil_version.py): la que dijo la
    -- ultima vez (0 = un APK de antes de la v14, que no la sabe decir).
    CREATE TABLE IF NOT EXISTS movil_versiones (
        usuario_id TEXT PRIMARY KEY,
        version_code INTEGER NOT NULL,
        visto TEXT NOT NULL
    );

    -- Cuando se supo por ultima vez del servicio de avisos del telefono de cada persona
    -- (avisos_telefono.py, APK v15+): conectado = abrio la conexion en vivo; en_linea = esa
    -- conexion seguia abierta (se anota cada 5 min mientras dura); consulta = la vuelta de
    -- respaldo cada 15 min (WorkManager). Sirve para ver si a alguien le llegan los avisos.
    CREATE TABLE IF NOT EXISTS telefono_contacto (
        usuario_id TEXT PRIMARY KEY,
        conectado TEXT,
        en_linea TEXT,
        consulta TEXT,
        version INTEGER
    );

    -- Como tiene cada telefono los permisos (APK v15+, POST /api/avisos/telefono/estado): lo
    -- ultimo que dijo cada aparato de cada persona, sin preguntarle. aparato = un id al azar
    -- que la app crea al instalarse (no es ningun numero del telefono). estado = JSON
    -- (avisos encendidos, notificaciones, bateria sin restricciones, microfono, conectado,
    -- version de la app, Android, fabricante y modelo). Para ver en Integraciones y en Cuentas
    -- por que a alguien no le llegan los avisos.
    CREATE TABLE IF NOT EXISTS telefono_aparatos (
        usuario_id TEXT NOT NULL,
        aparato TEXT NOT NULL,
        estado TEXT NOT NULL,
        reportado TEXT NOT NULL,
        PRIMARY KEY (usuario_id, aparato)
    );

    -- A que telefonos se les manda la señal de Firebase (push_firebase.py, APK v16+). Un aparato
    -- es de una sola persona: la que tiene la sesion.
    CREATE TABLE IF NOT EXISTS telefono_push (
        aparato TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        token TEXT NOT NULL,
        guardado TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_telefono_push_usuario ON telefono_push (usuario_id);

    -- Mensajes de WhatsApp que la persona pidio mandar mas tarde a un chat suyo que ya existe
    -- (mensajes_programados.py): «mandale a Lucas en 4 horas que...». enviar en ISO UTC (se compara
    -- como texto). estado: pendiente -> enviando (tomado, justo antes de mandarlo) -> enviado |
    -- fallido; o cancelado; o vencido (la hora se paso por mucho con el servidor apagado y no se
    -- mando). clave: la de idempotencia de Zernio. dudoso=1: se corto a mitad y no se sabe si salio.
    CREATE TABLE IF NOT EXISTS mensajes_programados (
        id TEXT PRIMARY KEY,
        usuario_id TEXT NOT NULL,
        conversacion TEXT NOT NULL,
        destinatario TEXT NOT NULL,
        texto TEXT NOT NULL,
        enviar TEXT NOT NULL,
        estado TEXT NOT NULL DEFAULT 'pendiente',
        error TEXT,
        dudoso INTEGER NOT NULL DEFAULT 0,
        clave TEXT NOT NULL,
        creado TEXT NOT NULL,
        actualizado TEXT NOT NULL,
        enviado TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_mensajes_programados_estado ON mensajes_programados (estado, enviar);
    CREATE INDEX IF NOT EXISTS idx_mensajes_programados_usuario ON mensajes_programados (usuario_id, enviar);

    -- Datos iniciales que ya se sembraron (ver _SIEMBRAS): cada uno una sola vez por base, asi lo
    -- que despues se edite o se borre en pantalla no vuelve en el proximo despliegue.
    CREATE TABLE IF NOT EXISTS siembras (
        clave TEXT PRIMARY KEY,
        cuando TEXT NOT NULL
    );

    -- El ultimo master plan de la presentacion por persona (presentacion.py): asi un despliegue
    -- no lo borra y Jarvis lo sigue viendo aunque la pagina no se haya recargado.
    CREATE TABLE IF NOT EXISTS presentacion_planes (
        usuario_id TEXT PRIMARY KEY,
        plan TEXT NOT NULL,
        guardado REAL NOT NULL
    );
"""


# Columnas que llegaron después de crear su tabla: CREATE TABLE IF NOT EXISTS no
# las agrega a una base que ya existía, así que se agregan aquí una sola vez.
_COLUMNAS_NUEVAS = (
    ("reuniones", "grabando_desde", "TEXT"),   # cuándo entró el bot (para "lleva 12 min")
    ("reuniones", "tipo", "TEXT"),             # NULL = Meet; 'presencial'
    ("reuniones", "nombres", "TEXT"),          # JSON {"Hablante 1": "Jorge"} (IA + persona)
    ("reunion_pedazos", "formato", "TEXT"),    # ogg / webm / mp4 (NULL = ogg, el del bot)
    ("reunion_pedazos", "inicio_s", "INTEGER"),  # segundo de la reunión en que empieza
    ("reuniones", "sala", "TEXT"),             # código de la sala de una presencial (salas.py)
    ("whatsapp_nombres", "telefono", "TEXT"),  # el número de un chat @lid que lo esconde
    ("dispositivos", "tipo", "TEXT"),          # reloj / lentes (NULL = reloj, los de antes)
    ("codigos_vinculo", "tipo", "TEXT"),       # lo que se va a vincular con ese codigo
    ("dispositivos", "version_code", "INTEGER"),   # version de la app del reloj (v2.3+ la dice; reloj_version.py)
    ("dispositivos", "version_nombre", "TEXT"),    # «2.3»
    ("dispositivos", "version_visto", "TEXT"),     # cuando la dijo por ultima vez distinta
    ("avisos", "telefono", "INTEGER"),         # 1 = va a la barra del telefono (NULL = de antes de 2026-12-30)
    ("reglas_aviso", "al_tocar", "TEXT"),      # voz / abrir (NULL = voz)
    ("reglas_aviso", "dedica", "TEXT"),        # a que se dedica, con sus palabras: para que el consejo le sirva
    ("reglas_aviso", "seguimiento_horas", "INTEGER"),   # NULL = 4; 0 = apagado (avisos_seguimiento.py)
    ("avisos", "ayuda", "TEXT"),               # JSON con titular, texto, sugerencia y respuestas (avisos_texto.py)
    ("avisos", "voto", "INTEGER NOT NULL DEFAULT 0"),   # 1 = 👍, -1 = 👎 (avisos.votar)
    ("avisos", "votado", "TEXT"),
    # Esperar por si llega algo mas (avisos_juntos.py):
    ("avisos", "urgente", "INTEGER"),
    ("avisos", "sale", "TEXT"),                # todavia no se ha mostrado: sale a esta hora (NULL = ya salio)
    ("avisos", "salio", "TEXT"),               # cuando se mostro
    ("avisos", "original", "TEXT"),            # JSON con el correo o el chat, hasta que se escribe su texto completo
    ("avisos", "resumen_id", "TEXT"),          # la notificacion que lo junto con otros (avisos_resumenes)
    ("avisos", "reemplazado_por", "TEXT"),     # el aviso mas nuevo del mismo hilo o chat, que tambien cuenta este
)


def _agregar_columnas(con) -> None:
    for tabla, columna, tipo in _COLUMNAS_NUEVAS:
        existentes = {f[1] for f in con.execute(f"PRAGMA table_info({tabla})")}
        if existentes and columna not in existentes:
            con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")


# Datos iniciales: (clave, sentencia, parametros). Corren solos al abrir la base por primera vez en
# cada proceso, y cada clave una sola vez en la vida de la base (tabla siembras).
_SIEMBRAS = (
    # El grupo de la jornada Plan 2027 (12-dic-2026), para «manda el master plan al equipo de JH».
    ("grupos_envio:equipo-de-jh",
     "INSERT OR IGNORE INTO grupos_envio (id, nombre, correos, whatsapp, creado, actualizado, actualizado_por) "
     "VALUES (?, ?, ?, '[]', ?, ?, 'siembra')",
     ("equipo-de-jh", "Equipo de JH",
      '["carlosjhelectroalambres@gmail.com", "lmarte@lmconsultinggroups.com", "eherrera@jhelectroalambres.com", '
      '"tecnologia@jhelectroalambres.com", "auditoria.interna@jhelectroalambres.com", "walmonte@jhelectroalambres.com"]',
      "2026-12-11T00:00:00Z", "2026-12-11T00:00:00Z")),
    # El de Nebo (pedido de Ed, 11-dic-2026): «manda el master plan al equipo de Nebo».
    ("grupos_envio:equipo-de-nebo",
     "INSERT OR IGNORE INTO grupos_envio (id, nombre, correos, whatsapp, creado, actualizado, actualizado_por) "
     "VALUES (?, ?, ?, '[]', ?, ?, 'siembra')",
     ("equipo-de-nebo", "Equipo de Nebo",
      '["admin@neboaiconsulting.com", "edmond@neboaiconsulting.com", "jorge@neboaiconsulting.com", '
      '"lucas@neboaiconsulting.com"]',
      "2026-12-11T00:00:01Z", "2026-12-11T00:00:01Z")),
)


def _sembrar(con) -> None:
    for clave, sentencia, parametros in _SIEMBRAS:
        nueva = con.execute("INSERT OR IGNORE INTO siembras (clave, cuando) VALUES (?, datetime('now'))", (clave,))
        if nueva.rowcount:
            con.execute(sentencia, parametros)


def archivo():
    return rutas.archivo("jarvis.db")


@contextmanager
def conexion():
    """Una conexion lista para usar, con las tablas ya creadas.

    Se asegura el esquema en cada apertura (CREATE TABLE IF NOT EXISTS es
    barato) en vez de depender de que alguien haya llamado a crear_tablas() en
    el arranque: el TestClient de las pruebas no dispara el evento de
    arranque salvo que se use como context manager, y este modulo no puede
    asumir que ya paso por ahi.
    """
    ruta = archivo()
    con = sqlite3.connect(ruta, timeout=10)
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA foreign_keys=ON;")
    con.row_factory = sqlite3.Row

    with _candado:
        if str(ruta) not in _preparadas:
            con.executescript(_ESQUEMA)
            _agregar_columnas(con)
            _sembrar(con)
            con.commit()
            _preparadas.add(str(ruta))

    try:
        yield con
        con.commit()
    finally:
        con.close()


def crear_tablas() -> None:
    """Se llama al arrancar el servidor de verdad, para que el primer pedido
    no pague el costo de crear el esquema."""
    with conexion():
        pass
