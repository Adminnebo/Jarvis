// Pruebas de web/apps/feriados.js. Las corre tests/test_apps_calendario_web.py con node.
import { test } from "node:test";
import assert from "node:assert/strict";
import { sinFeriadosRepetidos } from "../../web/apps/feriados.js";

const deFeriados = (c) => c.startsWith("fer");
const dia = (id, calendario, titulo = "Año Nuevo", inicio = "2027-01-01", fin = "2027-01-02") => ({ id, calendario, titulo, inicio, fin, todo_el_dia: true });
const ids = (lista) => sinFeriadosRepetidos(lista, deFeriados).map((e) => e.id);

test("el mismo feriado en dos calendarios de feriados sale una vez", () => {
  assert.deepEqual(ids([dia("a", "fer1"), dia("b", "fer2", " año nuevo ")]), ["a"]);
});
test("otro titulo u otra fecha no se juntan", () => {
  assert.deepEqual(ids([dia("a", "fer1"), dia("b", "fer2", "Reyes"), dia("c", "fer2", "Año Nuevo", "2028-01-01", "2028-01-02")]), ["a", "b", "c"]);
});
test("los eventos propios nunca se juntan", () => {
  assert.deepEqual(ids([dia("a", "mio"), dia("b", "mio"), dia("c", "fer1")]), ["a", "b", "c"]);
  const reunion = (id) => ({ ...dia(id, "fer1"), todo_el_dia: false });
  assert.deepEqual(ids([reunion("a"), reunion("b")]), ["a", "b"]);
});
