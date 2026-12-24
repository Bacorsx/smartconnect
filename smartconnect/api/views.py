import logging
from datetime import timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, connection
from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_date

from rest_framework import permissions, status, viewsets
from rest_framework.decorators import (
    action, api_view, authentication_classes, permission_classes,
)
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accesos import equipos, servicios
from accesos.analisis import inicio_dia
from accesos.autenticacion import EsLector, LectorAuthentication
from accesos.models import Encargo, Lector, Orden, PermisoZona, Turno
from agenda.models import Cita, Paciente
from agenda.servicios import cambiar_estado, es_gestion

from zonas.models import Departamento
from sensores.models import Sensor, EventoAcceso
from .serializers import (
    DepartamentoSerializer,
    SensorSerializer,
    AperturaSerializer,
    CitaSerializer,
    ConfirmacionSerializer,
    EventoAccesoSerializer,
    EncargoSerializer,
    IntentoSerializer,
    LatidoSerializer,
    OrdenSerializer,
    PacienteSerializer,
    PermisoZonaSerializer,
    RetiroSerializer,
    TurnoSerializer,
)
from .permissions import EsGestion, IsAdminOrReadOnly

logger = logging.getLogger(__name__)


# ---------- Endpoints informativos ----------

@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def health(request):
    """Responde 503 si la base no contesta: un sitio sin base no está sano."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except DatabaseError:
        logger.exception('La base de datos no responde')
        return Response({"status": "sin base de datos"}, status=503)
    return Response({"status": "ok"})


@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def info(request):
    return Response({
        "autor": "Isaac Catalán",
        "institucion": "INACAP",
        "asignatura": "Programación Back End",
        "proyecto": "SmartConnect",
        "descripcion": (
            "API RESTful para gestión de sensores RFID, zonas, "
            "eventos de acceso y equipos de las puertas."
        ),
        "version": "1.0"
    })


def _o_400(funcion, *args, **kwargs):
    """Traduce una regla de negocio incumplida a una respuesta 400."""
    try:
        return funcion(*args, **kwargs)
    except equipos.FaltaTimbre:
        raise
    except DjangoValidationError as e:
        raise ValidationError({'detalle': e.messages})


def _fecha_o_400(nombre, texto):
    try:
        fecha = parse_date(texto)
        inicio_dia(fecha + timedelta(days=1))
        return fecha
    except (ValueError, TypeError, OverflowError):
        raise ValidationError({nombre: 'Usa el formato AAAA-MM-DD.'})


# ---------- ViewSets CRUD ----------

class DepartamentoViewSet(viewsets.ModelViewSet):
    queryset = Departamento.objects.all()
    serializer_class = DepartamentoSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_object(self):
        try:
            return super().get_object()
        except Http404:
            raise NotFound("Departamento / zona no encontrada.")

    # Un encargado puede no tener rol de gestión: basta con estar identificado,
    # y el servicio comprueba si le corresponde.
    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def tomar_encargo(self, request, pk=None):
        encargo = _o_400(servicios.tomar_encargo, self.get_object(), request.user)
        return Response(EncargoSerializer(encargo).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def retirar_encargo(self, request, pk=None):
        datos = RetiroSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        nuevo = _o_400(servicios.retirar_encargo, self.get_object(), request.user, **datos.validated_data)
        return Response({'encargado': EncargoSerializer(nuevo).data if nuevo else None})

    @action(detail=False)
    def estado(self, request):
        return Response([
            {'id': s['zona'].pk, 'nombre': s['zona'].nombre, 'estado': s['clase'], 'texto': s['texto']}
            for s in servicios.estado_salas()
        ])


class SensorViewSet(viewsets.ModelViewSet):
    queryset = Sensor.objects.select_related('departamento', 'usuario')
    serializer_class = SensorSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_object(self):
        try:
            return super().get_object()
        except Http404:
            raise NotFound("Sensor no encontrado.")

    # Acción extra para cambiar estado desde la API
    @action(detail=True, methods=['post'])
    def cambiar_estado(self, request, pk=None):
        sensor = self.get_object()
        nuevo_estado = request.data.get('estado')

        serializer = SensorSerializer(
            sensor,
            data={'estado': nuevo_estado},
            partial=True
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(serializer.data)


class PermisoZonaViewSet(viewsets.ModelViewSet):
    queryset = PermisoZona.objects.select_related('usuario', 'zona')
    serializer_class = PermisoZonaSerializer
    permission_classes = [IsAdminOrReadOnly]


class TurnoViewSet(viewsets.ModelViewSet):
    queryset = Turno.objects.select_related('usuario')
    serializer_class = TurnoSerializer
    permission_classes = [IsAdminOrReadOnly]


class EncargoViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Encargo.objects.select_related('usuario')
    serializer_class = EncargoSerializer
    permission_classes = [IsAdminOrReadOnly]


class PacienteViewSet(viewsets.ModelViewSet):
    """Sin DELETE: eliminar datos personales tiene su propia confirmación en la web."""
    queryset = Paciente.objects.all()
    serializer_class = PacienteSerializer
    permission_classes = [EsGestion]
    http_method_names = ['get', 'post', 'put', 'patch', 'head', 'options']


class CitaViewSet(viewsets.ModelViewSet):
    """Gestión ve todas; cada profesional, solo las suyas. Filtro: dia (AAAA-MM-DD)."""
    queryset = Cita.objects.select_related('paciente', 'profesional', 'box')
    serializer_class = CitaSerializer
    http_method_names = ['get', 'post', 'put', 'patch', 'head', 'options']

    def get_permissions(self):
        libres = ('list', 'retrieve', 'estado')
        return [IsAuthenticated() if self.action in libres else EsGestion()]

    def get_queryset(self):
        citas = super().get_queryset()
        if not es_gestion(self.request.user):
            citas = citas.filter(profesional=self.request.user)
        if self.request.query_params.get('dia'):
            dia = _fecha_o_400('dia', self.request.query_params['dia'])
            citas = citas.filter(inicio__gte=inicio_dia(dia), inicio__lt=inicio_dia(dia + timedelta(days=1)))
        return citas

    @action(detail=True, methods=['post'])
    def estado(self, request, pk=None):
        cita = _o_400(cambiar_estado, self.get_object(), str(request.data.get('estado', '')), request.user)
        return Response(self.get_serializer(cita).data)


@api_view(['GET'])
@permission_classes([EsGestion])
def estacionamiento(request):
    return Response([
        {'zona': l['zona'].pk, 'nombre': l['zona'].nombre, 'cupos': l['zona'].cupos,
         'ocupados': l['ocupados'], 'libres': l['libres']}
        for l in servicios.estado_estacionamientos()
    ])


class Paginacion(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'por_pagina'
    max_page_size = 500


class EventoAccesoViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Historial de accesos. Filtros: resultado, motivo, zona, desde y hasta (AAAA-MM-DD).
    """
    queryset = EventoAcceso.objects.select_related('usuario', 'zona')
    serializer_class = EventoAccesoSerializer
    permission_classes = [IsAdminOrReadOnly]
    pagination_class = Paginacion

    def get_queryset(self):
        eventos, params = super().get_queryset(), self.request.query_params
        for campo in ('resultado', 'motivo'):
            if params.get(campo):
                eventos = eventos.filter(**{campo: params[campo].upper()})
        if params.get('zona'):
            if not params['zona'].isdecimal():
                raise ValidationError({'zona': 'Debe ser el número de la sala.'})
            eventos = eventos.filter(zona_id=params['zona'])
        for nombre, filtro, extra in (('desde', 'fecha_hora__gte', 0), ('hasta', 'fecha_hora__lt', 1)):
            if params.get(nombre):
                fecha = _fecha_o_400(nombre, params[nombre])
                eventos = eventos.filter(**{filtro: inicio_dia(fecha + timedelta(days=extra))})
        return eventos


