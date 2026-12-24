from django import forms
from .models import Departamento

class BootstrapModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget, (forms.CheckboxInput, forms.RadioSelect)):
                es_lista = isinstance(field.widget, forms.Select)
                field.widget.attrs['class'] = 'form-select' if es_lista else 'form-control'

class DepartamentoForm(BootstrapModelForm):
    class Meta:
        model = Departamento
        fields = [
            'nombre', 'descripcion', 'modo', 'hora_apertura', 'hora_cierre',
            'libre_con_encargado', 'atiende_pacientes', 'minutos_anticipo', 'cupos', 'is_active',
        ]
        widgets = {
            'hora_apertura': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'hora_cierre': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
        }

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre'].strip()
        if len(nombre) < 3:
            raise forms.ValidationError("El nombre debe tener al menos 3 caracteres.")
        return nombre
