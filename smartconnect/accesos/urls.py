from django.urls import path

from . import views

urlpatterns = [
    path('', views.EventoListView.as_view(), name='evento_list'),
    path('estacionamiento/', views.EstacionamientoView.as_view(), name='estacionamiento'),
    path('estacionamiento/<int:pk>/liberar/', views.LiberarCupoView.as_view(), name='cupo_liberar'),
    path('equipos/', views.EquiposView.as_view(), name='equipos'),
    path('equipos/<int:pk>/abrir/', views.AbrirEquipoView.as_view(), name='equipo_abrir'),
    path('equipos/alertas/<int:pk>/revisar/', views.RevisarAlertaView.as_view(), name='alerta_revisar'),
    path('analisis/', views.AnalisisView.as_view(), name='analisis'),
    path('analisis/datos.csv', views.AnalisisCsvView.as_view(), name='analisis_csv'),
    path('salas/<int:pk>/tomar/', views.TomarEncargoView.as_view(), name='encargo_tomar'),
    path('salas/<int:pk>/retirar/', views.RetirarEncargoView.as_view(), name='encargo_retirar'),
    path('turnos/', views.TurnoListView.as_view(), name='turno_list'),
    path('turnos/crear/', views.TurnoCreateView.as_view(), name='turno_create'),
    path('turnos/<int:pk>/editar/', views.TurnoUpdateView.as_view(), name='turno_update'),
    path('turnos/<int:pk>/eliminar/', views.TurnoDeleteView.as_view(), name='turno_delete'),
    path('permisos/', views.PermisoListView.as_view(), name='permiso_list'),
    path('permisos/crear/', views.PermisoCreateView.as_view(), name='permiso_create'),
    path('permisos/<int:pk>/editar/', views.PermisoUpdateView.as_view(), name='permiso_update'),
    path('permisos/<int:pk>/eliminar/', views.PermisoDeleteView.as_view(), name='permiso_delete'),
]
