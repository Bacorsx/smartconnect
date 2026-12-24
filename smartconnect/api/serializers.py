from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from accesos.models import Encargo, Lector, Orden, PermisoZona, Turno
from agenda.models import Cita, Paciente
from agenda.servicios import acciones, es_gestion, guardar_cita
from zonas.models import Departamento
from sensores.models import Sensor, EventoAcceso


class ValidaModeloMixin:
    """Aplica también las reglas de `Model.clean`, para que API y web validen igual."""

    def validate(self, data):
        data = super().validate(data)
        campos = {f: getattr(self.instance, f) for f in self._campos_modelo() if self.instance} | data
        copia = self.Meta.model(**campos)
        copia.pk = self.instance.pk if self.instance else None
        try:
            copia.clean()
        except DjangoValidationError as e:
            raise serializers.ValidationError(serializers.as_serializer_error(e))
        return data

    def _campos_modelo(self):
        return [n for n, f in self.fields.items() if not f.read_only]


# ---------- Departamento / Zona ----------

class DepartamentoSerializer(ValidaModeloMixin, serializers.ModelSerializer):
    class Meta:
        model = Departamento
        fields = [
            'id', 'nombre', 'descripcion', 'is_active', 'modo',
            'hora_apertura', 'hora_cierre', 'libre_con_encargado', 'atiende_pacientes', 'minutos_anticipo', 'cupos',
        ]

    # Validación por campo
    def validate_nombre(self, value):
        if len(value.strip()) < 3:
            raise serializers.ValidationError(
                "El nombre debe tener mínimo 3 caracteres."
            )
        return value

    # Validación global
    def validate(self, data):
        data = super().validate(data)
        descripcion = data.get('descripcion', getattr(self.instance, 'descripcion', ''))
        if not data.get('is_active', True) and not descripcion:
            raise serializers.ValidationError(
                "Si desactivas un departamento, debes agregar una descripción/motivo."
            )
        return data


# ---------- Sensor RFID ----------

class SensorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sensor
        fields = [
            'id', 'uid', 'alias', 'estado',
            'departamento', 'usuario',
            'creado_en', 'actualizado_en',
        ]
        read_only_fields = ['id', 'creado_en', 'actualizado_en']

    def validate_uid(self, value):
        value = value.strip().upper()
        if len(value) < 4:
            raise serializers.ValidationError(
                "El UID debe tener al menos 4 caracteres."
            )
        otras = Sensor.objects.filter(uid__iexact=value).exclude(pk=getattr(self.instance, 'pk', None))
        if otras.exists():
            raise serializers.ValidationError("Ya existe una tarjeta con este UID.")
        return value

    def validate_estado(self, value):
        estados_validos = [choice[0] for choice in Sensor.ESTADOS]
        if value not in estados_validos:
            raise serializers.ValidationError("Estado de sensor no válido.")
        return value

    def validate(self, data):
        # En una edición parcial, el dueño puede venir de la tarjeta ya guardada.
        usuario = data.get('usuario', getattr(self.instance, 'usuario', None))
        if data.get('estado') == 'BLOQUEADO' and usuario is None:
            raise serializers.ValidationError(
                "Un sensor BLOQUEADO debe estar asociado a un usuario responsable."
            )
        return data


# ---------- Evento de acceso (lectura) ----------

class EventoAccesoSerializer(serializers.ModelSerializer):
    # default=None: un intento con tarjeta desconocida no tiene tarjeta ni persona.
    usuario_email = serializers.EmailField(source='usuario.email', read_only=True, default=None)
    zona_nombre = serializers.CharField(source='zona.nombre', read_only=True, default=None)
    motivo_texto = serializers.CharField(source='get_motivo_display', read_only=True)

    class Meta:
        model = EventoAcceso
        fields = [
            'id',
            'sensor', 'uid_leido',
            'usuario', 'usuario_email',
            'zona', 'zona_nombre', 'lector', 'cita',
            'tipo', 'accion', 'resultado', 'motivo', 'motivo_texto',
            'detalle', 'fecha_hora',
        ]


