/* Panel de fuentes de datos: alta, prueba de conexion, esquema y consola SQL.

   Los formularios no estan escritos a mano: se dibujan a partir de
   /api/fuentes/tipos, asi que agregar un motor en el backend lo hace aparecer
   aqui sin tocar este archivo. */
import { confirmar, pedir as pedirTexto } from "/dialogo.js";

const $$ = (id) => document.getElementById(id);

let TIPOS = {};
let editando = null;   // id de la fuente en edicion, o null si es nueva

const panel = $$("panel-fuentes");
const lista = $$("lista-fuentes");
const formulario = $$("form-fuente");
const camposContenedor = $$("campos-fuente");
const resultadoPrueba = $$("resultado-prueba");

// --------------------------------------------------------------------------
// Carga y listado
// --------------------------------------------------------------------------

export async function abrirPanelFuentes() {
  panel.hidden = false;
  if (!Object.keys(TIPOS).length) {
    TIPOS = await (await fetch("/api/fuentes/tipos")).json();
    llenarSelectorDeTipo();
  }
  await refrescarLista();
}

function llenarSelectorDeTipo() {
  const selector = $$("tipo-fuente");
  selector.innerHTML = "";
  for (const [clave, definicion] of Object.entries(TIPOS)) {
    const opcion = document.createElement("option");
    opcion.value = clave;
    opcion.textContent = definicion.etiqueta;
    selector.appendChild(opcion);
  }
  selector.addEventListener("change", () => dibujarCampos(selector.value));
  dibujarCampos(selector.value);
}

async function refrescarLista() {
  const { fuentes } = await (await fetch("/api/fuentes")).json();

  if (!fuentes.length) {
    lista.innerHTML =
      '<p class="vacio">No hay fuentes conectadas. Agrega una abajo.</p>';
    return;
  }

  lista.innerHTML = "";
  for (const fuente of fuentes) {
    lista.appendChild(tarjetaDeFuente(fuente));
  }
}

function tarjetaDeFuente(fuente) {
  const tarjeta = document.createElement("div");
  tarjeta.className = "fuente" + (fuente.activa ? "" : " inactiva");

  const cabecera = document.createElement("div");
  cabecera.className = "fuente-cabecera";

  const titulo = document.createElement("div");
  titulo.className = "fuente-titulo";
  titulo.textContent = fuente.nombre;

  const etiquetas = document.createElement("div");
  etiquetas.className = "fuente-etiquetas";
  etiquetas.append(
    chip(TIPOS[fuente.tipo]?.etiqueta || fuente.tipo, "tipo"),
    chip(fuente.solo_lectura ? "solo lectura" : "escritura",
         fuente.solo_lectura ? "ok" : "alerta"),
  );
  if (!fuente.activa) etiquetas.appendChild(chip("desactivada", "apagado"));
  else if (fuente.para_jarvis === false) etiquetas.appendChild(chip("apagada para Jarvis", "apagado"));

  cabecera.append(titulo, etiquetas);

  const destino = document.createElement("div");
  destino.className = "fuente-destino";
  destino.textContent = describir(fuente);

  const acciones = document.createElement("div");
  acciones.className = "fuente-acciones";
  acciones.append(...[
    boton("Probar", () => probarGuardada(fuente, estado)),
    boton("Tablas", () => verEsquema(fuente.id, estado)),
    // Supabase por MCP no acepta consultas con variables: sin accesos directos.
    fuente.tipo === "supabase" ? null : boton("Accesos directos", () => verAccesos(fuente, estado)),
    boton("Consultar", () => abrirConsola(fuente)),
    boton("Editar", () => cargarEnFormulario(fuente)),
    boton("Borrar", async () => {
      if (!(await confirmar(`¿Borrar la fuente «${fuente.nombre}»?`, { si: "Borrar", peligro: true }))) return;
      await fetch(`/api/fuentes/${fuente.id}`, { method: "DELETE" });
      refrescarLista();
    }, "peligro"),
  ].filter(Boolean));

  const estado = document.createElement("div");
  estado.className = "fuente-estado";

  tarjeta.append(cabecera, destino, acciones, estado);
  return tarjeta;
}

