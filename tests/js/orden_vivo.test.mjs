// Pruebas de web/orden-vivo.js (el orden de la voz en vivo) con un DOM de mentira.
// Las corre tests/test_orden_vivo.py con node; tambien: node --test tests/js/
import { test } from "node:test";
import assert from "node:assert/strict";

class Nodo {
  constructor() { this.hijos = []; this.padre = null; this.clases = new Set(); this.atributos = {}; this._texto = ""; }
  get classList() {
    const c = this.clases;
    return { add: (x) => c.add(x), remove: (x) => c.delete(x), contains: (x) => c.has(x) };
  }
  set className(v) { this.clases = new Set(v.split(" ").filter(Boolean)); }
  get className() { return [...this.clases].join(" "); }
  set textContent(v) { this._texto = v; this.hijos = []; }
  get textContent() { return this._texto; }
  appendChild(n) { n.padre = this; this.hijos.push(n); return n; }
  setAttribute(k, v) { this.atributos[k] = v; }
  removeAttribute(k) { delete this.atributos[k]; }
  remove() { if (this.padre) this.padre.hijos = this.padre.hijos.filter((h) => h !== this); this.padre = null; }
}
globalThis.document = { createElement: () => new Nodo() };

const { crearOrdenEnVivo } = await import("../../web/orden-vivo.js");

function armar(opciones = {}) {
  const conversacion = new Nodo();
  const guardados = [];
  const crearBurbuja = (clase, texto = "") => {
    const n = new Nodo(); n.className = `mensaje ${clase}`; n.textContent = texto;
    return conversacion.appendChild(n);
  };
  const orden = crearOrdenEnVivo({ crearBurbuja, guardar: async (...t) => { guardados.push(t); }, ...opciones });
  // Como app.js: la respuesta crea su burbuja y reserva su turno.
  const respuesta = (texto) => {
    const nodo = crearBurbuja("jarvis", texto);
    return { nodo, turno: orden.reservar() };
  };
  const pantalla = () => conversacion.hijos.map((h) => `${[...h.clases].filter((c) => c !== "mensaje").join(".")}:${h.textContent}`);
  return { orden, guardados, respuesta, pantalla, crearBurbuja };
}

const esperar = (ms = 0) => new Promise((r) => setTimeout(r, ms));

test("la frase queda arriba de la respuesta aunque su texto llegue despues", async () => {
  const { orden, guardados, respuesta, pantalla } = armar();
  orden.empieza("item_1");
  const r = respuesta("Ayer se vendieron 184,300.");
  orden.completar(r.turno, ["assistant", "Ayer se vendieron 184,300."]);
  await esperar();
  assert.deepEqual(guardados, [], "la respuesta espera a que llegue lo que dijiste");
  orden.usuario("¿Cuánto vendimos ayer?", "item_1");
  await esperar();
  assert.deepEqual(pantalla(), ["usuario:¿Cuánto vendimos ayer?", "jarvis:Ayer se vendieron 184,300."]);
  assert.deepEqual(guardados, [["user", "¿Cuánto vendimos ayer?"], ["assistant", "Ayer se vendieron 184,300."]]);
});

test("la burbuja con puntos se ve mientras hablas y se llena con lo dicho", () => {
  const { orden, pantalla } = armar();
  orden.empieza("item_1");
  assert.deepEqual(pantalla(), ["usuario.pendiente:"]);
  orden.usuario("Hola", "item_1");
  assert.deepEqual(pantalla(), ["usuario:Hola"]);
  assert.equal(orden.pendientes, 0);
});

test("si no se dijo nada (o falla la transcripcion) la burbuja se quita y lo demas se guarda", async () => {
  const { orden, guardados, respuesta, pantalla } = armar();
  orden.empieza("ruido");
  const r = respuesta("Te escucho.");
  orden.completar(r.turno, ["assistant", "Te escucho."]);
  orden.descartar("ruido");
  await esperar();
  assert.deepEqual(pantalla(), ["jarvis:Te escucho."]);
  assert.deepEqual(guardados, [["assistant", "Te escucho."]]);
});

test("sin item_id (los lentes) la burbuja sale al llegar el texto, como antes", async () => {
  const { orden, guardados, respuesta, pantalla } = armar();
  const r = respuesta("Hola.");
  orden.completar(r.turno, ["assistant", "Hola."]);
  orden.usuario("¿Qué tal?", undefined);
  await esperar();
  assert.deepEqual(pantalla(), ["jarvis:Hola.", "usuario:¿Qué tal?"]);
  assert.deepEqual(guardados, [["assistant", "Hola."], ["user", "¿Qué tal?"]]);
});

test("una frase que nunca se transcribe no frena el historial: se quita al rato de callar", async () => {
  const { orden, guardados, respuesta, pantalla } = armar({ esperaTrasCallar: 20 });
  orden.empieza("perdida");
  orden.calla("perdida");
  const r = respuesta("Listo.");
  orden.completar(r.turno, ["assistant", "Listo."]);
  await esperar(50);
  assert.deepEqual(pantalla(), ["jarvis:Listo."]);
  assert.deepEqual(guardados, [["assistant", "Listo."]]);
});

test("la transcripcion que llega despues del tope sale abajo, sin perderse", async () => {
  const { orden, guardados } = armar({ esperaTrasCallar: 10 });
  orden.empieza("lenta");
  orden.calla("lenta");
  await esperar(30);
  orden.usuario("Tarde", "lenta");
  await esperar();
  assert.deepEqual(guardados, [["user", "Tarde"]]);
});

test("una respuesta interrumpida no espera a la frase que vino despues", async () => {
  const { orden, guardados, respuesta } = armar();
  const r = respuesta("Te cuento que");
  orden.empieza("interrumpe");          // hablaste encima mientras contestaba
  orden.completar(r.turno, ["assistant", "Te cuento que"]);
  await esperar();
  assert.deepEqual(guardados, [["assistant", "Te cuento que"]]);
  orden.usuario("Para", "interrumpe");
  await esperar();
  assert.deepEqual(guardados, [["assistant", "Te cuento que"], ["user", "Para"]]);
});

test("al cortar se quitan las frases sin texto y se guarda lo que quedaba en cola", async () => {
  const { orden, guardados, respuesta, pantalla } = armar();
  orden.empieza("a");
  const r = respuesta("Hola");
  orden.completar(r.turno, ["assistant", "Hola"]);
  orden.cerrar();
  await esperar();
  assert.deepEqual(pantalla(), ["jarvis:Hola"]);
  assert.deepEqual(guardados, [["assistant", "Hola"]]);
  assert.equal(orden.pendientes, 0);
});
