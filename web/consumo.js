/* Tablero de consumo: tokens y dolares, con filtros.

   La pregunta que tiene que contestar de un vistazo es "cuanto me cuesta un
   minuto hablando", asi que esa cifra va arriba y grande; el resto es
   desglose. */
import { confirmar } from "/dialogo.js";

const $c = (id) => document.getElementById(id);

const panelConsumo = $c("panel-consumo");

export async function abrirPanelConsumo() {
  panelConsumo.hidden = false;
  await cargarConsumo();
}

function dinero(valor, decimales = 4) {
  if (valor === null || valor === undefined) return "—";
  return `$${valor.toFixed(decimales)}`;
}

function numero(valor) {
  if (valor === null || valor === undefined) return "—";
  return Math.round(valor).toLocaleString("es");
}

// --------------------------------------------------------------------------
// Carga y pintado
// --------------------------------------------------------------------------

async function cargarConsumo() {
  const parametros = new URLSearchParams({
    periodo: $c("filtro-periodo").value,
    modo: $c("filtro-modo").value,
    modelo: $c("filtro-modelo").value,
  });

  let datos;
  try {
    datos = await (await fetch(`/api/consumo?${parametros}`)).json();
  } catch {
    $c("resumen-consumo").innerHTML =
      '<p class="resultado-prueba mal">No pude leer el consumo.</p>';
    return;
  }

  llenarModelos(datos.modelos);
  pintarResumen(datos.totales);
  pintarPorOrigen(datos.por_origen || []);
  pintarPorModelo(datos.por_modelo, datos.precios);
  await pintarPorOrganizacion(datos.por_organizacion);
  pintarCreditos(datos.creditos);
  pintarDetalle(datos.registros);
}

// Si el cobro en agentia esta saliendo o se esta acumulando sin llegar: una
// API key mal puesta no rompe nada a la vista, solo deja de cobrar.
function pintarCreditos(creditos) {
  if (!creditos || (!creditos.activo && !creditos.enviados && !creditos.pendientes)) return;

  const linea = document.createElement("p");
  const partes = [
    creditos.activo ? "Cobro en agentia: encendido" : "Cobro en agentia: apagado",
    `${creditos.enviados} envíos, ${dinero(creditos.cobrado, 2)} descontados`,
  ];
  if (creditos.pendientes) partes.push(`${creditos.pendientes} sin mandar`);
  linea.textContent = partes.join(" · ");
  linea.className = creditos.pendientes ? "resultado-prueba mal" : "ayuda-tipo";
  if (creditos.ultimo_error) linea.title = `Último error: ${creditos.ultimo_error}`;

  $c("organizaciones-consumo").appendChild(linea);
}

// --------------------------------------------------------------------------
// Por origen: web, cada puente y las cotizaciones, y de que se compone cada
// total. El total de arriba es la suma de las filas, y el de cada fila la
// suma de sus conceptos: se puede seguir cualquier numero hasta su origen.
// --------------------------------------------------------------------------

const NOMBRES_CONCEPTO = {
  texto: "Chat de texto",
  voz: "Voz en vivo",
  transcripcion: "Transcripción de la voz",
  tts: "Voz leída (TTS)",
  cotizacion: "PDF de cotizaciones",
  pdf: "PDF (master plan)",
  whatsapp: "Documentos por WhatsApp",
  correo: "Correos enviados",
};

function pintarPorOrigen(origenes) {
  const destino = $c("origenes-consumo");
  destino.innerHTML = "<h3>Por origen</h3>";

  if (!origenes.length) {
    destino.innerHTML += '<p class="vacio">Nada registrado en este periodo.</p>';
    return;
  }

  const costo = origenes.reduce((suma, o) => suma + o.costo, 0);
  const cobrado = origenes.reduce((suma, o) => suma + o.cobrado, 0);
  const total = document.createElement("p");
  total.className = "ayuda-tipo";
  total.textContent =
    `Total: costo ${dinero(costo, 4)} · cobrado ${dinero(cobrado, 4)} ` +
    `(${origenes.map((o) => o.nombre).join(" + ")})`;
  destino.appendChild(total);

  for (const origen of origenes) destino.appendChild(desplegableDeOrigen(origen));
}

