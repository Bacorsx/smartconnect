"""Lo que muestra la app web. No decide nada: reúne lo que ya resuelven accesos y agenda."""
from django.core.cache import cache
from django.utils import timezone
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import NotFound, Throttled
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle

from accesos import equipos, servicios
from accesos.forms import RetiroForm
from accesos.models import Lector, Orden, Turno
from agenda import dia as agenda_dia
from agenda.servicios import cambio_del_paciente, cita_por_codigo, es_gestion, pasos_del_paciente
from zonas.models import Departamento

from .serializers import CitaSerializer, OrdenSerializer
from .views import _o_400, respuesta_apertura

# ---------- Personal ----------

@api_view(['GET'])
def inicio(request):
    """Turno, salas y citas de quien entró. Gestión recibe además el resumen de la clínica."""
    ahora, usuario = timezone.now(), request.user
    gestion = es_gestion(usuario)
    todas, citas = servicios.salas_con_acciones(usuario, ahora), agenda_dia.citas_de(timezone.localdate(ahora))
    propias = servicios.salas_a_cargo_de(usuario)
    mias = [c for c in citas if c.profesional_id == usuario.pk]
    turno = Turno.objects.filter(usuario=usuario, fin__gt=ahora).order_by('inicio').first()
    datos = {
        'nombre': usuario.name,
        'gestion': gestion,
        'turno': turno and {'inicio': turno.inicio, 'fin': turno.fin, 'ahora': turno.inicio <= ahora},
        'salas': [_sala(s, usuario, ahora) for s in todas if s['zona'].pk in propias],
        'citas': CitaSerializer(citas if gestion else mias, many=True, context={'request': request}).data,
    }
    if gestion:
        equipos.cerrar_vencidas(ahora)
        datos['clinica'] = {
            'salas': [{'id': s['zona'].pk, 'nombre': s['zona'].nombre, 'estado': s['clase'], 'texto': s['texto'],
                       'atiende': s['zona'].atiende_pacientes, 'libres': s['libres'], 'cupos': s['zona'].cupos}
                      for s in todas],
            'alertas': [{'id': a.pk, 'equipo': a.equipo.nombre, 'texto': a.get_tipo_display(), 'inicio': a.inicio}
                        for a in equipos.pendientes()[:20]],
        }
    return Response(datos)


def _sala(sala, usuario, ahora):
    zona, encargo = sala['zona'], sala['encargo']
    relevos = []
    if sala['puede_retirar']:
        opciones = RetiroForm(zona=zona, encargado=encargo.usuario, ahora=ahora).fields['traspasar_a'].queryset
        relevos = [{'id': u.pk, 'nombre': u.name} for u in opciones]
    return {
        'id': zona.pk, 'nombre': zona.nombre, 'estado': sala['clase'], 'texto': sala['texto'],
        'a_mi_cargo': bool(encargo) and encargo.usuario_id == usuario.pk,
        'puede_tomar': sala['puede_tomar'], 'puede_retirar': sala['puede_retirar'], 'relevos': relevos,
    }


@api_view(['GET'])
def puertas(request):
    return Response(equipos.puertas_de_persona(request.user, timezone.now()))


# ---------- Paciente ----------

FALLOS_MAXIMOS = 10
ESPERA_FALLOS = 15 * 60  # segundos


def _cita_o_404(request, ahora):
    """Busca la cita y frena a quien prueba códigos al azar. Solo cuentan los errores."""
    codigo = request.data.get('codigo', '') if isinstance(request.data, dict) else ''
    llave = f'codigos-errados-{BaseThrottle().get_ident(request)}'
    if cache.get(llave, 0) >= FALLOS_MAXIMOS:
        raise Throttled(detail='Demasiados códigos errados. Espera 15 minutos o llama a recepción.')
    cita = cita_por_codigo(codigo, ahora) if isinstance(codigo, str) else None
    if cita is None:
        cache.add(llave, 0, ESPERA_FALLOS)
        cache.incr(llave)
        raise NotFound
    return cita


def _para_paciente(cita, ahora):
    clientes = Departamento.objects.filter(modo=Departamento.Modo.PUBLICO, cupos__isnull=False, is_active=True)
    libres = {l['zona'].pk: l['libres'] for l in servicios.estado_estacionamientos(ahora)}
    return {
        'nombre': cita.paciente.nombre.split()[0], 'codigo': cita.codigo,
        'inicio': cita.inicio, 'fin': cita.fin, 'profesional': cita.profesional.name, 'box': cita.box.nombre,
        'estado': cita.estado, 'estado_texto': cita.get_estado_display(), 'pasos': pasos_del_paciente(cita, ahora),
        'abre_desde': cita.inicio - servicios.CITA_ANTES,
        'estacionamiento': sum(libres[z.pk] for z in clientes) if clientes else None,
        'estacionado': cita.estadia_set.filter(salida=None).exists(),
        'puertas': equipos.puertas_de_cita(cita, ahora),
    }


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def mi_cita(request):
    """Muestra la cita. Con `estado`, el paciente la confirma o la cancela."""
    ahora = timezone.now()
    cita = _cita_o_404(request, ahora)
    if request.data.get('estado'):
        cita = _o_400(cambio_del_paciente, cita, str(request.data['estado']), ahora)
    return Response(_para_paciente(cita, ahora))


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def mi_cita_abrir(request):
    cita = _cita_o_404(request, timezone.now())
    equipo = Lector.objects.filter(pk=_numero(request.data.get('equipo'))).first()
    if equipo is None:
        raise NotFound
    return respuesta_apertura(equipo, codigo=cita.codigo)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def mi_cita_orden(request):
    cita = _cita_o_404(request, timezone.now())
    equipos.cerrar_vencidas()
    orden = Orden.objects.filter(pk=_numero(request.data.get('orden')), evento__cita=cita).first()
    if orden is None:
        raise NotFound
    return Response(OrdenSerializer(orden).data)


def _numero(valor):
    return valor if type(valor) is int and 0 < valor < 2**63 else None
