// Permite abrir la app sin conexión. Guarda solo sus archivos, nunca respuestas de la API:
// un permiso antiguo no debe parecer vigente.
const CAJA = 'smartconnect-1'

self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const caja = await caches.open(CAJA)
    const pagina = await fetch('/app/', { cache: 'reload' })
    const html = await pagina.clone().text()
    await caja.put('/app/', pagina)
    // Los nombres de los archivos cambian en cada versión: se leen desde la página.
    const archivos = [...html.matchAll(/(?:src|href)="(\/static\/app\/[^"]+)"/g)].map((m) => m[1])
    await caja.addAll([...new Set(archivos)]) // sin repetidos: `addAll` los rechaza todos
    self.skipWaiting()
  })())
})

self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()))

async function primeroRed(pedido) {
  const caja = await caches.open(CAJA)
  try {
    const r = await fetch(pedido)
    if (r.ok) caja.put('/app/', r.clone())
    return r
  } catch {
    return (await caja.match('/app/')) ?? Response.error()
  }
}

async function primeroGuardado(pedido) {
  const caja = await caches.open(CAJA)
  const guardado = await caja.match(pedido)
  if (guardado) return guardado
  const r = await fetch(pedido)
  if (r.ok) caja.put(pedido, r.clone())
  return r
}

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url)
  if (e.request.method !== 'GET' || url.origin !== location.origin) return
  if (url.pathname === '/app/') e.respondWith(primeroRed(e.request))
  else if (url.pathname.startsWith('/static/app/assets/')) e.respondWith(primeroGuardado(e.request))
})
