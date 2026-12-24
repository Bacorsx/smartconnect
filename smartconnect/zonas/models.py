from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Departamento(models.Model):
    """Una sala o zona física de la clínica."""

    class Modo(models.TextChoices):
        PUBLICO = 'PUBLICO', 'Público en horario'
        ENCARGADO = 'ENCARGADO', 'Abierta con encargado'
        AUTORIZADOS = 'AUTORIZADOS', 'Solo autorizados'

    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField('descripción', blank=True)
    is_active = models.BooleanField('activa', default=True)
    # Por defecto, la regla más estricta: una sala nueva nace cerrada.
    modo = models.CharField('forma de abrir', max_length=12, choices=Modo.choices, default=Modo.AUTORIZADOS)
    hora_apertura = models.TimeField(null=True, blank=True, help_text='Solo para salas públicas.')
    hora_cierre = models.TimeField(null=True, blank=True, help_text='Solo para salas públicas.')
    libre_con_encargado = models.BooleanField(
        'entra cualquiera mientras haya encargado', default=False,
        help_text='Por ejemplo, recepción. En un box debe quedar sin marcar.',
    )
    atiende_pacientes = models.BooleanField(
        'atiende pacientes', default=False, help_text='Márcalo en los boxes: aparecerán en la agenda.',
    )
    minutos_anticipo = models.PositiveSmallIntegerField(
        'minutos de anticipo', default=0, help_text='Cuánto antes del turno puede entrar el personal.',
    )

    cupos = models.PositiveSmallIntegerField(
        'cupos de estacionamiento', null=True, blank=True,
        help_text='Déjalo vacío si la sala no controla cupos. Necesita un lector de salida que los libere.',
    )

    class Meta:
        verbose_name = 'sala'

    def clean(self):
        if self.modo == self.Modo.PUBLICO:
            if not (self.hora_apertura and self.hora_cierre):
                raise ValidationError('Una sala pública necesita hora de apertura y de cierre.')
            if self.hora_cierre <= self.hora_apertura:
                raise ValidationError({'hora_cierre': 'Debe ser posterior a la apertura.'})

        if self.atiende_pacientes and self.modo != self.Modo.ENCARGADO:
            raise ValidationError({'atiende_pacientes': 'Una sala que atiende pacientes debe abrirse con encargado.'})

    def en_horario_publico(self, ahora):
        if self.modo != self.Modo.PUBLICO or not (self.hora_apertura and self.hora_cierre):
            return False
        return self.hora_apertura <= timezone.localtime(ahora).time() < self.hora_cierre

    def __str__(self):
        return self.nombre
