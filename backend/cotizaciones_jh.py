"""Las cotizaciones de Jarvis, guardadas tambien en la base SQL de JH.

Van a las mismas tablas que las de Camila (iCotizacionesWebIA, la cabecera, y
dCotizacionesWebIA, las lineas), con dos marcas para separarlas comodo:
- `Fuente = 'Jarvis'` en la cabecera (en las de Camila esa columna esta vacia);
- una serie de numeros propia, desde JARVIS_COTIZ_JH_BASE + 1 (1000001). El
  numero va limpio en todas partes: en la base, en el PDF y en lo que se dice.

Este modulo es lo UNICO de Jarvis que escribe en la base de JH, y solo ejecuta
el lote fijo de abajo, con parametros. El modelo nunca le pasa SQL. No pasa por
fuentes.consultar ni por su filtro de solo lectura, que sigue igual para todo
lo demas: abre su propia conexion con la credencial de la fuente del catalogo
(JARVIS_FUENTE_CATALOGO, la "Base JH").

El numero se saca dentro de la base, en la misma transaccion que guarda la
cotizacion, con un candado propio (sp_getapplock): o queda la cabecera con todas
sus lineas, o nada, y nunca se repite un numero. A Camila no la frena: ella saca
su numero de Supabase y escribe en otro rango.

Para que nada de Camila cambie, la cabecera lleva los mismos valores fijos que
las suyas (vendedor 93, usuario 439, empresa 16, nivel 0, tdocumento 'f') y el
costo de las lineas va en 0. Si la numeracion de Camila llegara al tope
(900.000), Jarvis se niega a guardar y lo dice.

Interruptor, por entorno:
- JARVIS_COTIZ_JH: apagado (por defecto) | prueba | encendido.
  * apagado: todo como antes (numeros JV-, nada en JH).
  * prueba: corre el lote con SET NOEXEC ON (SQL Server lo compila y revisa
    columnas, pero no escribe nada) y la cotizacion sale como antes, con JV-.
  * encendido: se guarda en JH y sale con el numero de JH.
- JARVIS_COTIZ_JH_USUARIOS (opcional): ids o nombres de Jarvis, separados por
  coma, a los que se les aplica el interruptor. Los demas quedan en apagado.
- JARVIS_COTIZ_JH_BASE (por defecto 1000000): la serie empieza en BASE + 1.
"""

import os
import re
import threading

APAGADO, PRUEBA, ENCENDIDO = "apagado", "prueba", "encendido"
MODOS = (APAGADO, PRUEBA, ENCENDIDO)

BASE_POR_DEFECTO = 1_000_000
# Si la numeracion de Camila llega aqui, las dos series quedan demasiado cerca:
# Jarvis deja de guardar y lo avisa.
TOPE_CAMILA = 900_000

FUENTE = "Jarvis"

# Igual que la cabecera de las de Camila (flujo "2.2 generar_cotizacion").
VENDEDOR = 93
USUARIO_JH = 439
EMPRESA = 16
NIVEL = 0
TDOCUMENTO = "f"

# Donde el panel de JH busca el PDF de cada cotizacion: bucket publico, como Camila.
BUCKET_PANEL = "Lucas"

# El mismo tope de lineas que cotizaciones.MAX_LINEAS.
MAX_LINEAS = 60

# Largo de cada columna de texto en JH: lo que no cabe se recorta aqui, para
# que SQL Server no rechace el lote entero por un nombre largo.
LARGOS = {
    "clientenombre": 200, "rnc": 20, "direccion": 200, "correo": 200, "contacto": 100,
    "telefono": 50, "ciudad": 100, "comentarios": 200,
    "codigo": 15, "desc": 500, "und": 10,
}

# Jarvis corre en un solo proceso: este candado pone en fila a las de Jarvis
# antes de llegar a la base (alli las ordena sp_getapplock). Quien emite lo
# toma mientras lee el mayor numero entregado y guarda.
candado = threading.Lock()


class ErrorJH(Exception):
    """No se pudo guardar en JH. El texto se le puede decir a la persona."""


# --------------------------------------------------------------------------
# Configuracion
# --------------------------------------------------------------------------

def _env(nombre: str) -> str:
    return os.getenv(nombre, "").strip()


