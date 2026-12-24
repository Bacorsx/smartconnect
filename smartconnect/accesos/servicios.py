"""Reglas de acceso. Es el único lugar del sistema que decide si alguien entra."""
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sensores.models import EventoAcceso, Sensor
from zonas.models import Departamento

from .models import Encargo, PermisoZona, Turno

Motivo = EventoAcceso.Motivo


@dataclass(frozen=True)
class Decision:
    permitido: bool
    motivo: str
    tomar_encargo: bool = False


def en_turno(usuario, ahora, anticipo=0):
    limite = ahora + timezone.timedelta(minutes=anticipo)
    return Turno.objects.filter(usuario=usuario, inicio__lte=limite, fin__gt=ahora).exists()


def encargo_abierto(zona, ahora):
    abiertos = Encargo.objects.filter(zona=zona, fin__isnull=True, inicio__lte=ahora)
    return abiertos.select_related('usuario').order_by('-inicio').first()


def encargo_vigente(encargo, ahora):
    """Quien olvida marcar su retiro deja de sostener la sala al terminar su turno.

    Debe ser el mismo turno en que tomó la sala: el del día siguiente no la reabre solo.
    """
    return bool(
        encargo and encargo.usuario.is_active
        and Turno.objects.filter(usuario=encargo.usuario, inicio__lte=encargo.inicio, fin__gt=ahora).exists()
    )


def puede_encargar(usuario, zona, ahora):
    return (
        usuario.is_active
        and PermisoZona.objects.filter(usuario=usuario, zona=zona, puede_encargar=True).exists()
        and en_turno(usuario, ahora)
    )


def decidir(tarjeta, zona, ahora):
    """Evalúa las reglas en orden y devuelve la primera que rechaza. No escribe en la base."""
    def no(motivo):
        return Decision(False, motivo)

    if not zona.is_active:
        return no(Motivo.ZONA_INACTIVA)
    if tarjeta is None:
        return no(Motivo.TARJETA_DESCONOCIDA)
    if tarjeta.estado != 'ACTIVO':
        return no(Motivo.TARJETA_NO_ACTIVA)
    usuario = tarjeta.usuario
    if usuario is None:
        return no(Motivo.TARJETA_SIN_PERSONA)
    if not usuario.is_active:
        return no(Motivo.PERSONA_INACTIVA)

    if zona.en_horario_publico(ahora):
        return Decision(True, Motivo.HORARIO_PUBLICO)

    con_encargado = zona.modo == Departamento.Modo.ENCARGADO
    encargo = encargo_abierto(zona, ahora) if con_encargado else None
    vigente = encargo_vigente(encargo, ahora)
    if vigente and zona.libre_con_encargado:
        return Decision(True, Motivo.ABIERTA_POR_ENCARGADO)

    permiso = PermisoZona.objects.filter(usuario=usuario, zona=zona).first()
    if permiso is None:
        return no(Motivo.SIN_PERMISO)
    if permiso.desde and ahora < permiso.desde or permiso.hasta and ahora >= permiso.hasta:
        return no(Motivo.PERMISO_FUERA_DE_FECHA)
    if not permiso.es_temporal and not en_turno(usuario, ahora, zona.minutos_anticipo):
        return no(Motivo.FUERA_DE_TURNO)

    if not con_encargado:
        return Decision(True, Motivo.AUTORIZADO)
    if permiso.momento == PermisoZona.Momento.SIN_ENCARGADO:
        return no(Motivo.SALA_EN_USO) if vigente else Decision(True, Motivo.AUTORIZADO)
    if vigente:
        return Decision(True, Motivo.AUTORIZADO)
    if puede_encargar(usuario, zona, ahora):
        return Decision(True, Motivo.ABRE_COMO_ENCARGADO, tomar_encargo=True)
    return no(Motivo.SIN_ENCARGADO)


def _bloquear(zona):
    # MySQL no aplica restricciones únicas condicionales. Bloquear la fila de la sala
    # evita que dos lecturas simultáneas dejen dos encargados.
    return Departamento.objects.select_for_update().get(pk=zona.pk)


