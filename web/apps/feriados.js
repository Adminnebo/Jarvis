/* Feriados repetidos: quien tiene dos calendarios de feriados del mismo pais (o uno en Google y
   otro en Outlook) veia cada feriado dos veces. */

const clave = (e) => [String(e.titulo || "").trim().toLowerCase(), e.inicio, e.fin].join("|");

/** Los mismos eventos, con cada feriado una sola vez. Solo junta los de todo el dia identicos
    (mismo titulo y fechas) que vienen de calendarios de feriados; una reunion nunca se toca. */
export function sinFeriadosRepetidos(eventos, esDeFeriados) {
  const vistos = new Set();
  return eventos.filter((e) => {
    if (!e.todo_el_dia || !esDeFeriados(e.calendario)) return true;
    const k = clave(e);
    if (vistos.has(k)) return false;
    vistos.add(k);
    return true;
  });
}