def modo() -> str:
    """El interruptor general. Cualquier valor desconocido cuenta como apagado."""
    valor = _env("JARVIS_COTIZ_JH").lower()
    return valor if valor in MODOS else APAGADO


def usuarios() -> set[str]:
    return {u.strip().lower() for u in _env("JARVIS_COTIZ_JH_USUARIOS").split(",") if u.strip()}


def modo_para(id_usuario: str, nombre: str = "") -> str:
    """El modo que le toca a esa persona: con lista de usuarios, solo a ellos."""
    actual = modo()
    lista = usuarios()
    if actual != APAGADO and lista and not ({(id_usuario or "").lower(), (nombre or "").lower()} & lista):
        return APAGADO
    return actual


def base() -> int:
    """Donde arranca la serie de Jarvis (la primera es base + 1)."""
    texto = _env("JARVIS_COTIZ_JH_BASE")
    try:
        return int(texto) if texto else BASE_POR_DEFECTO
    except ValueError:
        return BASE_POR_DEFECTO


def es_de_jarvis(numero: int) -> bool:
    """Si ese numero es de la serie de Jarvis (y no de Camila)."""
    try:
        return int(numero) > base()
    except (TypeError, ValueError):
        return False


def ruta_panel(nfactura: int) -> str:
    """La ruta en el bucket publico, la misma que usa Camila."""
    return f"cotizacion_{int(nfactura)}.pdf"


# --------------------------------------------------------------------------
# De la variante de Jarvis a las columnas de JH
# --------------------------------------------------------------------------

def _texto(valor, largo: int) -> str:
    return ("" if valor is None else re.sub(r"\s+", " ", str(valor)).strip())[:largo]


def _es_contado(nombre: str) -> bool:
    return nombre.strip().upper() in ("", "CONTADO", "CLIENTE CONTADO")


def cabecera(cliente: dict, totales: dict, persona: str, variante: str) -> dict:
    """Los datos de la cabecera, como los manda Camila."""
    codigo = str(cliente.get("codigo") or "").strip()
    numero_cliente = int(codigo) if codigo.isdigit() else 0
    nombre = _texto(cliente.get("nombre"), LARGOS["clientenombre"])
    telefono = _texto(cliente.get("telefono"), LARGOS["telefono"])
    contacto = _texto(cliente.get("contacto"), LARGOS["contacto"])
    if numero_cliente == 0:
        # De contado, como Camila: "CONTADO" en el nombre y quien es en Contacto.
        contacto = _texto(nombre, LARGOS["contacto"]) if not _es_contado(nombre) else contacto
        nombre = "CONTADO"
    else:
        contacto = contacto or _texto(telefono, LARGOS["contacto"])
    comentario = " · ".join(p for p in ("Jarvis", _texto(persona, 80), _texto(variante, 60)) if p)
    return {
        "cliente": numero_cliente,
        "clientenombre": nombre,
        "rnc": _texto(cliente.get("rnc"), LARGOS["rnc"]),
        "direccion": _texto(cliente.get("direccion"), LARGOS["direccion"]),
        "correo": _texto(cliente.get("email"), LARGOS["correo"]),
        "contacto": contacto,
        "telefono": telefono,
        "ciudad": _texto(cliente.get("ciudad"), LARGOS["ciudad"]),
        "total": round(float(totales["total"]), 2),
        "itbis": round(float(totales["itbis"]), 2),
        "comentarios": _texto(comentario, LARGOS["comentarios"]),
    }


def lineas_jh(lineas: list[dict]) -> list[dict]:
    """Una fila de dCotizacionesWebIA por linea, como las de Camila.

    El precio va con ITBIS; MontoITBIS es el ITBIS de UNA unidad; `itbis` es un
    bit (1 si lleva ITBIS); porItbis es la tasa (Camila lo deja en 0). El costo
    va en 0: el de verdad queda en jarvis_cotizaciones.
    """
    if not lineas:
        raise ErrorJH("La cotizacion no tiene productos.")
    if len(lineas) > MAX_LINEAS:
        raise ErrorJH(f"Son {len(lineas)} productos; el maximo es {MAX_LINEAS}.")
    filas = []
    for linea in lineas:
        codigo = str(linea.get("codigo") or "").strip()
        if not codigo or len(codigo) > LARGOS["codigo"]:
            raise ErrorJH(f"El codigo '{codigo}' no cabe en la base de JH.")
        precio = round(float(linea["precio_unitario"]), 2)
        tasa = float(linea.get("TipoItbis") or 0)
        monto = round(precio - precio / (1 + tasa / 100), 2) if tasa > 0 else 0.0
        filas.append({
            "codigo": codigo,
            "cantidad": float(linea["cantidad"]),
            "precio": precio,
            "monto": monto,
            "itbis": 1 if tasa > 0 else 0,
            "tasa": tasa if tasa > 0 else 0.0,
            "desc": _texto(linea.get("descripcion"), LARGOS["desc"]),
            "und": _texto(linea.get("unidad"), LARGOS["und"]),
        })
    return filas