@transaction.atomic
def registrar_intento(uid, lector, ahora=None, simulado=False):
    """Decide y deja registro. Todo intento genera exactamente un evento.

    `ahora` y `simulado` existen para el simulador; un lector real nunca los envía.
    """
    ahora = ahora or timezone.now()
    zona = _bloquear(lector.zona)
    uid = uid.strip().upper()
    tarjeta = Sensor.objects.select_related('usuario').filter(uid__iexact=uid).first()
    decision = decidir(tarjeta, zona, ahora)
    if decision.tomar_encargo:
        _iniciar_encargo(zona, tarjeta.usuario, ahora, simulado)
    return EventoAcceso.objects.create(
        sensor=tarjeta,
        uid_leido=uid,
        usuario=tarjeta.usuario if tarjeta else None,
        zona=zona,
        lector=lector,
        tipo='INTENTO',
        accion='ENTRAR',
        resultado='PERMITIDO' if decision.permitido else 'DENEGADO',
        motivo=decision.motivo,
        fecha_hora=ahora,
        simulado=simulado,
    )


def _iniciar_encargo(zona, usuario, ahora, simulado=False):
    Encargo.objects.filter(zona=zona, fin__isnull=True, inicio__lte=ahora).update(fin=ahora, cierre=Encargo.Cierre.RELEVO)
    return Encargo.objects.create(zona=zona, usuario=usuario, inicio=ahora, simulado=simulado)


@transaction.atomic
def tomar_encargo(zona, usuario):
    ahora = timezone.now()
    zona = _bloquear(zona)
    if zona.modo != Departamento.Modo.ENCARGADO or not zona.is_active:
        raise ValidationError('Esta sala no abre con encargado.')
    if not puede_encargar(usuario, zona, ahora):
        raise ValidationError('Necesitas turno vigente y permiso para quedar a cargo de esta sala.')
    if encargo_vigente(encargo_abierto(zona, ahora), ahora):
        raise ValidationError('La sala ya tiene encargado. Debe traspasarla.')
    return _iniciar_encargo(zona, usuario, ahora)


@transaction.atomic
def retirar_encargo(zona, actor, traspasar_a=None, sala_vacia=False, ahora=None):
    """El encargado no puede retirarse sin traspasar la sala o confirmar que quedó vacía."""
    ahora = ahora or timezone.now()
    zona = _bloquear(zona)
    encargo = encargo_abierto(zona, ahora)
    if encargo is None:
        raise ValidationError('Esta sala no tiene encargado.')
    if actor.pk != encargo.usuario_id and actor.rol != actor.ROL_ADMIN:
        raise ValidationError('Solo el encargado o un administrador puede marcar el retiro.')
    if bool(traspasar_a) == bool(sala_vacia):
        raise ValidationError('Elige una opción: traspasar la sala o confirmar que quedó vacía.')
    if traspasar_a:
        if traspasar_a.pk == encargo.usuario_id:
            raise ValidationError('Elige a una persona distinta del encargado actual.')
        if not puede_encargar(traspasar_a, zona, ahora):
            raise ValidationError('Esa persona no tiene turno vigente o permiso para quedar a cargo.')

    encargo.fin = ahora
    encargo.cierre = Encargo.Cierre.TRASPASO if traspasar_a else Encargo.Cierre.SALA_VACIA
    encargo.save(update_fields=['fin', 'cierre'])
    if traspasar_a:
        return Encargo.objects.create(zona=zona, usuario=traspasar_a, inicio=ahora)
    return None


def estado_salas(ahora=None):
    """Resumen para el panel. `clase` indica el estado sin depender solo del color."""
    ahora = ahora or timezone.now()
    salas = []
    for zona in Departamento.objects.order_by('nombre'):
        encargo = encargo_abierto(zona, ahora) if zona.modo == Departamento.Modo.ENCARGADO else None
        if not zona.is_active:
            clase, texto = 'cerrada', 'Desactivada'
        elif zona.modo == Departamento.Modo.PUBLICO:
            abierta = zona.en_horario_publico(ahora)
            clase, texto = ('abierta', 'Abierta al público') if abierta else ('cerrada', 'Fuera de horario')
        elif zona.modo == Departamento.Modo.AUTORIZADOS:
            clase, texto = 'tarjeta', 'Solo con tarjeta autorizada'
        elif encargo is None:
            clase, texto = 'cerrada', 'Sin encargado'
        elif encargo_vigente(encargo, ahora):
            clase, texto = 'abierta', f'A cargo de {encargo.usuario.name}'
        else:
            clase, texto = 'alerta', f'{encargo.usuario.name} terminó su turno sin marcar retiro'
        salas.append({'zona': zona, 'encargo': encargo, 'clase': clase, 'texto': texto})
    return salas
