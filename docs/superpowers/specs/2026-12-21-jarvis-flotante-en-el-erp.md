# Jarvis flotante en el ERP (pestaña «ERP» del portal de JH)

> **Reemplazado el 2026-12-21:** Ed pidió que el Copiloto del ERP sea Jarvis en vez del flotante. El
> ERP pide el token al portal y habla directo con Jarvis; las órdenes corren dentro del ERP. Ver en el
> ERP `docs/operacion/jarvis-en-pantalla.md`. Lo de abajo queda como historia.

Pedido de Ed (2026-12-21): el Jarvis de siempre, flotando sobre el ERP, capaz de manejar la página:
abrir pantallas, buscar y filtrar, llenar la venta (cliente, productos, cantidades) y pulsar botones;
los definitivos (guardar, emitir, facturar, cobrar…) solo con el sí de la persona. Solo para Lucas,
Jorge y Ed (`JARVIS_ERP_USUARIOS`).

## Piezas

```
portaljh/erp/ (página del portal)                    erp.neboaiconsulting.com (iframe)
  jarvis-widget.js (panel "erp")                        puente de Jarvis (apps/web/src/jarvis/)
    getPantalla()  <── nebo-erp-pantalla ─────────────    cuenta lo que se ve
    onAccion(orden) ── nebo-erp-orden ──────────────>     la ejecuta con la sesión del ERP
                    <── nebo-erp-resultado ───────────    ok / mensaje
```

- El ERP sigue poniendo los permisos: todo corre con la sesión de quien está en el iframe.
- Jarvis no ve el DOM: ve el texto de `nebo-erp-pantalla` y manda órdenes con nombre.
- Lo que Jarvis hace por la API de agentes (consultar_erp, preparar_en_erp) sigue igual; manejar la
  pantalla es aparte y solo existe cuando la persona está en la pestaña ERP.

## Mensajes (postMessage)

Siempre con `targetOrigin` exacto y comprobando `event.origin` y `event.source` del otro lado.
El ERP solo habla con orígenes de `ERP_FRAME_ANCESTORS` (hoy portaljh y whatsapp).

### ERP → portal

- `{ tipo: "nebo-erp-listo" }` (ya existe).
- `{ tipo: "nebo-erp-pantalla", texto }`: cada vez que cambia lo que se ve (con 400 ms de calma) y al
  recibir `{ tipo: "nebo-erp-pedir-pantalla" }`. `texto` (≤ 12 000 caracteres) en este orden:

  ```
  Pantalla: <título> (<ruta>)
  [Venta abierta: <tipo> <número o "borrador">, estado <estado>]
  [Cliente: <nombre> (<RNC>) | sin cliente]
  [Líneas:
   1. <código> <descripción> · <cantidad> <unidad> × <precio> = <total>
   …]
  [Totales: subtotal …, ITBIS …, total …]
  [Búsqueda: «<texto>»]   [Filtros: <campo>=<valor>; …]
  [Filas visibles (primeras 30):
   - <columna>: <valor> · …]
  Botones: <nombre>, <nombre>, …   (los que tienen data-jarvis-boton y están habilitados)
  ```

- `{ tipo: "nebo-erp-resultado", id, ok, mensaje }`: respuesta a cada orden.

### Portal → ERP

`{ tipo: "nebo-erp-orden", id, accion, ...argumentos }`, con `accion`:

| accion | argumentos | qué hace |
|---|---|---|
| `abrir` | `ruta` (empieza con `/`) | navega dentro del ERP |
| `buscar` | `texto` | escribe en la búsqueda principal (`data-jarvis="buscar"`) |
| `filtrar` | `campo`, `valor` | pone un filtro (`data-jarvis-filtro="<campo>"`) |
| `poner_cliente` | `texto` | en la venta abierta, busca y elige el cliente (si hay varios, no elige y lo dice) |
| `agregar` | `producto` (código o texto), `cantidad` | agrega una línea a la venta abierta |
| `cantidad` | `linea` (n.º), `cantidad` | cambia la cantidad de una línea |
| `quitar` | `linea` | quita una línea |
| `nota` | `texto` | nota para el cliente de la venta abierta |
| `pulsar` | `boton` | pulsa el botón `data-jarvis-boton="<boton>"` |

El ERP contesta con `nebo-erp-resultado` y, si cambió algo, manda una `nebo-erp-pantalla` nueva.

## Jarvis

- Panel `erp` en `paneles_jh.PANELES` (sin consultas propias). Su instrucción lleva cómo usar
  `manejar_erp` y qué botones son definitivos.
- `manejar_erp(accion, argumentos)`: solo para `JARVIS_ERP_USUARIOS` y solo con el panel `erp` activo.
  Devuelve un adjunto `{ tipo: "pantalla", orden: { accion, ... } }`; el widget se lo pasa a `onAccion`.
- `pulsar` de un botón definitivo (`guardar`, `emitir`, `facturar`, `cobrar`, `anular`, `enviar`,
  `descartar`) no va directo: queda preparado y sale con `confirmar_en_erp` (el sí de la persona).
- El widget pasa a `onAccion` los adjuntos `tipo: "pantalla"` (además de `presentacion`) y, después de
  una orden, manda la pantalla nueva a la voz en vivo.

## Portal (jh-panel-completo, `erp/index.html`)

- Carga `jarvis-widget.js` y lo inicia con `panel: "erp"`, el token de Supabase del portal,
  `getPantalla` = el último `nebo-erp-pantalla` y `onAccion` = manda la orden al iframe y espera su
  resultado (8 s).