# --------------------------------------------------------------------------
# El lote
# --------------------------------------------------------------------------

_COLUMNAS_CABECERA = (
    "nfactura, cliente, fecha, total, itbis, "
    "clientenombre, RNC, Direccion, Correo, Contacto, Telefono, Ciudad, "
    "resta, factor, factorpago, comentarios, comentarios2, nivel, vendedor, "
    "confirmada, estatus, Tasa, usuario, empresa, Pago, tdocumento, tdocumento2, Fuente"
)
_COLUMNAS_LINEA = (
    "secfact, nfactura, itbis, codigo, cantidad, costo, precio, MontoITBIS, porItbis, "
    "Descripcion, Und, empresa"
)


def lote(n_lineas: int, prueba: bool = False) -> str:
    """El SQL fijo. Solo cambia cuantas filas de lineas lleva; todo valor va
    por parametro (pymssql los escapa)."""
    valores = ",\n  ".join(
        f"(@sec, @n, %(l{i}_itbis)s, %(l{i}_codigo)s, %(l{i}_cantidad)s, 0, %(l{i}_precio)s, "
        f"%(l{i}_monto)s, %(l{i}_tasa)s, %(l{i}_desc)s, %(l{i}_und)s, {EMPRESA})"
        for i in range(n_lineas)
    )
    return f"""SET NOCOUNT ON;
SET XACT_ABORT ON;
{'SET NOEXEC ON;' if prueba else ''}
BEGIN TRAN;
DECLARE @r int;
EXEC @r = sp_getapplock @Resource = N'jarvis_nfactura', @LockMode = 'Exclusive',
                        @LockOwner = 'Transaction', @LockTimeout = 10000;
IF @r < 0 THROW 50001, N'Jarvis: no se pudo tomar el numero de cotizacion', 1;

IF (SELECT ISNULL(MAX(nfactura), 0) FROM dbo.iCotizacionesWebIA
     WHERE ISNULL(Fuente, N'') <> N'{FUENTE}') >= %(tope_camila)s
  THROW 50003, N'Jarvis: la numeracion de Camila llego al tope de la serie de Jarvis', 1;

DECLARE @n numeric(18,0) =
  (SELECT ISNULL(MAX(nfactura), %(base)s) + 1 FROM dbo.iCotizacionesWebIA
    WHERE Fuente = N'{FUENTE}' AND nfactura > %(base)s);
IF @n < %(minimo)s SET @n = %(minimo)s;

DECLARE @cab TABLE (sec numeric(18,0));
INSERT INTO dbo.iCotizacionesWebIA ({_COLUMNAS_CABECERA})
OUTPUT INSERTED.sec INTO @cab
VALUES (
  @n, %(cliente)s, GETDATE(), %(total)s, %(itbis)s,
  %(clientenombre)s, %(rnc)s, %(direccion)s, %(correo)s, %(contacto)s, %(telefono)s, %(ciudad)s,
  %(total)s, 1, 1, %(comentarios)s, '', {NIVEL}, {VENDEDOR},
  1, 0, 1, {USUARIO_JH}, {EMPRESA}, 0, '{TDOCUMENTO}', '', N'{FUENTE}'
);
DECLARE @sec numeric(18,0) = (SELECT sec FROM @cab);

INSERT INTO dbo.dCotizacionesWebIA ({_COLUMNAS_LINEA})
VALUES
  {valores};

IF (SELECT COUNT(*) FROM dbo.dCotizacionesWebIA WHERE secfact = @sec) <> %(n_lineas)s
  THROW 50002, N'Jarvis: no entraron todas las lineas', 1;
COMMIT;
SELECT @n AS nfactura, @sec AS sec;
{'SET NOEXEC OFF;' if prueba else ''}"""


