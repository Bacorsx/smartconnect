"""Cambios de las citas. Las pantallas, la API y los lectores usan estas funciones."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accesos.servicios import encargo_abierto, encargo_vigente
from zonas.models import Departamento

from .models import Cita

Estado = Cita.Estado
MARCAS = {
    Estado.CONFIRMADA: 'confirmada_en', Estado.EN_ESPERA: 'llego_en',
    Estado.EN_ATENCION: 'atendido_en', Estado.ATENDIDA: 'terminado_en',
}


@transaction.atomic
def guardar_cita(cita):
    """Valida y guarda sin que otra reserva simultánea tome la misma hora."""
    # Quien reserve al mismo tiempo con este profesional o box espera aquí su turno.
    get_user_model().objects.select_for_update().get(pk=cita.profesional_id)
    Departamento.objects.select_for_update().get(pk=cita.box_id)
    if cita.pk and not cita.se_puede_editar:
        raise ValidationError('Solo se puede modificar una cita que aún no comienza.')
    cita.full_clean()
    cita.save()
    return cita


def es_gestion(usuario):
    return usuario.rol in (usuario.ROL_ADMIN, usuario.ROL_OPERADOR)


def _autorizar(cita, estado, actor):
    if es_gestion(actor):
        return
    propias = (Estado.EN_ATENCION, Estado.ATENDIDA)
    if cita.profesional_id != actor.pk or estado not in propias:
        raise ValidationError('No puedes hacer este cambio en la cita.')


@transaction.atomic
def cambiar_estado(cita, estado, actor=None, ahora=None):
    """Avanza la cita un paso. `actor` es None cuando el paciente marca su llegada en un lector."""
    ahora = ahora or timezone.now()
    cita = Cita.objects.select_for_update().select_related('box', 'profesional', 'paciente').get(pk=cita.pk)
    if actor is not None:
        _autorizar(cita, estado, actor)
    if estado not in Cita.PASOS.get(cita.estado, ()):
        nuevo = Estado(estado).label.lower() if estado in Estado.values else 'otro estado'
        raise ValidationError(f'Una cita {cita.get_estado_display().lower()} no puede pasar a {nuevo}.')
    if estado == Estado.EN_ESPERA and timezone.localdate(cita.inicio) != timezone.localdate(ahora):
        raise ValidationError('La llegada se marca el mismo día de la cita.')
    if estado == Estado.NO_ASISTIO and ahora < cita.inicio:
        raise ValidationError('Todavía no es la hora de la cita.')
    if estado == Estado.EN_ATENCION and not encargo_vigente(encargo_abierto(cita.box, ahora), ahora):
        raise ValidationError(f'{cita.box} no tiene encargado. El profesional debe abrirlo primero.')
    cita.estado = estado
    campos = ['estado']
    if estado in MARCAS:
        setattr(cita, MARCAS[estado], ahora)
        campos.append(MARCAS[estado])
    cita.save(update_fields=campos)
    return cita


@transaction.atomic
def eliminar_paciente(paciente):
    """Borra a quien no tiene citas. Si las tiene, quita sus datos personales y conserva las citas sin nombre."""
    pendientes = paciente.citas.filter(estado__in=[Estado.RESERVADA, Estado.CONFIRMADA])
    if paciente.citas.filter(estado__in=[Estado.EN_ESPERA, Estado.EN_ATENCION]).exists():
        raise ValidationError('El paciente está en la clínica ahora.')
    if not paciente.citas.exists():
        paciente.delete()
        return
    pendientes.update(estado=Estado.CANCELADA)
    paciente.nombre, paciente.telefono, paciente.correo = 'Paciente eliminado', '', ''
    paciente.save()
