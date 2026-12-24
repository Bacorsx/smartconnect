from django.urls import path

from . import views

urlpatterns = [
    path('', views.AgendaView.as_view(), name='agenda'),
    path('indicadores/', views.IndicadoresView.as_view(), name='indicadores'),
    path('citas/crear/', views.CitaCreateView.as_view(), name='cita_create'),
    path('citas/<int:pk>/', views.CitaDetailView.as_view(), name='cita_detail'),
    path('citas/<int:pk>/editar/', views.CitaUpdateView.as_view(), name='cita_update'),
    path('citas/<int:pk>/estado/', views.CitaEstadoView.as_view(), name='cita_estado'),
    path('pacientes/', views.PacienteListView.as_view(), name='paciente_list'),
    path('pacientes/crear/', views.PacienteCreateView.as_view(), name='paciente_create'),
    path('pacientes/<int:pk>/editar/', views.PacienteUpdateView.as_view(), name='paciente_update'),
    path('pacientes/<int:pk>/eliminar/', views.PacienteDeleteView.as_view(), name='paciente_delete'),
]