function describir(fuente) {
  const c = fuente.config || {};
  if (fuente.tipo === "supabase") {
    return `proyecto ${c.project_ref || "?"}${c.url ? " · conexion directa" : " · via MCP"}`;
  }
  if (c.url) return "cadena de conexion";
  const instancia = c.instancia ? `\\${c.instancia}` : "";
  return `${c.usuario || "?"}@${c.host || "?"}${instancia}:${c.puerto || "?"}/${c.base || "?"}`;
}

function chip(texto, clase) {
  const nodo = document.createElement("span");
  nodo.className = `chip chip-${clase}`;
  nodo.textContent = texto;
  return nodo;
}

function boton(texto, alPulsar, clase = "") {
  const nodo = document.createElement("button");
  nodo.className = `boton-mini ${clase}`;
  nodo.textContent = texto;
  nodo.addEventListener("click", alPulsar);
  return nodo;
}

// --------------------------------------------------------------------------
// Formulario dinamico
// --------------------------------------------------------------------------

function dibujarCampos(tipo, valores = {}) {
  const definicion = TIPOS[tipo];
  camposContenedor.innerHTML = "";
  if (!definicion) return;

  const nota = document.createElement("p");
  nota.className = "ayuda-tipo";
  nota.textContent = definicion.descripcion;
  camposContenedor.appendChild(nota);

  for (const campo of definicion.campos) {
    const fila = document.createElement("div");
    fila.className = "campo";

    const etiqueta = document.createElement("label");
    etiqueta.textContent = campo.etiqueta + (campo.requerido ? " *" : "");
    etiqueta.htmlFor = `campo-${campo.nombre}`;

    let entrada;
    if (campo.tipo === "booleano") {
      entrada = document.createElement("input");
      entrada.type = "checkbox";
      entrada.checked = valores[campo.nombre] ?? campo.por_defecto;
      fila.classList.add("campo-casilla");
    } else {
      entrada = document.createElement("input");
      entrada.type = campo.tipo === "secreto" ? "password" : "text";
      if (campo.tipo === "numero") entrada.inputMode = "numeric";
      entrada.placeholder = campo.ejemplo || "";
      // Los secretos llegan enmascarados: se dejan vacios y solo se envian
      // si el usuario escribe uno nuevo.
      entrada.value = campo.tipo === "secreto"
        ? ""
        : (valores[campo.nombre] ?? campo.por_defecto ?? "");
      if (campo.tipo === "secreto" && valores[campo.nombre]) {
        entrada.placeholder = `guardado (${valores[campo.nombre]}) — deja vacio para conservarlo`;
      }
    }

    entrada.id = `campo-${campo.nombre}`;
    entrada.dataset.campo = campo.nombre;
    entrada.dataset.tipo = campo.tipo;

    fila.append(etiqueta, entrada);

    if (campo.ayuda) {
      const ayuda = document.createElement("small");
      ayuda.textContent = campo.ayuda;
      fila.appendChild(ayuda);
    }

    camposContenedor.appendChild(fila);
  }
}

function leerFormulario() {
  const config = {};
  for (const entrada of camposContenedor.querySelectorAll("[data-campo]")) {
    config[entrada.dataset.campo] =
      entrada.dataset.tipo === "booleano" ? entrada.checked : entrada.value.trim();
  }

  return {
    id: editando,
    nombre: $$("nombre-fuente").value.trim(),
    tipo: $$("tipo-fuente").value,
    notas: $$("notas-fuente").value.trim(),
    solo_lectura: $$("solo-lectura-fuente").checked,
    activa: $$("activa-fuente").checked,
    para_jarvis: $$("para-jarvis-fuente").checked,
    config,
  };
}

