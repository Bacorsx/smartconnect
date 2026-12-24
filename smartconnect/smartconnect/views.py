from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render

APP_WEB = settings.BASE_DIR / 'static' / 'app'


def _archivo_app(nombre, tipo):
    try:
        respuesta = HttpResponse((APP_WEB / nombre).read_bytes(), content_type=tipo)
    except FileNotFoundError:
        raise Http404('Falta compilar la app: ejecuta "npm run build" en appweb.')
    respuesta['Cache-Control'] = 'no-cache'  # así una versión nueva se nota al abrirla
    return respuesta


def app_web(request):
    respuesta = _archivo_app('index.html', 'text/html; charset=utf-8')
    # La app solo carga archivos propios: bloquea cualquier código ajeno.
    respuesta['Content-Security-Policy'] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
    return respuesta


def trabajador_app(request):
    return _archivo_app('sw.js', 'text/javascript')


def custom_404_view(request, exception):
    if request.path.startswith("/api/"):
        return JsonResponse(
            {"detail": "Ruta no encontrada."},
            status=404,
        )

    return render(request, "errors/404.html", status=404)