function desplegableDeOrigen(origen) {
  const desplegable = document.createElement("details");
  desplegable.className = "organizacion-consumo";

  const resumen = document.createElement("summary");
  const nombre = document.createElement("strong");
  nombre.textContent = origen.nombre;
  const cifras = document.createElement("span");
  cifras.className = "organizacion-cifras";
  const sesiones = origen.sesiones_abiertas || origen.sesiones_informadas
    ? `${contar(origen.sesiones_abiertas, "sesión", "sesiones")} de voz, ` +
      `${contar(origen.sesiones_informadas, "informada", "informadas")}` +
      (origen.minutos_voz ? ` (${origen.minutos_voz.toFixed(1)} min)` : "")
    : null;
  cifras.textContent = [
    `costo ${dinero(origen.costo, 4)}`,
    `cobrado ${dinero(origen.cobrado, 4)}`,
    sesiones,
  ].filter(Boolean).join(" · ");
  resumen.append(nombre, cifras);
  desplegable.appendChild(resumen);

  const filas = [
    ...origen.conceptos,
    { modo: "total", cantidad: null, costo: origen.costo, cobrado: origen.cobrado },
  ];
  desplegable.appendChild(tablaDe(COLUMNAS_CONCEPTO, filas));

  if (origen.sesiones_sin_informar) {
    const aviso = document.createElement("p");
    aviso.className = "resultado-prueba mal";
    aviso.textContent = origen.sesiones_sin_informar === 1
      ? "1 sesión de voz se abrió y no informó su gasto: ese costo no está en el total."
      : `${origen.sesiones_sin_informar} sesiones de voz se abrieron y no ` +
        "informaron su gasto: ese costo no está en el total.";
    desplegable.appendChild(aviso);
  }
  return desplegable;
}

// La unidad que manda el servidor, en singular y plural para la pantalla.
const UNIDADES = {
  consultas: ["consulta", "consultas"],
  respuestas: ["respuesta", "respuestas"],
  "respuestas leidas": ["respuesta leída", "respuestas leídas"],
  cotizaciones: ["cotización", "cotizaciones"],
  PDF: ["PDF", "PDF"],
  envios: ["envío", "envíos"],
  correos: ["correo", "correos"],
};

function contar(cantidad, singular, plural) {
  return `${numero(cantidad)} ${cantidad === 1 ? singular : plural}`;
}

function cantidadDe(concepto) {
  if (concepto.cantidad === null) return "";
  const creditos = concepto.creditos ? ` (${numero(concepto.creditos)} créditos)` : "";
  if (concepto.unidad === "minutos") return `${concepto.cantidad.toFixed(1)} min${creditos}`;
  const [singular, plural] = UNIDADES[concepto.unidad] || [concepto.unidad, concepto.unidad];
  return contar(concepto.cantidad, singular, plural) + creditos;
}

const COLUMNAS_CONCEPTO = [
  { titulo: "Concepto", saca: (c) => (c.modo === "total" ? "Total" : NOMBRES_CONCEPTO[c.modo] || c.modo) },
  { titulo: "Cantidad", saca: cantidadDe },
  { titulo: "Costo", saca: (c) => dinero(c.costo, 4) },
  { titulo: "Cobrado", saca: (c) => dinero(c.cobrado, 4) },
];

// --------------------------------------------------------------------------
// Por organizacion: lo que gasto en el periodo y lo que lleva consumido
// --------------------------------------------------------------------------

async function pintarPorOrganizacion(porOrganizacion) {
  const destino = $c("organizaciones-consumo");
  destino.innerHTML =
    '<h3>Por organización</h3>' +
    '<p><a class="boton-mini" href="/registro">Nueva organización</a></p>';

  let organizaciones = [];
  try {
    organizaciones = (await (await fetch("/api/organizaciones")).json()).organizaciones;
  } catch {
    // Sin esto igual se muestra el gasto del periodo, solo que sin el total.
  }

  // Dos cifras distintas por organizacion: lo del periodo que se este
  // mirando, y lo que lleva consumido desde siempre. Se juntan por id.
  const delPeriodo = Object.fromEntries(
    (porOrganizacion || []).map((fila) => [fila.organizacion_id, fila]),
  );
  const filas = organizaciones.map((organizacion) => ({
    id: organizacion.id,
    nombre: organizacion.nombre,
    margen: organizacion.margen,
    historico: organizacion,
    periodo: delPeriodo[organizacion.id] || { consultas: 0, costo: 0, cobrado: 0 },
  }));

  const sinOrganizacion = delPeriodo[null] || delPeriodo["null"];
  if (sinOrganizacion) {
    filas.push({
      id: null,
      nombre: sinOrganizacion.organizacion,
      margen: null,
      historico: null,
      periodo: sinOrganizacion,
    });
  }

  if (!filas.length) {
    destino.innerHTML += '<p class="vacio">Todavia no hay organizaciones.</p>';
    return;
  }

  for (const fila of filas) destino.appendChild(desplegableDe(fila));
}

