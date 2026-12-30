/* El archivo que se adjunta en el chat escrito: foto, PDF, Excel o Word.

   Aqui se prepara y se dibuja; quien decide de verdad si vale (por lo que el archivo es, no
   por su nombre) es el servidor: backend/chat_archivos.py. */

import { prepararImagen } from "./imagen.js";

const MB = 1024 * 1024;
const MAX_DOCUMENTO = 10 * MB;
const LADO_FOTO = 2048;                       // para leer una factura entera
const MAX_FOTO_EN_TEXTO = 6 * MB;             // en base64: unos 4.5 MB de foto (el tope del servidor es 5)
const EXTENSIONES = { pdf: "pdf", xlsx: "xlsx", docx: "docx" };
const NOMBRES = { foto: "Foto", pdf: "PDF", xlsx: "Excel", docx: "Word" };

// Con los tipos MIME ademas de la extension: el selector de Android solo mira los tipos.
export const ACEPTA = [
  "image/*", ".pdf", "application/pdf",
  ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
].join(",");

function aBlob(url) {
  const binario = atob(url.slice(url.indexOf(",") + 1));
  const bytes = new Uint8Array(binario.length);
  for (let i = 0; i < binario.length; i++) bytes[i] = binario.charCodeAt(i);
  return new Blob([bytes], { type: "image/jpeg" });
}

/** { nombre, clase, tamano, contenido, url? } o un Error que se le puede mostrar a la persona. */
export async function prepararArchivo(archivo) {
  const nombre = archivo.name || "foto.jpg";
  const extension = nombre.includes(".") ? nombre.split(".").pop().toLowerCase() : "";

  if (archivo.type.startsWith("image/")) {
    let url;
    try {
      ({ url } = await prepararImagen(archivo, MAX_FOTO_EN_TEXTO, LADO_FOTO));
    } catch {
      throw new Error("No pude abrir esa foto. Prueba con otra o con una captura de pantalla.");
    }
    const contenido = aBlob(url);
    return { nombre: `${nombre.replace(/\.[^.]*$/, "") || "foto"}.jpg`, clase: "foto", tamano: contenido.size, contenido, url };
  }

  const clase = EXTENSIONES[extension] || (archivo.type === "application/pdf" ? "pdf" : "");
  if (extension === "doc" || extension === "xls") {
    throw new Error("Ese Word o Excel es de los viejos. Guárdalo como .docx o .xlsx y mándamelo.");
  }
  if (!clase) throw new Error("Ese tipo de archivo no lo leo. Puedo con fotos, PDF, Excel (.xlsx) y Word (.docx).");
  if (!archivo.size) throw new Error("Ese archivo está vacío.");
  if (archivo.size > MAX_DOCUMENTO) throw new Error(`Ese archivo es muy grande: el tope es ${MAX_DOCUMENTO / MB} MB.`);
  return { nombre, clase, tamano: archivo.size, contenido: archivo };
}

export function pesoCorto(bytes) {
  if (!bytes) return "";
  return bytes < MB ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / MB).toFixed(1)} MB`;
}

const DIBUJO = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.9" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 3h7l5 5v13H7zM14 3v5h5"/></svg>';

/** El archivo en una tarjeta: su icono (o la foto), el nombre y que es. */
export function tarjetaDeArchivo({ nombre, clase, tamano, url }) {
  const tarjeta = document.createElement("div");
  tarjeta.className = "archivo-tarjeta";
  const icono = document.createElement("span");
  icono.className = "archivo-icono";
  if (url) {
    const foto = document.createElement("img");
    foto.src = url;
    foto.alt = "";
    icono.append(foto);
  } else {
    icono.innerHTML = DIBUJO;
  }
  const datos = document.createElement("span");
  datos.className = "archivo-datos";
  const titulo = document.createElement("strong");
  titulo.textContent = nombre;
  const detalle = document.createElement("small");
  detalle.textContent = [NOMBRES[clase] || "Archivo", pesoCorto(tamano)].filter(Boolean).join(" · ");
  datos.append(titulo, detalle);
  tarjeta.append(icono, datos);
  return tarjeta;
}

/** Tu burbuja con el archivo y, si escribiste algo, el texto debajo. Las fotos recien mandadas se
    ven (y se abren en el visor); al volver a entrar queda la tarjeta: el archivo no se guarda. */
export function burbujaDeArchivo(burbuja, archivo, mensaje, alCargar = null) {
  const nodo = burbuja(archivo.url ? "usuario imagen" : "usuario con-archivo");
  if (archivo.url) {
    const foto = document.createElement("img");
    foto.src = archivo.url;
    foto.alt = archivo.nombre;
    if (alCargar) foto.onload = () => alCargar();
    nodo.append(foto);
  } else {
    nodo.append(tarjetaDeArchivo(archivo));
  }
  if (mensaje) {
    const texto = document.createElement("p");
    texto.className = "archivo-texto";
    texto.textContent = mensaje;
    nodo.append(texto);
  }
  alCargar?.();
  return nodo;
}
