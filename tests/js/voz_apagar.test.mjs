// «Apágate» en la voz en vivo (web/voz.js). La corre tests/test_orden_vivo.py con node.
import { test } from "node:test";
import assert from "node:assert/strict";
const { pideApagarse } = await import("../../web/voz.js");

test("apágate, dicho de varias maneras, apaga la voz", () => {
  for (const t of ["Apágate.", "Jarvis, apágate", "apágate ya", "Ok, gracias. Apágate, por favor.", "Ya puedes apagarte",
    "Apaga la voz en vivo", "Eso es todo, apágate", "Desconéctate", "Apaga tu micrófono"]) assert.equal(pideApagarse(t), true, t);
});
test("apagar otra cosa no apaga la voz", () => {
  for (const t of ["Apaga el bot", "Apaga a Camila", "¿Se apaga solo?", "No te apagues", "Apaga las luces y busca martillos",
    "Apágate después de guardar", "Dile a Ana que se apague", "", null]) assert.equal(pideApagarse(t), false, String(t));
});