function cargarEnFormulario(fuente) {
  editando = fuente.id;
  $$("nombre-fuente").value = fuente.nombre;
  $$("tipo-fuente").value = fuente.tipo;
  $$("notas-fuente").value = fuente.notas || "";
  $$("solo-lectura-fuente").checked = fuente.solo_lectura;
  $$("activa-fuente").checked = fuente.activa;
  $$("para-jarvis-fuente").checked = fuente.para_jarvis !== false;
  dibujarCampos(fuente.tipo, fuente.config);

  $$("titulo-formulario").textContent = `Editando: ${fuente.nombre}`;
  $$("btn-cancelar-edicion").hidden = false;
  resultadoPrueba.textContent = "";
  formulario.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function limpiarFormulario() {
  editando = null;
  $$("nombre-fuente").value = "";
  $$("notas-fuente").value = "";
  $$("solo-lectura-fuente").checked = true;
  $$("activa-fuente").checked = true;
  $$("para-jarvis-fuente").checked = true;
  dibujarCampos($$("tipo-fuente").value);
  $$("titulo-formulario").textContent = "Agregar fuente";
  $$("btn-cancelar-edicion").hidden = true;
  resultadoPrueba.textContent = "";
  resultadoPrueba.className = "resultado-prueba";
}

// --------------------------------------------------------------------------
// Probar, guardar, explorar
// --------------------------------------------------------------------------

function mostrarResultado(nodo, resultado) {
  nodo.className = `resultado-prueba ${resultado.ok ? "bien" : "mal"}`;
  if (resultado.ok) {
    const partes = [`Conectado en ${resultado.latencia_ms} ms`];
    if (resultado.base) partes.push(`base "${resultado.base}"`);
    if (resultado.tablas != null) partes.push(`${resultado.tablas} tablas`);
    nodo.textContent = partes.join(" · ");
    if (resultado.version) nodo.title = resultado.version;
  } else {
    nodo.textContent = resultado.mensaje;
  }
}

$$("btn-probar-fuente").addEventListener("click", async () => {
  resultadoPrueba.className = "resultado-prueba";
  resultadoPrueba.textContent = "Probando...";
  const resultado = await (await fetch("/api/fuentes/probar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(leerFormulario()),
  })).json();
  mostrarResultado(resultadoPrueba, resultado);
});

async function probarGuardada(fuente, nodo) {
  nodo.className = "fuente-estado";
  nodo.textContent = "Probando...";
  const resultado = await (await fetch("/api/fuentes/probar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: fuente.id, tipo: fuente.tipo, config: {} }),
  })).json();
  nodo.className = `fuente-estado ${resultado.ok ? "bien" : "mal"}`;
  nodo.textContent = resultado.ok
    ? `Conectado en ${resultado.latencia_ms} ms${resultado.tablas != null ? ` · ${resultado.tablas} tablas` : ""}`
    : resultado.mensaje;
}

formulario.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const respuesta = await fetch("/api/fuentes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(leerFormulario()),
  });
  const datos = await respuesta.json();

  if (!respuesta.ok) {
    resultadoPrueba.className = "resultado-prueba mal";
    resultadoPrueba.textContent = datos.error || "No se pudo guardar.";
    return;
  }

  limpiarFormulario();
  await refrescarLista();
});

$$("btn-cancelar-edicion").addEventListener("click", limpiarFormulario);
$$("btn-cerrar-fuentes").addEventListener("click", () => { panel.hidden = true; });

// Vista ampliada: el panel ocupa casi toda la pantalla, con el contenido
// centrado, para trabajar las tablas y los datos con holgura. Se recuerda.
const botonAmpliar = $$("btn-ampliar-fuentes");
function aplicarAmpliado(ampliado) {
  panel.classList.toggle("panel-ampliado", ampliado);
  botonAmpliar.textContent = ampliado ? "⤡" : "⤢";
  botonAmpliar.title = ampliado ? "Reducir" : "Ampliar (pantalla completa)";
  botonAmpliar.setAttribute("aria-label", ampliado ? "Reducir" : "Ampliar");
}
try {
  if (localStorage.getItem("fuentes-ampliado") === "1") aplicarAmpliado(true);
} catch { /* sin localStorage, arranca reducido */ }
botonAmpliar.addEventListener("click", () => {
  const ampliado = !panel.classList.contains("panel-ampliado");
  aplicarAmpliado(ampliado);
  try { localStorage.setItem("fuentes-ampliado", ampliado ? "1" : "0"); } catch { /* da igual */ }
});

