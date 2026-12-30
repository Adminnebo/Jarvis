// Pruebas de web/visor-ordenes.js (manejar el visor por voz y por chat) con un DOM y un visor de mentira.
import { test } from "node:test";
import assert from "node:assert/strict";
import { crearVisorDelChat, datosDe } from "../../web/visor-ordenes.js";

const foto = (n) => ({
  src: `https://ejemplo.test/${n}.png`, alt: n, matches: (s) => s === "img",
  closest: () => ({ cloneNode: () => ({ de: n, classList: { replace() {} }, querySelector: () => null, querySelectorAll: () => [] }) }),
});

function armar(nodos = [], { falla = false } = {}) {
  const visto = { abiertas: [], zoom: 1, abierto: false, puestas: [] };
  const visor = {
    visorAbierto: () => visto.abierto,
    abrirVisor: (d) => { visto.abierto = true; visto.zoom = 1; visto.abiertas.push(d.titulo); },
    cerrarVisor: () => { const estaba = visto.abierto; visto.abierto = false; return estaba; },
    zoomVisor: async (s) => {
      if (falla) return { error: true };
      const antes = visto.zoom;
      visto.zoom = Math.min(5, Math.max(1, s > 0 ? visto.zoom * 2 : s < 0 ? visto.zoom / 2 : visto.zoom));
      return { zoom: visto.zoom, antes };
    },
  };
  const conversacion = { querySelectorAll: () => nodos, addEventListener() {}, append: (n) => visto.puestas.push(n.de) };
  return { visto, nodos, chat: crearVisorDelChat(conversacion, { cargar: async () => visor }) };
}

test("sin fotos lo dice y no abre nada", async () => {
  const { chat, visto } = armar();
  assert.equal(chat.estado(), "nada");
  for (const a of ["abrir", "acercar", "mostrar"]) assert.match(await chat.cumplir([a]), /no hay ninguna foto/);
  for (const a of ["alejar", "cerrar"]) assert.match(await chat.cumplir([a]), /ningun[a]? foto ni PDF abierto/);
  assert.deepEqual(visto.abiertas, []);
});

test("abre la última, acerca, aleja y cierra", async () => {
  const { chat, visto } = armar([foto("una"), foto("dos")]);
  assert.equal(chat.estado(), "hay");
  assert.match(await chat.cumplir(["abrir"]), /pantalla completa/);
  assert.equal(chat.estado(), "abierto");
  assert.match(await chat.cumplir(["acercar"]), /200 %/);
  assert.match(await chat.cumplir(["acercar", "acercar", "acercar"]), /al máximo/);
  await chat.cumplir(["alejar"]);
  await chat.cumplir(["alejar", "alejar"]);
  assert.match(await chat.cumplir(["alejar"]), /entera/);
  assert.match(await chat.cumplir(["cerrar"]), /Cerrada/);
  assert.deepEqual(visto.abiertas, ["dos"]);
  assert.equal(chat.estado(), "hay");
});

test("«dale zoom» sin abrirla antes la abre y la acerca", async () => {
  const { chat, visto } = armar([foto("una")]);
  assert.match(await chat.cumplir(["acercar"]), /200 %/);
  assert.deepEqual(visto.abiertas, ["una"]);
});

test("con una abierta, «ábrela» solo cambia si llegó otra", async () => {
  const { chat, visto, nodos } = armar([foto("una")]);
  await chat.cumplir(["abrir", "abrir"]);
  assert.deepEqual(visto.abiertas, ["una"]);
  nodos.push(foto("nueva"));
  await chat.cumplir(["acercar"]);
  assert.deepEqual(visto.abiertas, ["una"]);
  await chat.cumplir(["abrir"]);
  assert.deepEqual(visto.abiertas, ["una", "nueva"]);
});

test("«ponla aquí» la vuelve a poner en el chat", async () => {
  const { chat, visto } = armar([foto("una")]);
  assert.match(await chat.cumplir(["mostrar"]), /otra vez/);
  assert.deepEqual(visto.puestas, ["una"]);
});

test("si no carga, lo dice", async () => {
  assert.match(await armar([foto("una")], { falla: true }).chat.cumplir(["abrir"]), /No se pudo cargar/);
});

test("una ficha se abre como PDF", () => {
  const ficha = { href: "https://ejemplo.test/f.pdf", title: "f.pdf", matches: () => false };
  assert.deepEqual(datosDe(ficha), { tipo: "pdf", url: ficha.href, titulo: "f.pdf", original: ficha.href });
});
