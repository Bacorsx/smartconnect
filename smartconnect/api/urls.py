from django.urls import path, include
from rest_framework.routers import DefaultRouter
from django.http import JsonResponse
from . import app
from .views import (
    CitaViewSet, DepartamentoViewSet, EncargoViewSet, EventoAccesoViewSet,
    PacienteViewSet, PermisoZonaViewSet, SensorViewSet, TurnoViewSet, equipo_abrir, equipo_confirmar,
    equipo_latido, equipo_lista, estacionamiento, health, info, intento_acceso_uid, orden_detalle,
)

router = DefaultRouter()
router.register('zonas', DepartamentoViewSet, basename='zona')
router.register('departamentos', DepartamentoViewSet)  # nombre antiguo, se mantiene por compatibilidad
router.register('sensores', SensorViewSet)
router.register('eventos', EventoAccesoViewSet)
router.register('permisos', PermisoZonaViewSet)
router.register('turnos', TurnoViewSet)
router.register('encargos', EncargoViewSet)
router.register('pacientes', PacienteViewSet)
router.register('citas', CitaViewSet)

def api_not_found(request, *args, **kwargs):
    return JsonResponse({"detail": "Ruta no encontrada."}, status=404)

urlpatterns = [
    path('health/',health, name='health'),
    path('info/',info, name='info'),

    path('', include(router.urls)),

    path('acceso/', intento_acceso_uid, name='intento_acceso_uid'),

    # Las llama el equipo de la puerta, con su clave
    path('equipo/latido/', equipo_latido, name='equipo_latido'),
    path('equipo/ordenes/<int:pk>/', equipo_confirmar, name='equipo_confirmar'),

    # Las llaman la app y la web, con la sesión de una persona
    path('equipos/', equipo_lista, name='api_equipos'),
    path('equipos/<int:pk>/abrir/', equipo_abrir, name='api_equipo_abrir'),
    path('ordenes/<int:pk>/', orden_detalle, name='api_orden'),

    # App web: personal con sesión
    path('app/inicio/', app.inicio, name='app_inicio'),
    path('app/puertas/', app.puertas, name='app_puertas'),
    # App web: paciente con el código de su cita. Es POST para que el código no quede en direcciones ni registros.
    path('mi-cita/', app.mi_cita, name='mi_cita'),
    path('mi-cita/abrir/', app.mi_cita_abrir, name='mi_cita_abrir'),
    path('mi-cita/orden/', app.mi_cita_orden, name='mi_cita_orden'),

    path('estacionamiento/', estacionamiento, name='api_estacionamiento'),

    path('<path:resource>', api_not_found),

]
