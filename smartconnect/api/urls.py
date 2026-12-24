from django.urls import path, include
from rest_framework.routers import DefaultRouter
from django.http import JsonResponse
from .views import (
    BarreraViewSet, CitaViewSet, DepartamentoViewSet, EncargoViewSet, EventoAccesoViewSet,
    PacienteViewSet, PermisoZonaViewSet, SensorViewSet, TurnoViewSet, estacionamiento, health, info, intento_acceso_uid,
)

router = DefaultRouter()
router.register('zonas', DepartamentoViewSet, basename='zona')
router.register('departamentos', DepartamentoViewSet)  # nombre antiguo, se mantiene por compatibilidad
router.register('sensores', SensorViewSet)
router.register('barreras', BarreraViewSet)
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

    path('estacionamiento/', estacionamiento, name='api_estacionamiento'),

    path('<path:resource>', api_not_found),

]
