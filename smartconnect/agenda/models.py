"""Pacientes y citas. Solo datos de contacto y horarios: no se guarda información clínica."""
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone

from accesos.models import PermisoZona, Turno
from zonas.models import Departamento

# Sin 0/O ni 1/I, para que el código se pueda dictar por teléfono.
ALFABETO = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'


def nuevo_codigo():
    return ''.join(secrets.choice(ALFABETO) for _ in range(8))


class Paciente(models.Model):
    nombre = models.CharField(max_length=80)
    telefono = models.CharField('teléfono', max_length=15, blank=True, validators=[
        RegexValidator(r'^\+?\d{8,12}$', 'Escribe solo números, por ejemplo +56912345678.')])
    correo = models.EmailField(blank=True)
    creado_en = models.DateTimeField(default=timezone.now, editable=False)
    simulado = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ['nombre']

    def __str__(self):
        return self.nombre


class Cita(models.Model):
    class Estado(models.TextChoices):
        RESERVADA = 'RESERVADA', 'Reservada'
        CONFIRMADA = 'CONFIRMADA', 'Confirmada'
        EN_ESPERA = 'EN_ESPERA', 'En espera'
        EN_ATENCION = 'EN_ATENCION', 'En atención'
        ATENDIDA = 'ATENDIDA', 'Atendida'
        NO_ASISTIO = 'NO_ASISTIO', 'No asistió'
        CANCELADA = 'CANCELADA', 'Cancelada'

    # Desde cada estado, a cuáles se puede pasar.
    PASOS = {
        Estado.RESERVADA: (Estado.CONFIRMADA, Estado.EN_ESPERA, Estado.NO_ASISTIO, Estado.CANCELADA),
        Estado.CONFIRMADA: (Estado.EN_ESPERA, Estado.NO_ASISTIO, Estado.CANCELADA),
        Estado.EN_ESPERA: (Estado.EN_ATENCION, Estado.CANCELADA),
        Estado.EN_ATENCION: (Estado.ATENDIDA,),
    }
    LIBERAN_HORA = (Estado.CANCELADA, Estado.NO_ASISTIO)

    paciente = models.ForeignKey(Paciente, on_delete=models.PROTECT, related_name='citas')
    profesional = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='citas')
    box = models.ForeignKey(Departamento, on_delete=models.PROTECT, related_name='citas')
    inicio = models.DateTimeField()
    fin = models.DateTimeField('término')
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.RESERVADA, editable=False)
    codigo = models.CharField('código', max_length=8, unique=True, default=nuevo_codigo, editable=False)
    confirmada_en = models.DateTimeField(null=True, blank=True, editable=False)
    llego_en = models.DateTimeField(null=True, blank=True, editable=False)
    atendido_en = models.DateTimeField(null=True, blank=True, editable=False)
    terminado_en = models.DateTimeField(null=True, blank=True, editable=False)
    simulado = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ['inicio', 'box__nombre']
        indexes = [models.Index(fields=['inicio']), models.Index(fields=['profesional', 'inicio'])]
        constraints = [
            models.CheckConstraint(condition=models.Q(fin__gt=models.F('inicio')), name='cita_fin_posterior'),
        ]

    def clean(self):
        if not (self.inicio and self.fin):
            return
        if self.fin <= self.inicio:
            raise ValidationError({'fin': 'La cita debe terminar después de empezar.'})
        if not (self.profesional_id and self.box_id and self.paciente_id):
            return
        if not self.box.atiende_pacientes:
            raise ValidationError({'box': 'En esta sala no se atienden pacientes.'})
        if not PermisoZona.objects.filter(
                usuario_id=self.profesional_id, zona_id=self.box_id, puede_encargar=True).exists():
            raise ValidationError({'box': 'Ese profesional no puede quedar a cargo de esta sala.'})
        if not Turno.objects.filter(
                usuario_id=self.profesional_id, inicio__lte=self.inicio, fin__gte=self.fin).exists():
            raise ValidationError({'inicio': 'El profesional no tiene turno en todo ese horario.'})
        cruces = Cita.objects.filter(inicio__lt=self.fin, fin__gt=self.inicio).exclude(
            pk=self.pk).exclude(estado__in=self.LIBERAN_HORA)
        for campo, texto in (('profesional', 'El profesional'), ('box', 'El box'), ('paciente', 'El paciente')):
            if cruces.filter(**{f'{campo}_id': getattr(self, f'{campo}_id')}).exists():
                raise ValidationError({campo: f'{texto} ya tiene una cita en ese horario.'})

    @property
    def espera_minutos(self):
        """Minutos desde la hora citada, o desde la llegada si fue después. Llegar antes no cuenta como espera."""
        if not (self.llego_en and self.atendido_en):
            return None
        return max(0, (self.atendido_en - max(self.llego_en, self.inicio)).total_seconds() / 60)

    @property
    def se_puede_editar(self):
        return self.estado in (self.Estado.RESERVADA, self.Estado.CONFIRMADA)

    def __str__(self):
        return f'{self.paciente}, {timezone.localtime(self.inicio):%d-%m-%Y %H:%M}'
