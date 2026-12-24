"""Quién puede entrar a cada sala, en qué turno y quién está a cargo."""
import hashlib
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from zonas.models import Departamento


class PermisoZona(models.Model):
    """Autoriza a una persona en una sala.

    Con fecha `hasta` es un permiso temporal (visita técnica): vale en ese rango
    y no exige turno. Sin ella es permanente y solo vale mientras hay turno.
    """

    class Momento(models.TextChoices):
        CON_ENCARGADO = 'CON_ENCARGADO', 'Mientras haya encargado'
        SIN_ENCARGADO = 'SIN_ENCARGADO', 'Solo cuando no hay encargado (aseo)'

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='permisos_zona')
    zona = models.ForeignKey(Departamento, on_delete=models.CASCADE, related_name='permisos')
    puede_encargar = models.BooleanField('puede quedar a cargo', default=False)
    momento = models.CharField(
        'cuándo entra', max_length=15, choices=Momento.choices, default=Momento.CON_ENCARGADO,
        help_text='Solo influye en salas que abren con encargado.',
    )
    desde = models.DateTimeField(null=True, blank=True)
    hasta = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'permiso'
        ordering = ['zona__nombre', 'usuario__name']
        constraints = [
            models.UniqueConstraint(fields=['usuario', 'zona'], name='permiso_unico_por_zona'),
        ]

    def clean(self):
        if self.desde and self.hasta and self.hasta <= self.desde:
            raise ValidationError({'hasta': 'Debe ser posterior al inicio.'})

    @property
    def es_temporal(self):
        return self.hasta is not None

    def __str__(self):
        return f'{self.usuario.name} en {self.zona}'


class Turno(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='turnos')
    inicio = models.DateTimeField()
    fin = models.DateTimeField()
    simulado = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ['-inicio']
        indexes = [models.Index(fields=['usuario', 'inicio', 'fin'])]
        constraints = [
            models.CheckConstraint(condition=models.Q(fin__gt=models.F('inicio')), name='turno_fin_posterior'),
        ]

    def clean(self):
        if not (self.inicio and self.fin):
            return
        if self.fin <= self.inicio:
            raise ValidationError({'fin': 'El turno debe terminar después de empezar.'})
        if self.usuario_id:
            cruce = Turno.objects.filter(usuario_id=self.usuario_id, inicio__lt=self.fin, fin__gt=self.inicio)
            if cruce.exclude(pk=self.pk).exists():
                raise ValidationError('Esta persona ya tiene un turno en ese horario.')

    def __str__(self):
        inicio, fin = timezone.localtime(self.inicio), timezone.localtime(self.fin)
        return f'{self.usuario.name}, {inicio:%d-%m-%Y %H:%M} a {fin:%H:%M}'


class Encargo(models.Model):
    """Período en que una persona está a cargo de una sala. Sin `fin`, sigue vigente."""

    class Cierre(models.TextChoices):
        TRASPASO = 'TRASPASO', 'Traspasada a otra persona'
        SALA_VACIA = 'SALA_VACIA', 'Retiro con sala vacía'
        RELEVO = 'RELEVO', 'Relevo sin retiro marcado'

    zona = models.ForeignKey(Departamento, on_delete=models.CASCADE, related_name='encargos')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='encargos')
    inicio = models.DateTimeField(default=timezone.now)
    fin = models.DateTimeField(null=True, blank=True)
    cierre = models.CharField(max_length=10, choices=Cierre.choices, blank=True)
    simulado = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ['-inicio']
        indexes = [models.Index(fields=['zona', 'fin'])]

    def __str__(self):
        return f'{self.usuario.name} a cargo de {self.zona}'


class Lector(models.Model):
    """Equipo instalado en una puerta. La base guarda solo el hash de su clave."""

    class Sentido(models.TextChoices):
        ENTRADA = 'ENTRADA', 'Entrada'
        SALIDA = 'SALIDA', 'Salida'

    nombre = models.CharField(max_length=80, unique=True)
    sentido = models.CharField(max_length=7, choices=Sentido.choices, default=Sentido.ENTRADA)
    zona = models.ForeignKey(Departamento, on_delete=models.PROTECT, related_name='lectores')
    clave_hash = models.CharField(max_length=64, editable=False)
    activo = models.BooleanField(default=True)
    ultimo_contacto = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name_plural = 'lectores'
        ordering = ['nombre']

    @staticmethod
    def _hash(clave):
        # SHA-256 basta: la clave es aleatoria y larga, no una contraseña elegida por alguien.
        return hashlib.sha256(clave.encode()).hexdigest()

    def generar_clave(self):
        """Devuelve la clave una sola vez; después no se puede recuperar."""
        clave = secrets.token_urlsafe(32)
        self.clave_hash = self._hash(clave)
        return clave

    def clave_valida(self, clave):
        return constant_time_compare(self.clave_hash, self._hash(clave))

    def __str__(self):
        return self.nombre


class Estadia(models.Model):
    """Un cupo de estacionamiento ocupado. Sin `salida`, el vehículo sigue adentro."""

    zona = models.ForeignKey(Departamento, on_delete=models.CASCADE, related_name='estadias')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    cita = models.ForeignKey('agenda.Cita', on_delete=models.SET_NULL, null=True, blank=True)
    entrada = models.DateTimeField(default=timezone.now)
    salida = models.DateTimeField(null=True, blank=True)
    # El cupo se liberó sin saber qué vehículo salió. No sirve para medir permanencia.
    salida_estimada = models.BooleanField(default=False)
    simulado = models.BooleanField(default=False, editable=False)

    class Meta:
        verbose_name = 'estadía'
        ordering = ['entrada']
        indexes = [models.Index(fields=['zona', 'salida'])]

    def __str__(self):
        return f'{self.zona}, desde {timezone.localtime(self.entrada):%d-%m-%Y %H:%M}'