// Una organizacion: cerrada, sus numeros; abierta, lo de cada persona. Todo
// con textContent: los nombres vienen de afuera (perfiles de los paneles,
// nombres de organizacion) y no pueden meter HTML.
function desplegableDe(fila) {
  const desplegable = document.createElement("details");
  desplegable.className = "organizacion-consumo";

  const resumen = document.createElement("summary");
  const nombre = document.createElement("strong");
  nombre.textContent = fila.nombre || "—";
  const cifras = document.createElement("span");
  cifras.className = "organizacion-cifras";
  cifras.textContent = [
    `${numero(fila.periodo.consultas)} consultas`,
    `costo ${dinero(fila.periodo.costo, 4)}`,
    fila.margen == null ? null : `margen ${fila.margen}%`,
    `cobrado ${dinero(fila.periodo.cobrado, 4)}`,
    fila.historico ? `en total ${dinero(fila.historico.cobrado, 2)}` : null,
  ].filter(Boolean).join(" · ");
  resumen.append(nombre, cifras);
  desplegable.appendChild(resumen);

  const personas = fila.periodo.usuarios || [];
  if (personas.length) {
    desplegable.appendChild(tablaDe(COLUMNAS_PERSONA, personas));
  } else {
    const vacio = document.createElement("p");
    vacio.className = "vacio";
    vacio.textContent = "Sin consumo en este periodo.";
    desplegable.appendChild(vacio);
  }

  if (fila.id) {
    // Para JARVIS_MARGEN_<id>, que pisa el margen general de esta organizacion.
    const id = document.createElement("p");
    id.className = "ayuda-tipo";
    id.textContent = `Id: ${fila.id}`;
    desplegable.appendChild(id);
  }

  return desplegable;
}

const COLUMNAS_PERSONA = [
  { titulo: "Persona", saca: (p) => p.nombre || "—" },
  { titulo: "Consultas", saca: (p) => numero(p.consultas) },
  { titulo: "Tokens", saca: (p) => numero(p.tokens) },
  { titulo: "Costo", saca: (p) => dinero(p.costo, 4) },
  { titulo: "Cobrado", saca: (p) => dinero(p.cobrado, 4) },
];

function llenarModelos(modelos) {
  const selector = $c("filtro-modelo");
  const elegido = selector.value;
  // Se reconstruye porque puede aparecer un modelo nuevo entre cargas.
  selector.innerHTML = '<option value="todos">Todos</option>';
  for (const modelo of modelos) {
    const opcion = document.createElement("option");
    opcion.value = modelo;
    opcion.textContent = modelo;
    selector.appendChild(opcion);
  }
  selector.value = modelos.includes(elegido) ? elegido : "todos";
}

function pintarResumen(totales) {
  const tarjetas = [
    {
      etiqueta: "Costo por minuto hablando",
      valor: dinero(totales.costo_por_minuto_voz, 4),
      pie: totales.tokens_por_minuto_voz
        ? `${numero(totales.tokens_por_minuto_voz)} tokens/min`
        : "sin sesiones de voz todavia",
      destacada: true,
    },
    {
      etiqueta: "Gasto total",
      valor: dinero(totales.costo, 4),
      pie: `${numero(totales.consultas)} consultas`,
    },
    {
      etiqueta: "Tokens",
      valor: numero(totales.tokens),
      pie: "entrada + salida",
    },
    {
      etiqueta: "Minutos de voz",
      valor: totales.minutos_voz ? totales.minutos_voz.toFixed(1) : "0",
      pie: dinero(totales.costo_voz, 4) + " en voz",
    },
  ];

  $c("resumen-consumo").innerHTML = "";
  const rejilla = document.createElement("div");
  rejilla.className = "tarjetas";

  for (const t of tarjetas) {
    const tarjeta = document.createElement("div");
    tarjeta.className = "tarjeta" + (t.destacada ? " destacada" : "");
    tarjeta.innerHTML = `
      <span class="tarjeta-etiqueta"></span>
      <strong class="tarjeta-valor"></strong>
      <span class="tarjeta-pie"></span>`;
    tarjeta.querySelector(".tarjeta-etiqueta").textContent = t.etiqueta;
    tarjeta.querySelector(".tarjeta-valor").textContent = t.valor;
    tarjeta.querySelector(".tarjeta-pie").textContent = t.pie;
    rejilla.appendChild(tarjeta);
  }
  $c("resumen-consumo").appendChild(rejilla);
}

