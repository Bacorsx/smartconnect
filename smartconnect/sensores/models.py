from django.db import models
from django.utils import timezone
from django.conf import settings
from zonas.models import Departamento

class Sensor(models.Model):
    ESTADOS = [
        ('ACTIVO', 'Activo'),
        ('INACTIVO', 'Inactivo'),
        ('BLOQUEADO', 'Bloqueado'),
        ('PERDIDO', 'Perdido'),
    ]
    
    uid = models.CharField(max_length=64, unique=True)
    alias = models.CharField(max_length=80, blank=True)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='ACTIVO')
    departamento = models.ForeignKey(Departamento, on_delete=models.PROTECT)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.uid} - {self.estado}"


class Barrera(models.Model):
    ESTADOS = [
        ('ABIERTA', 'Abierta'),
        ('CERRADA', 'Cerrada'),
    ]

    estado = models.CharField(max_length=10, choices=ESTADOS, default='CERRADA')
    actualizado_en = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Barrera {self.estado}"


class EventoAcceso(models.Model):
    TIPOS = [
        ('INTENTO', 'Intento'),
        ('SALIDA', 'Salida'),
        ('MANUAL', 'Manual'),
    ]

    RESULTADOS = [
        ('PERMITIDO', 'Permitido'),
        ('DENEGADO', 'Denegado'),
    ]

    class Motivo(models.TextChoices):
        AUTORIZADO = 'AUTORIZADO', 'Persona autorizada'
        HORARIO_PUBLICO = 'HORARIO_PUBLICO', 'Sala en horario público'
        ABIERTA_POR_ENCARGADO = 'ABIERTA_POR_ENCARGADO', 'Sala abierta por su encargado'
        ABRE_COMO_ENCARGADO = 'ABRE_COMO_ENCARGADO', 'Abre la sala y queda a cargo'
        MANUAL = 'MANUAL', 'Acción manual'
        TARJETA_DESCONOCIDA = 'TARJETA_DESCONOCIDA', 'Tarjeta no registrada'
        TARJETA_NO_ACTIVA = 'TARJETA_NO_ACTIVA', 'Tarjeta perdida, bloqueada o inactiva'
        TARJETA_SIN_PERSONA = 'TARJETA_SIN_PERSONA', 'Tarjeta sin persona asignada'
        PERSONA_INACTIVA = 'PERSONA_INACTIVA', 'Persona desactivada'
        ZONA_INACTIVA = 'ZONA_INACTIVA', 'Sala desactivada'
        SIN_PERMISO = 'SIN_PERMISO', 'Sin permiso para esta sala'
        PERMISO_FUERA_DE_FECHA = 'PERMISO_FUERA_DE_FECHA', 'Permiso temporal fuera de fecha'
        FUERA_DE_TURNO = 'FUERA_DE_TURNO', 'Fuera de turno'
        SIN_ENCARGADO = 'SIN_ENCARGADO', 'La sala no tiene encargado'
        SALA_EN_USO = 'SALA_EN_USO', 'La sala está en uso'
        SIN_CUPO = 'SIN_CUPO', 'Estacionamiento lleno'
        CITA_VALIDA = 'CITA_VALIDA', 'Paciente con cita'
        CODIGO_NO_VALIDO = 'CODIGO_NO_VALIDO', 'Código de cita no válido'
        CITA_NO_VIGENTE = 'CITA_NO_VIGENTE', 'Cita cancelada o terminada'
        CITA_FUERA_DE_HORARIO = 'CITA_FUERA_DE_HORARIO', 'Lejos de la hora de la cita'
        SALA_CERRADA = 'SALA_CERRADA', 'La sala está cerrada al público'
        SOLO_ACOMPANADO = 'SOLO_ACOMPANADO', 'El paciente entra acompañado'
        SALIDA = 'SALIDA', 'Salida registrada'

    # Si se borra la tarjeta, la sala o el lector, el historial se conserva.
    sensor = models.ForeignKey(Sensor, on_delete=models.SET_NULL, null=True, blank=True)
    uid_leido = models.CharField(max_length=64, blank=True)
    zona = models.ForeignKey(Departamento, on_delete=models.SET_NULL, null=True, blank=True)
    lector = models.ForeignKey('accesos.Lector', on_delete=models.SET_NULL, null=True, blank=True)
    motivo = models.CharField(max_length=24, choices=Motivo.choices, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    cita = models.ForeignKey('agenda.Cita', on_delete=models.SET_NULL, null=True, blank=True)
    tipo = models.CharField(max_length=10, choices=TIPOS)
    accion = models.CharField(max_length=20)  # EJ: ABRIR / CERRAR
    resultado = models.CharField(max_length=12, choices=RESULTADOS)
    detalle = models.CharField(max_length=255, blank=True)
    fecha_hora = models.DateTimeField(default=timezone.now, editable=False)
    simulado = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ['-fecha_hora', '-id']
        indexes = [
            models.Index(fields=['fecha_hora']),
            models.Index(fields=['zona', 'fecha_hora']),
        ]

    def __str__(self):
        return f"{self.uid_leido or 'Manual'} - {self.resultado} - {self.fecha_hora}"