def parametros(cab: dict, filas: list[dict], minimo: int) -> dict:
    datos = {**cab, "base": base(), "minimo": int(minimo), "tope_camila": TOPE_CAMILA,
             "n_lineas": len(filas)}
    for i, fila in enumerate(filas):
        for clave, valor in fila.items():
            datos[f"l{i}_{clave}"] = valor
    return datos


# --------------------------------------------------------------------------
# Guardar
# --------------------------------------------------------------------------

def _abrir():
    """Conexion propia a la Base JH, con autocommit: la transaccion la lleva el lote."""
    from . import fuentes

    id_fuente = _env("JARVIS_FUENTE_CATALOGO")
    fuente = fuentes.obtener(id_fuente) if id_fuente else None
    if fuente is None or fuente.get("tipo") != "mssql":
        raise ErrorJH("La fuente de la base de JH no esta configurada.")
    return fuentes.abrir_mssql(fuente["config"], aislamiento="READ COMMITTED", autocommit=True)


def _explicar(error: Exception) -> str:
    texto = str(error)
    if "50003" in texto:
        return (f"la numeracion de Camila ya llego a {TOPE_CAMILA:,} y se acerca a la de "
                "Jarvis. Para no mezclarlas, Jarvis no guarda mas cotizaciones en JH: "
                "avisale a soporte")
    if "50001" in texto:
        return "otra cotizacion de Jarvis se estaba guardando; prueba otra vez en un momento"
    if "50002" in texto:
        return "no entraron todas las lineas y no se guardo nada"
    # Sin la cadena entera: puede traer el servidor y otros detalles.
    primera = re.split(r"\\n|\n", texto, maxsplit=1)[0]
    return f"la base de JH respondio con un error ({type(error).__name__}: {primera[:160]})"


def guardar(cliente: dict, lineas: list[dict], totales: dict, persona: str, variante: str,
            minimo: int, prueba: bool = False) -> dict:
    """Guarda la cotizacion en JH y devuelve {"nfactura", "sec"}.

    `minimo`: el numero mas bajo que puede salir (el mayor que Jarvis ya
    entrego + 1), por si alguien borro la ultima en JH.

    Con `prueba` el lote se compila sin ejecutarse y devuelve {"prueba": True}.
    """
    if base() < TOPE_CAMILA:
        raise ErrorJH(f"JARVIS_COTIZ_JH_BASE tiene que ser al menos {TOPE_CAMILA}: "
                      "por debajo se mezclaria con la numeracion de Camila.")
    filas = lineas_jh(lineas)
    cab = cabecera(cliente, totales, persona, variante)
    sql = lote(len(filas), prueba)
    datos = parametros(cab, filas, max(int(minimo), base() + 1))

    try:
        conexion = _abrir()
    except ErrorJH:
        raise
    except Exception as error:  # noqa: BLE001
        print(f"  [cotizaciones_jh] no se pudo conectar: {type(error).__name__}", flush=True)
        raise ErrorJH("no se pudo conectar con la base de JH") from None
    try:
        cursor = conexion.cursor()
        try:
            cursor.execute(sql, datos)
            if prueba:
                return {"prueba": True}
            fila = cursor.fetchone()
        finally:
            try:
                cursor.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as error:  # noqa: BLE001
        motivo = _explicar(error)
        if "50003" in str(error):
            print(f"  [cotizaciones_jh] ALERTA: tope de Camila ({TOPE_CAMILA}) alcanzado", flush=True)
        else:
            print(f"  [cotizaciones_jh] fallo al guardar: {motivo}", flush=True)
        raise ErrorJH(motivo) from None
    finally:
        try:
            conexion.close()
        except Exception:  # noqa: BLE001
            pass

    if not fila:
        raise ErrorJH("la base de JH no devolvio el numero de la cotizacion")
    if not isinstance(fila, dict):
        fila = {"nfactura": fila[0], "sec": fila[1]}
    return {"nfactura": int(fila["nfactura"]), "sec": int(fila["sec"])}