// Muestra de datos de una tabla, en grilla horizontal como en SQL. Se carga la
// primera vez que se abre, no antes: no tiene sentido traer filas de todas las
// tablas al desplegar el esquema.
function bloqueDatos(id, tabla, columnasFallback) {
  const det = document.createElement("details");
  det.className = "datos-muestra";
  det.innerHTML = "<summary>Ver datos</summary>";
  const cont = document.createElement("div");
  cont.className = "datos-scroll";
  det.appendChild(cont);

  let cargado = false;
  det.addEventListener("toggle", async () => {
    if (!det.open || cargado) return;
    cargado = true;
    cont.textContent = "Cargando…";
    try {
      const url = `/api/fuentes/${id}/muestra?tabla=${encodeURIComponent(tabla)}&limite=20`;
      const r = await fetch(url);
      const b = await r.json();
      if (!r.ok) throw new Error(b.error || "No se pudieron leer los datos.");
      cont.innerHTML = "";
      cont.appendChild(gridDatos(b.columnas || columnasFallback, b.filas || []));
    } catch (e) {
      cont.className = "datos-scroll mal";
      cont.textContent = e.message;
      cargado = false; // permite reintentar cerrando y abriendo
    }
  });
  return det;
}

// Tabla HTML con las columnas como encabezado y las filas debajo, igual que el
// resultado de una consulta. Scrollea en horizontal si hay muchas columnas.
function gridDatos(columnas, filas) {
  const cols = filas[0] ? Object.keys(filas[0]) : (columnas || []);
  const t = document.createElement("table");
  t.className = "grid-sql";

  const thead = t.createTHead();
  const trh = thead.insertRow();
  for (const c of cols) {
    const th = document.createElement("th");
    th.textContent = c;
    trh.appendChild(th);
  }

  const tb = t.createTBody();
  if (!filas.length) {
    const tr = tb.insertRow();
    const td = tr.insertCell();
    td.colSpan = cols.length || 1;
    td.className = "grid-vacio";
    td.textContent = "(sin filas)";
    return t;
  }
  for (const fila of filas) {
    const tr = tb.insertRow();
    for (const c of cols) {
      const td = tr.insertCell();
      const v = fila[c];
      if (v == null) { td.textContent = "NULL"; td.className = "grid-nulo"; }
      else td.textContent = typeof v === "object" ? JSON.stringify(v) : String(v);
    }
  }
  return t;
}

