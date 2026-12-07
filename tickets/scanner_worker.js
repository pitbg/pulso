const offlinePage = `<!doctype html>
<html lang="es">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sin conexión · Pulso</title>
<body style="background:#f4f1eb;color:#151512;font:1rem system-ui;padding:2rem">
    <h1>Sin conexión</h1>
    <p>Conéctate a internet para validar entradas.</p>
    <p><a href="./">Volver a intentar</a></p>
</body>
</html>`;

self.addEventListener("fetch", (event) => {
    if (event.request.method !== "GET" || event.request.mode !== "navigate") return;

    event.respondWith(fetch(event.request).catch(() => new Response(offlinePage, {
        status: 503,
        headers: {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"},
    })));
});