# ---------- Intento de acceso (lo envía el lector) ----------

@api_view(['POST'])
@authentication_classes([LectorAuthentication])
@permission_classes([EsLector])
def intento_acceso_uid(request):
    lector = request.auth
    es_salida = lector.sentido == Lector.Sentido.SALIDA
    datos = IntentoSerializer(data=request.data, context={'es_salida': es_salida})
    datos.is_valid(raise_exception=True)
    evento, orden = equipos.atender_lectura(lector, **datos.validated_data)
    permitido = evento.resultado == 'PERMITIDO'
    return Response(
        {
            'resultado': evento.resultado,
            'motivo': evento.motivo,
            'detalle': evento.get_motivo_display(),
            'orden': _para_equipo(orden),
        },
        status=status.HTTP_200_OK if permitido else status.HTTP_403_FORBIDDEN,
    )


def _para_equipo(orden):
    # La placa no tiene reloj confiable: recibe segundos restantes, no una hora.
    if orden is None:
        return None
    return {'id': orden.pk, 'accion': 'ABRIR', 'segundos': max(0, int((orden.vence - timezone.now()).total_seconds()))}


# ---------- Órdenes: las recoge y confirma el equipo ----------

@api_view(['POST'])
@authentication_classes([LectorAuthentication])
@permission_classes([EsLector])
def equipo_latido(request):
    """Aviso de cada segundo: "sigo aquí, la puerta está así". Devuelve la orden pendiente, si hay."""
    datos = LatidoSerializer(data=request.data)
    datos.is_valid(raise_exception=True)
    return Response({'orden': _para_equipo(equipos.latido(request.auth, **datos.validated_data))})


