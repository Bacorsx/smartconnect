from django import forms
from django.contrib.auth import get_user_model

from zonas.forms import BootstrapModelForm

from .models import PermisoZona, Turno
from .servicios import puede_encargar

FECHA_HORA = '%Y-%m-%dT%H:%M'


def _fecha_hora():
    return forms.DateTimeInput(attrs={'type': 'datetime-local'}, format=FECHA_HORA)


class TurnoForm(BootstrapModelForm):
    class Meta:
        model = Turno
        fields = ['usuario', 'inicio', 'fin']
        labels = {'usuario': 'Persona', 'fin': 'Término'}
        widgets = {'inicio': _fecha_hora(), 'fin': _fecha_hora()}


class PermisoForm(BootstrapModelForm):
    class Meta:
        model = PermisoZona
        fields = ['usuario', 'zona', 'puede_encargar', 'momento', 'desde', 'hasta']
        labels = {'usuario': 'Persona', 'zona': 'Sala'}
        widgets = {'desde': _fecha_hora(), 'hasta': _fecha_hora()}
        help_texts = {'hasta': 'Con fecha final, el permiso es temporal y no exige turno.'}


class RetiroForm(forms.Form):
    traspasar_a = forms.ModelChoiceField(
        queryset=get_user_model().objects.none(), required=False, label='Traspasar la sala a',
        empty_label='Elegir persona', widget=forms.Select(attrs={'class': 'form-select'}),
        help_text='Solo aparecen personas con permiso y turno vigente.',
    )
    sala_vacia = forms.BooleanField(required=False, label='Confirmo que la sala quedó vacía')

    def __init__(self, *args, zona, encargado, ahora, **kwargs):
        super().__init__(*args, **kwargs)
        candidatos = get_user_model().objects.filter(
            permisos_zona__zona=zona, permisos_zona__puede_encargar=True,
        ).exclude(pk=encargado.pk)
        ids = [u.pk for u in candidatos if puede_encargar(u, zona, ahora)]
        self.fields['traspasar_a'].queryset = get_user_model().objects.filter(pk__in=ids)
        self.fields['traspasar_a'].label_from_instance = lambda u: u.name