async function verEsquema(id, nodo) {
  nodo.className = "fuente-estado";
  nodo.textContent = "Leyendo esquema...";
  const datos = await (await fetch(`/api/fuentes/${id}/esquema`)).json();

  if (datos.error) {
    nodo.className = "fuente-estado mal";
    nodo.textContent = datos.error;
    return;
  }

  nodo.className = "fuente-estado";
  nodo.innerHTML = "";
  const detalle = document.createElement("details");
  detalle.open = true;

  const resumen = document.createElement("summary");
  const numActivas = datos.tablas.filter((t) => t.activa).length;
  resumen.textContent = `${datos.tablas.length} tablas · ${numActivas} activas`;
  detalle.appendChild(resumen);

  const ayuda = document.createElement("p");
  ayuda.className = "esquema-ayuda";
  ayuda.textContent =
    "Desactiva las tablas que Jarvis no debe usar. La leyenda le dice para qué " +
    "sirve cada una, así busca en la correcta.";
  detalle.appendChild(ayuda);

  // Indicador de guardado: se actualiza solo al cambiar algo, sin boton.
  const estado = document.createElement("span");
  estado.className = "guardado-estado";
  resumen.appendChild(estado);

  const controles = [];

  // Guarda TODO el estado (todas las tablas) cada vez que algo cambia. Se manda
  // completo porque el backend reemplaza el mapa: asi no se pierde el resto.
  let temporizador = null;
  async function guardarTablas() {
    estado.textContent = " · guardando…";
    estado.className = "guardado-estado guardando";
    const tablas = {};
    for (const c of controles) {
      tablas[c.tabla] = {
        activa: c.check.checked,
        leyenda: c.leyenda.value.trim(),
        columnas: c.columnas(),
        reglas: c.reglas.value.trim(),
      };
    }
    try {
      const r = await fetch(`/api/fuentes/${id}/tablas`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tablas }),
      });
      const res = await r.json();
      if (res.ok) {
        estado.textContent = " · guardado ✓";
        estado.className = "guardado-estado ok";
      } else {
        estado.textContent = " · " + (res.error || "error");
        estado.className = "guardado-estado mal";
      }
    } catch {
      estado.textContent = " · error de red";
      estado.className = "guardado-estado mal";
    }
    const act = Object.values(tablas).filter((t) => t.activa).length;
    resumen.firstChild.textContent = `${datos.tablas.length} tablas · ${act} activas`;
  }
  // Pequeña espera para no guardar en cada tecla mientras se escribe la leyenda.
  function guardarPronto() {
    clearTimeout(temporizador);
    temporizador = setTimeout(guardarTablas, 600);
  }

  const cuerpo = document.createElement("div");
  cuerpo.className = "esquema-tablas";
  for (const tabla of datos.tablas) {
    const fila = document.createElement("div");
    fila.className = "esquema-tabla" + (tabla.activa ? "" : " apagada");

    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = tabla.activa;
    check.title = "Activar o desactivar esta tabla";
    check.addEventListener("change", () => {
      fila.classList.toggle("apagada", !check.checked);
      guardarTablas(); // el check guarda de inmediato
    });

    const nombre = document.createElement("strong");
    nombre.textContent = tabla.tabla;

    const cab = document.createElement("label");
    cab.className = "esquema-tabla-cab";
    cab.append(check, nombre);
    if (tabla.filas != null) {
      const cnt = document.createElement("span");
      cnt.className = "tabla-filas" + (tabla.filas > 50000 ? " grande" : "");
      cnt.textContent = tabla.filas.toLocaleString("es") + " filas";
      if (tabla.filas > 50000) cnt.title = "Muy grande: Jarvis la consulta con SQL agregado, no por búsqueda de texto";
      cab.append(cnt);
    }

    const leyenda = document.createElement("input");
    leyenda.type = "text";
    leyenda.className = "leyenda-tabla";
    leyenda.placeholder = "Leyenda: para qué sirve (ej. saldos y deudas de clientes)";
    leyenda.value = tabla.leyenda || "";
    // Guarda al salir del campo o al dejar de escribir un momento.
    leyenda.addEventListener("blur", guardarTablas);
    leyenda.addEventListener("input", guardarPronto);

    const dicc = document.createElement("details");
    dicc.className = "diccionario";
    const tieneAlgo = Object.keys(tabla.columnas_significado || {}).length || tabla.reglas;
    dicc.innerHTML = `<summary>Diccionario${tieneAlgo ? " ✓" : ""}</summary>`;

    const nombresColumnas = String(tabla.columnas).split(",").map((c) => c.trim().split(" ")[0]).filter(Boolean);
    const filasCol = document.createElement("div");
    filasCol.className = "diccionario-columnas";
    const camposCol = {};
    for (const col of nombresColumnas) {
      const etiqueta = document.createElement("label");
      etiqueta.textContent = col;
      const campo = document.createElement("input");
      campo.type = "text";
      campo.placeholder = "Qué significa (opcional)";
      campo.value = (tabla.columnas_significado || {})[col] || "";
      campo.addEventListener("input", guardarPronto);
      campo.addEventListener("blur", guardarTablas);
      camposCol[col] = campo;
      filasCol.append(etiqueta, campo);
    }

    const reglas = document.createElement("textarea");
    reglas.rows = 3;
    reglas.placeholder = "Reglas: cómo se cuenta o filtra (ej. un cliente activo es Estado = 'A')";
    reglas.value = tabla.reglas || "";
    reglas.addEventListener("input", guardarPronto);
    reglas.addEventListener("blur", guardarTablas);

    const proponer = boton("Proponer con IA", async () => {
      proponer.disabled = true;
      proponer.textContent = "Pensando…";
      try {
        const r = await fetch(`/api/fuentes/${id}/tablas/${encodeURIComponent(tabla.tabla)}/proponer`, { method: "POST" });
        const b = await r.json();
        if (!r.ok) throw new Error(b.error || "No se pudo proponer");
        if (!leyenda.value) leyenda.value = b.leyenda;
        for (const [col, texto] of Object.entries(b.columnas || {})) {
          if (camposCol[col] && !camposCol[col].value) camposCol[col].value = texto;
        }
        if (!reglas.value) reglas.value = b.reglas;
        estado.textContent = " · borrador de la IA: revisalo; se guarda al salir de un campo";
      } catch (e) {
        estado.textContent = " · " + e.message;
      } finally {
        proponer.disabled = false;
        proponer.textContent = "Proponer con IA";
      }
    });

    dicc.append(proponer, filasCol, reglas);

    const datos = bloqueDatos(id, tabla.tabla, nombresColumnas);

    fila.append(cab, leyenda, dicc, datos);
    cuerpo.appendChild(fila);
    controles.push({
      tabla: tabla.tabla, check, leyenda, reglas,
      columnas: () => Object.fromEntries(
        Object.entries(camposCol).map(([c, campo]) => [c, campo.value.trim()]).filter(([, v]) => v)),
    });
  }
  detalle.appendChild(cuerpo);

  nodo.appendChild(detalle);
}

