from django import forms
from django.contrib.auth import get_user_model

from zonas.forms import BootstrapModelForm
from zonas.models import Departamento

from .models import Cita, Paciente

FECHA_HORA = '%Y-%m-%dT%H:%M'


class PacienteForm(BootstrapModelForm):
    class Meta:
        model = Paciente
        fields = ['nombre', 'telefono', 'correo']


class CitaForm(BootstrapModelForm):
    class Meta:
        model = Cita
        fields = ['paciente', 'profesional', 'box', 'inicio', 'fin']
        widgets = {
            'inicio': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format=FECHA_HORA),
            'fin': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format=FECHA_HORA),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        atienden = get_user_model().objects.filter(is_active=True, permisos_zona__puede_encargar=True)
        self.fields['profesional'].queryset = atienden.distinct().order_by('name')
        self.fields['profesional'].label_from_instance = lambda u: u.name
        # Un box es una sala con encargado a la que no entra cualquiera.
        self.fields['box'].queryset = Departamento.objects.filter(
            is_active=True, modo=Departamento.Modo.ENCARGADO, libre_con_encargado=False).order_by('nombre')