# ---------- Permisos, turnos y encargados ----------

class PermisoZonaSerializer(ValidaModeloMixin, serializers.ModelSerializer):
    class Meta:
        model = PermisoZona
        fields = ['id', 'usuario', 'zona', 'puede_encargar', 'momento', 'desde', 'hasta']


class TurnoSerializer(ValidaModeloMixin, serializers.ModelSerializer):
    class Meta:
        model = Turno
        fields = ['id', 'usuario', 'inicio', 'fin']


class EncargoSerializer(serializers.ModelSerializer):
    usuario_nombre = serializers.CharField(source='usuario.name', read_only=True)

    class Meta:
        model = Encargo
        fields = ['id', 'zona', 'usuario', 'usuario_nombre', 'inicio', 'fin', 'cierre']


class RetiroSerializer(serializers.Serializer):
    traspasar_a = serializers.PrimaryKeyRelatedField(
        queryset=get_user_model().objects.all(), required=False, allow_null=True)
    sala_vacia = serializers.BooleanField(default=False)


class IntentoSerializer(serializers.Serializer):
    uid = serializers.CharField(max_length=64, required=False)
    codigo = serializers.CharField(max_length=8, required=False)

    def validate(self, data):
        if len(data) == 2 or (not data and not self.context['es_salida']):
            raise serializers.ValidationError('Envía "uid" de tarjeta o "codigo" de cita, uno de los dos.')
        return data


# ---------- Pacientes y citas ----------

class PacienteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Paciente
        fields = ['id', 'nombre', 'telefono', 'correo']


class CitaSerializer(serializers.ModelSerializer):
    paciente_nombre = serializers.CharField(source='paciente.nombre', read_only=True)
    profesional_nombre = serializers.CharField(source='profesional.name', read_only=True)
    box_nombre = serializers.CharField(source='box.nombre', read_only=True)

    class Meta:
        model = Cita
        fields = [
            'id', 'paciente', 'paciente_nombre', 'profesional', 'profesional_nombre', 'box', 'box_nombre',
            'inicio', 'fin', 'estado', 'codigo', 'llego_en', 'atendido_en', 'terminado_en',
        ]
        read_only_fields = ['estado', 'codigo', 'llego_en', 'atendido_en', 'terminado_en']

    def save(self, **kwargs):
        cita = self.instance or Cita()
        for campo, valor in self.validated_data.items():
            setattr(cita, campo, valor)
        try:
            self.instance = guardar_cita(cita)
        except DjangoValidationError as e:
            raise serializers.ValidationError(serializers.as_serializer_error(e))
        return self.instance

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        usuario = self.context['request'].user
        datos['estado_texto'] = instance.get_estado_display()
        datos['acciones'] = [
            {'estado': estado, 'texto': texto} for estado, texto in acciones(instance, usuario, timezone.now())]
        # El código abre puertas: solo lo ve quien lo entrega al paciente.
        if not es_gestion(usuario):
            datos.pop('codigo')
        return datos


# ---------- Equipos de las puertas ----------

class LatidoSerializer(serializers.Serializer):
    puerta = serializers.ChoiceField(choices=Lector.Puerta.choices, required=False)
    boton_salida = serializers.BooleanField(default=False)
    timbre = serializers.BooleanField(default=False)


class ConfirmacionSerializer(serializers.Serializer):
    abrio = serializers.BooleanField()


class AperturaSerializer(serializers.Serializer):
    manual = serializers.BooleanField(default=False)


class OrdenSerializer(serializers.ModelSerializer):
    detalle = serializers.CharField(source='get_estado_display', read_only=True)

    class Meta:
        model = Orden
        fields = ['id', 'equipo', 'estado', 'detalle', 'creada', 'vence']