// --------------------------------------------------------------------------
// Consola SQL
// --------------------------------------------------------------------------

const consola = $$("consola-sql");
let fuenteEnConsola = null;

function abrirConsola(fuente) {
  fuenteEnConsola = fuente;
  consola.hidden = false;
  $$("consola-titulo").textContent = `Consultar: ${fuente.nombre}`;
  $$("consola-nota").textContent = fuente.solo_lectura
    ? "Solo lectura: unicamente SELECT."
    : "Esta fuente permite escritura. Cuidado.";
  $$("consola-salida").innerHTML = "";
  $$("consola-sql-texto").focus();
}

$$("btn-cerrar-consola").addEventListener("click", () => { consola.hidden = true; });

$$("btn-ejecutar-sql").addEventListener("click", ejecutarSql);
$$("consola-sql-texto").addEventListener("keydown", (evento) => {
  if (evento.key === "Enter" && (evento.ctrlKey || evento.metaKey)) ejecutarSql();
});

async function ejecutarSql() {
  const sql = $$("consola-sql-texto").value.trim();
  const salida = $$("consola-salida");
  if (!sql || !fuenteEnConsola) return;

  salida.innerHTML = '<p class="vacio">Ejecutando...</p>';

  const inicio = performance.now();
  const respuesta = await fetch(`/api/fuentes/${fuenteEnConsola.id}/consultar`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sql }),
  });
  const datos = await respuesta.json();
  const tardanza = Math.round(performance.now() - inicio);

  if (datos.error) {
    salida.innerHTML = "";
    const error = document.createElement("p");
    error.className = "resultado-prueba mal";
    error.textContent = datos.error;
    salida.appendChild(error);
    return;
  }

  if (!datos.filas.length) {
    salida.innerHTML = `<p class="vacio">Sin resultados (${tardanza} ms)</p>`;
    return;
  }

  salida.innerHTML = "";
  const meta = document.createElement("p");
  meta.className = "consola-meta";
  meta.textContent = `${datos.total} filas · ${tardanza} ms`;
  salida.appendChild(meta);
  salida.appendChild(tabla(datos.filas));
}

