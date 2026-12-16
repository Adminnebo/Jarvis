/* El service worker de Jarvis: SOLO las notificaciones Web Push (backend/push_web.py).

   A proposito no tiene manejador de "fetch": no guarda nada en cache ni se mete en las
   peticiones (la app, el streaming de la voz y de los avisos y el APK siguen igual que sin
   el). Lo registra push.js en la ventana de arriba, fuera del APK.

   Cada push trae {id, titulo, texto, url, tag}. Al tocar la notificacion: queda vista
   (/api/avisos/<id>/visto) y se abre la seccion (url) en la ventana de Jarvis que ya este
   abierta, o en una nueva. */

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let datos = {};
  try { datos = e.data ? e.data.json() : {}; } catch { datos = { texto: e.data ? e.data.text() : "" }; }
  const titulo = datos.titulo || "Jarvis";
  // iOS cancela la suscripcion si un push no muestra nada: siempre se muestra algo.
  e.waitUntil(self.registration.showNotification(titulo, {
    body: datos.texto || "",
    tag: datos.tag || datos.id || undefined,
    renotify: Boolean(datos.tag),
    icon: "/iconos/jarvis-192.png",
    badge: "/iconos/jarvis-192.png",
    data: { id: datos.id || "", url: datos.url || "/" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const { id, url } = e.notification.data || {};
  const destino = new URL(url || "/", self.location.origin);
  if (destino.origin !== self.location.origin) return;   // solo dentro de Jarvis
  e.waitUntil((async () => {
    const visto = id
      ? fetch(`/api/avisos/${encodeURIComponent(id)}/visto`, { method: "POST", credentials: "same-origin" }).catch(() => {})
      : Promise.resolve();
    const ventanas = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    // La estructura vive en "/" (las vistas son marcos /apps/... y /asistente).
    const abierta = ventanas.find((v) => new URL(v.url).pathname === "/");
    if (abierta) {
      await abierta.focus().catch(() => {});
      abierta.postMessage({ tipo: "push-abrir", url: destino.pathname + destino.search + destino.hash });
    } else {
      await self.clients.openWindow(destino.href);
    }
    await visto;
  })());
});
