# pdf.js (vendorizado)

pdfjs-dist 4.10.38, build `legacy/build` (ESM), para que corra en el WebView de Android
del APK y en navegadores algo viejos. Se copiaron `pdf.min.mjs`, `pdf.worker.min.mjs`,
la licencia (Apache 2.0) y las carpetas `standard_fonts/` y `cmaps/` (sin ellas, los PDF que
no traen sus letras dentro, como las cotizaciones de JH, salen con cuadritos). Lo usa `web/visor.js` para mostrar cotizaciones y fichas.

Para actualizar: `pnpm add pdfjs-dist@<version>` en una carpeta aparte y copiar esos dos
archivos de `node_modules/pdfjs-dist/legacy/build/`, `standard_fonts/`, `cmaps/` y `LICENSE`.