@api_view(['POST'])
@authentication_classes([LectorAuthentication])
@permission_classes([EsLector])
def equipo_confirmar(request, pk):
    datos = ConfirmacionSerializer(data=request.data)
    datos.is_valid(raise_exception=True)
    try:
        orden = _o_400(equipos.confirmar, request.auth, pk, datos.validated_data['abrio'])
    except Orden.DoesNotExist:
        raise NotFound('Orden no encontrada.')
    return Response(OrdenSerializer(orden).data)


# ---------- Equipos: los usan la app y la web ----------

@api_view(['GET'])
@permission_classes([EsGestion])
def equipo_lista(request):
    equipos.cerrar_vencidas()
    return Response([
        {'id': e['equipo'].pk, 'nombre': e['equipo'].nombre, 'zona': e['equipo'].zona_id,
         'abre_puerta': e['equipo'].controla_cierre, 'estado': e['texto'], 'puerta': e['puerta'] or None,
         'ultimo_contacto': e['equipo'].ultimo_contacto}
        for e in equipos.estado_equipos()
    ])


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def equipo_abrir(request, pk):
    """Responde 202 porque la puerta aún no se abre: el resultado se consulta en la orden."""
    equipo = Lector.objects.filter(pk=pk).first()
    if equipo is None:
        raise NotFound('Equipo no encontrado.')
    datos = AperturaSerializer(data=request.data)
    datos.is_valid(raise_exception=True)
    return respuesta_apertura(equipo, usuario=request.user, **datos.validated_data)


def respuesta_apertura(equipo, **quien):
    try:
        evento, orden = _o_400(equipos.solicitar_apertura, equipo, **quien)
    except equipos.FaltaTimbre as e:
        # 409: el pedido es correcto, pero falta que alguien presione el botón de la puerta.
        return Response({'codigo': 'falta_timbre', 'detail': e.messages[0]}, status=status.HTTP_409_CONFLICT)
    return Response(
        {'resultado': evento.resultado, 'motivo': evento.motivo, 'detalle': evento.get_motivo_display(),
         'orden': OrdenSerializer(orden).data if orden else None},
        status=status.HTTP_202_ACCEPTED if orden else status.HTTP_403_FORBIDDEN)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def orden_detalle(request, pk):
    """Cada persona consulta solo las aperturas que pidió; gestión, todas."""
    equipos.cerrar_vencidas()
    ordenes = Orden.objects.all() if es_gestion(request.user) else Orden.objects.filter(evento__usuario=request.user)
    orden = ordenes.filter(pk=pk).first()
    if orden is None:
        raise NotFound('Orden no encontrada.')
    return Response(OrdenSerializer(orden).data)