function tabla(filas) {
  const envoltorio = document.createElement("div");
  envoltorio.className = "tabla-scroll";

  const tabla = document.createElement("table");
  const columnas = Object.keys(filas[0]);

  const cabecera = document.createElement("thead");
  const filaCabecera = document.createElement("tr");
  for (const columna of columnas) {
    const celda = document.createElement("th");
    celda.textContent = columna;
    filaCabecera.appendChild(celda);
  }
  cabecera.appendChild(filaCabecera);

  const cuerpo = document.createElement("tbody");
  for (const fila of filas) {
    const tr = document.createElement("tr");
    for (const columna of columnas) {
      const celda = document.createElement("td");
      const valor = fila[columna];
      celda.textContent =
        valor === null ? "—"
        : typeof valor === "object" ? JSON.stringify(valor)
        : String(valor);
      if (valor === null) celda.className = "nulo";
      tr.appendChild(celda);
    }
    cuerpo.appendChild(tr);
  }

  tabla.append(cabecera, cuerpo);
  envoltorio.appendChild(tabla);
  return envoltorio;
}

// --------------------------------------------------------------------------
// Accesos directos
// --------------------------------------------------------------------------

async function pedirJson(url, opciones = {}) {
  const r = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opciones });
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(datos.error || `Error ${r.status}`);
  return datos;
}

async function verAccesos(fuente, nodo) {
  nodo.className = "fuente-estado";
  nodo.innerHTML = "";
  const caja = document.createElement("div");
  caja.className = "accesos";
  caja.innerHTML = `
    <h4>Accesos directos</h4>
    <p class="esquema-ayuda">Escribí una pregunta frecuente. Jarvis arma la consulta, la prueba y te muestra el resultado. Si está bien, guardala.</p>
    <div class="acceso-nuevo">
      <input type="text" class="acceso-pregunta" placeholder="Ej.: ¿Cuántas ventas se hicieron hoy?">
      <button class="boton-texto acceso-proponer">Proponer</button>
    </div>
    <div class="acceso-borrador"></div>
    <div class="acceso-lista"></div>`;
  nodo.appendChild(caja);
  const pregunta = caja.querySelector(".acceso-pregunta");
  const borrador = caja.querySelector(".acceso-borrador");
  caja.querySelector(".acceso-proponer").onclick = () => proponerAcceso(fuente, pregunta.value, borrador, caja);
  await listarAccesos(fuente, caja);
}

async function listarAccesos(fuente, caja) {
  const lista = caja.querySelector(".acceso-lista");
  const { accesos } = await pedirJson(`/api/fuentes/${fuente.id}/accesos`);
  lista.innerHTML = accesos.length ? "" : '<p class="vacio">Todavía no hay accesos directos.</p>';
  for (const a of accesos) {
    const fila = document.createElement("div");
    fila.className = "acceso" + (a.activo ? "" : " apagado");
    const vars = Object.keys(a.parametros).join(", ");
    fila.innerHTML = `<strong></strong> <code></code><p></p>`;
    fila.querySelector("strong").textContent = a.id;
    fila.querySelector("code").textContent = vars ? `(${vars})` : "";
    fila.querySelector("p").textContent = a.descripcion + (a.ultimo_error ? ` — con error: ${a.ultimo_error}` : "");
    if (a.ultimo_error) fila.classList.add("con-error");
    const salida = document.createElement("div");
    fila.append(
      boton("Probar", async () => {
        const valores = {};
        for (const [n, s] of Object.entries(a.parametros)) {
          const v = await pedirTexto(`${n} (${s.tipo}) — ${s.descripcion || ""}`, { valor: s.por_defecto ?? "", si: "Seguir" });
          if (v === null) return;
          valores[n] = v;
        }
        const r = await pedirJson(`/api/accesos/${a.id}/probar`, { method: "POST", body: JSON.stringify({ parametros: valores }) });
        salida.innerHTML = "";
        salida.appendChild(r.error ? Object.assign(document.createElement("p"), { className: "mal", textContent: r.error }) : tabla(r.filas));
      }),
      // Editar: la IA la rehace partiendo de la guardada; despues se puede tocar la consulta a mano y guardar.
      boton("Editar", () => proponerAcceso(fuente, a.pregunta || a.descripcion, caja.querySelector(".acceso-borrador"), caja,
        "Mantene el mismo nombre y la misma idea; mejorala solo si hace falta.", a)),
      boton(a.activo ? "Desactivar" : "Activar", async () => {
        await pedirJson(`/api/accesos/${a.id}`, { method: "PUT", body: JSON.stringify({ activo: !a.activo }) });
        listarAccesos(fuente, caja);
      }),
      boton("Borrar", async () => {
        if (!(await confirmar(`¿Borrar el acceso directo ${a.id}?`, { si: "Borrar", peligro: true }))) return;
        await pedirJson(`/api/accesos/${a.id}`, { method: "DELETE" });
        listarAccesos(fuente, caja);
      }, "peligro"),
      salida,
    );
    lista.appendChild(fila);
  }
}

