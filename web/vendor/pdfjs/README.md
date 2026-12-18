# pdf.js (vendorizado)

pdfjs-dist 4.10.38, build `legacy/build` (ESM), para que corra en el WebView de Android
del APK y en navegadores algo viejos. Solo se copiaron `pdf.min.mjs`, `pdf.worker.min.mjs`
y la licencia (Apache 2.0). Lo usa `web/visor.js` para mostrar cotizaciones y fichas.

Para actualizar: `pnpm add pdfjs-dist@<version>` en una carpeta aparte y copiar esos tres
archivos de `node_modules/pdfjs-dist/legacy/build/` (y `LICENSE`).