const COLUMNAS = [
  { titulo: "Modelo", saca: (f) => f.modelo },
  { titulo: "Modo", saca: (f) => f.modo },
  { titulo: "Consultas", saca: (f) => numero(f.consultas) },
  { titulo: "Tokens", saca: (f) => numero(f.tokens) },
  { titulo: "Costo", saca: (f) => dinero(f.costo, 4) },
  { titulo: "$/consulta", saca: (f) => dinero(f.costo_por_consulta, 5) },
  { titulo: "$/minuto", saca: (f) => dinero(f.costo_por_minuto, 4) },
  { titulo: "$/segundo", saca: (f) => dinero(f.costo_por_segundo, 6) },
  { titulo: "Tokens/min", saca: (f) => numero(f.tokens_por_minuto) },
  { titulo: "Tokens/seg", saca: (f) => (f.tokens_por_segundo ?? "—") },
  { titulo: "Audio in", saca: (f) => numero(f.entrada_audio) },
  { titulo: "Audio out", saca: (f) => numero(f.salida_audio) },
  { titulo: "Texto in", saca: (f) => numero(f.entrada_texto) },
  { titulo: "Texto out", saca: (f) => numero(f.salida_texto) },
  { titulo: "Imagen in", saca: (f) => numero(f.entrada_imagen || 0) },
  { titulo: "Cache", saca: (f) => numero(f.cache_texto + f.cache_audio + (f.cache_imagen || 0)) },
];

function pintarPorModelo(filas, precios) {
  const destino = $c("tabla-consumo");
  destino.innerHTML = "<h3>Por modelo</h3>";

  if (!filas.length) {
    destino.innerHTML += '<p class="vacio">Nada registrado en este periodo.</p>';
    return;
  }

  destino.appendChild(tablaDe(COLUMNAS, filas));

  // Avisar si algun precio no esta confirmado: el costo seria orientativo.
  const dudosos = filas
    .map((f) => f.modelo)
    .filter((m) => precios[m] && precios[m].confirmado === false);

  if (dudosos.length) {
    const aviso = document.createElement("p");
    aviso.className = "nota-precio";
    aviso.textContent =
      `Precio estimado para ${[...new Set(dudosos)].join(", ")}. ` +
      "Ajustalo en data/precios.json si no cuadra con tu factura.";
    destino.appendChild(aviso);
  }

  const faltantes = filas.map((f) => f.modelo).filter((m) => !precios[m]);
  if (faltantes.length) {
    const aviso = document.createElement("p");
    aviso.className = "resultado-prueba mal";
    aviso.textContent =
      `Sin precio para ${[...new Set(faltantes)].join(", ")}: ` +
      "su costo sale en cero. Agregalo en data/precios.json.";
    destino.appendChild(aviso);
  }
}

const COLUMNAS_DETALLE = [
  { titulo: "Cuando", saca: (r) => (r.cuando || "").replace("T", " ").slice(5) },
  { titulo: "Modo", saca: (r) => r.modo },
  // Para ver si lo que entra por un reloj se esta reconociendo como tal.
  { titulo: "Desde", saca: (r) => r.dispositivo || "—" },
  { titulo: "Modelo", saca: (r) => r.modelo },
  { titulo: "Tokens", saca: (r) => numero(r.tokens) },
  { titulo: "Costo", saca: (r) => dinero(r.costo, 6) },
  { titulo: "Segundos", saca: (r) => (r.segundos ?? "—") },
];

function pintarDetalle(registros) {
  const destino = $c("detalle-consumo");
  destino.innerHTML = "";
  if (!registros.length) return;

  const detalle = document.createElement("details");
  const resumen = document.createElement("summary");
  resumen.textContent = `Detalle por consulta (${registros.length})`;
  detalle.append(resumen, tablaDe(COLUMNAS_DETALLE, registros));
  destino.appendChild(detalle);
}

function tablaDe(columnas, filas) {
  const envoltorio = document.createElement("div");
  envoltorio.className = "tabla-scroll";

  const tabla = document.createElement("table");

  const cabecera = document.createElement("thead");
  const filaCabecera = document.createElement("tr");
  for (const columna of columnas) {
    const celda = document.createElement("th");
    celda.textContent = columna.titulo;
    filaCabecera.appendChild(celda);
  }
  cabecera.appendChild(filaCabecera);

  const cuerpo = document.createElement("tbody");
  for (const fila of filas) {
    const tr = document.createElement("tr");
    for (const columna of columnas) {
      const celda = document.createElement("td");
      celda.textContent = columna.saca(fila);
      tr.appendChild(celda);
    }
    cuerpo.appendChild(tr);
  }

  tabla.append(cabecera, cuerpo);
  envoltorio.appendChild(tabla);
  return envoltorio;
}

// --------------------------------------------------------------------------
// Controles
// --------------------------------------------------------------------------

for (const id of ["filtro-periodo", "filtro-modo", "filtro-modelo"]) {
  $c(id).addEventListener("change", cargarConsumo);
}

$c("btn-refrescar-consumo").addEventListener("click", cargarConsumo);
$c("btn-cerrar-consumo").addEventListener("click", () => {
  panelConsumo.hidden = true;
});

$c("btn-borrar-consumo").addEventListener("click", async () => {
  if (!(await confirmar("¿Borrar todo el historial de consumo?", { si: "Borrar", peligro: true }))) return;
  await fetch("/api/consumo", { method: "DELETE" });
  cargarConsumo();
});