async function proponerAcceso(fuente, pregunta, borrador, caja, correccion = "", anterior = null) {
  if (!pregunta.trim()) return;
  borrador.innerHTML = '<p class="vacio">Pensando la consulta…</p>';
  let r;
  try {
    r = await pedirJson(`/api/fuentes/${fuente.id}/accesos/proponer`, {
      method: "POST", body: JSON.stringify({ pregunta, correccion, anterior }),
    });
  } catch (e) {
    borrador.innerHTML = "";
    borrador.appendChild(Object.assign(document.createElement("p"), { className: "mal", textContent: e.message }));
    return;
  }
  const p = r.propuesta;
  borrador.innerHTML = `
    <div class="acceso-propuesta">
      <label>Nombre <input class="ap-id"></label>
      <label>Qué responde <textarea class="ap-desc" rows="2"></textarea></label>
      <label>Consulta <textarea class="ap-sql" rows="5" spellcheck="false"></textarea></label>
      <p class="ap-vars"></p>
      <div class="ap-resultado"></div>
      <div class="ap-acciones">
        <input class="ap-correccion" placeholder="¿Algo para corregir? Ej.: solo las facturas no anuladas">
        <button class="boton-texto ap-rehacer">Rehacer</button>
        <button class="boton-texto ap-guardar">Guardar</button>
      </div>
    </div>`;
  borrador.querySelector(".ap-id").value = p.id || "";
  borrador.querySelector(".ap-desc").value = p.descripcion || "";
  borrador.querySelector(".ap-sql").value = p.sql || "";
  const vars = Object.entries(p.parametros || {}).map(([n, s]) => `${n} (${s.tipo}, ej. ${s.por_defecto})`).join(" · ");
  borrador.querySelector(".ap-vars").textContent = vars ? `Variables: ${vars}` : "Sin variables";
  const res = borrador.querySelector(".ap-resultado");
  res.appendChild(r.error
    ? Object.assign(document.createElement("p"), { className: "mal", textContent: r.error })
    : tabla(r.resultado));
  borrador.querySelector(".ap-rehacer").onclick = () => proponerAcceso(
    fuente, pregunta, borrador, caja, borrador.querySelector(".ap-correccion").value, p);
  const guardar = borrador.querySelector(".ap-guardar");
  guardar.disabled = Boolean(r.error);
  guardar.onclick = async () => {
    try {
      await pedirJson(`/api/fuentes/${fuente.id}/accesos`, { method: "POST", body: JSON.stringify({
        ...p, id: borrador.querySelector(".ap-id").value.trim(),
        descripcion: borrador.querySelector(".ap-desc").value.trim(),
        sql: borrador.querySelector(".ap-sql").value.trim(), pregunta,
      }) });
      borrador.innerHTML = '<p class="bien">Guardado. Jarvis ya lo usa.</p>';
      listarAccesos(fuente, caja);
    } catch (e) {
      res.prepend(Object.assign(document.createElement("p"), { className: "mal", textContent: e.message }));
    }
  };
}
