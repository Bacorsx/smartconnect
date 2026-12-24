"""Reglas de acceso. Es el único lugar del sistema que decide si alguien entra."""
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sensores.models import EventoAcceso, Sensor
from zonas.models import Departamento

from .models import Encargo, Estadia, PermisoZona, Turno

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
    if tarjeta.usuario is None:
        return no(Motivo.TARJETA_SIN_PERSONA)
    return decidir_persona(tarjeta.usuario, zona, ahora)


def decidir_persona(usuario, zona, ahora):
    """Las mismas reglas para la tarjeta y para la app: cambia cómo se identifica la persona, no qué puede abrir."""
    def no(motivo):
        return Decision(False, motivo)

    if not zona.is_active:
        return no(Motivo.ZONA_INACTIVA)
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


def bloquear(zona):
    """Hace que las acciones sobre una sala ocurran de a una. Se llama dentro de una transacción.

    La hora se consulta siempre DESPUÉS de bloquear. Si se anota antes, quien espera su turno
    llega con una hora vieja, y lo que hizo la persona anterior le parece del futuro: así
    entraban dos vehículos al último cupo.
    MySQL no aplica restricciones únicas condicionales, por eso no basta con la base.
    """
    return Departamento.objects.select_for_update().get(pk=zona.pk)


@transaction.atomic
def registrar_intento(uid, lector, ahora=None, simulado=False):
    """Decide y deja registro. Todo intento genera exactamente un evento.

    `ahora` y `simulado` existen para el simulador; un lector real nunca los envía.
    """
    zona = bloquear(lector.zona)
    ahora = ahora or timezone.now()
    uid = uid.strip().upper()
    tarjeta = Sensor.objects.select_related('usuario').filter(uid__iexact=uid).first()
    usuario = tarjeta.usuario if tarjeta else None
    decision = _aplicar(decidir(tarjeta, zona, ahora), zona, usuario, ahora, simulado)
    return _registrar(decision, zona, lector, ahora, simulado, sensor=tarjeta, uid_leido=uid, usuario=usuario)


@transaction.atomic
def registrar_solicitud(usuario, lector, ahora):
    """Igual que una lectura de tarjeta, pero la persona se identificó con su sesión en la app."""
    zona = bloquear(lector.zona)
    decision = _aplicar(decidir_persona(usuario, zona, ahora), zona, usuario, ahora)
    return _registrar(decision, zona, lector, ahora, False, usuario=usuario, detalle='Desde la app')


def _aplicar(decision, zona, usuario, ahora, simulado=False):
    """Consecuencias de permitir el paso: ocupa un cupo o deja a la persona a cargo."""
    if decision.permitido and not _ocupar_cupo(zona, ahora, simulado, usuario=usuario):
        return Decision(False, Motivo.SIN_CUPO)
    if decision.tomar_encargo:
        _iniciar_encargo(zona, usuario, ahora, simulado)
    return decision


def _registrar(decision, zona, lector, ahora, simulado, tipo='INTENTO', accion='ENTRAR', **quien):
    return EventoAcceso.objects.create(
        zona=zona, lector=lector, tipo=tipo, accion=accion,
        resultado='PERMITIDO' if decision.permitido else 'DENEGADO',
        motivo=decision.motivo, fecha_hora=ahora, simulado=simulado, **quien,
    )


# ---------- Pacientes con cita ----------

CITA_ANTES = timezone.timedelta(minutes=45)
CITA_DESPUES = timezone.timedelta(minutes=30)


def decidir_cita(cita, zona, ahora):
    """El código de la cita abre solo zonas de clientes. A box y rayos X se entra acompañado."""
    def no(motivo):
        return Decision(False, motivo)

    if not zona.is_active:
        return no(Motivo.ZONA_INACTIVA)
    if cita is None:
        return no(Motivo.CODIGO_NO_VALIDO)
    if cita.estado in (cita.Estado.CANCELADA, cita.Estado.NO_ASISTIO, cita.Estado.ATENDIDA):
        return no(Motivo.CITA_NO_VIGENTE)
    if not cita.inicio - CITA_ANTES <= ahora <= cita.fin + CITA_DESPUES:
        return no(Motivo.CITA_FUERA_DE_HORARIO)
    if zona.modo == Departamento.Modo.PUBLICO:
        return Decision(True, Motivo.CITA_VALIDA) if zona.en_horario_publico(ahora) else no(Motivo.SALA_CERRADA)
    if zona.modo == Departamento.Modo.ENCARGADO and zona.libre_con_encargado:
        abierta = encargo_vigente(encargo_abierto(zona, ahora), ahora)
        return Decision(True, Motivo.CITA_VALIDA) if abierta else no(Motivo.SALA_CERRADA)
    return no(Motivo.SOLO_ACOMPANADO)


@transaction.atomic
def registrar_codigo(codigo, lector, ahora=None, simulado=False, detalle=''):
    """Lectura del código de una cita. En recepción, además, marca la llegada del paciente."""
    from agenda.models import Cita
    from agenda.servicios import cambiar_estado

    zona = bloquear(lector.zona)
    ahora = ahora or timezone.now()
    cita = Cita.objects.filter(codigo=codigo.strip().upper()).first()
    decision = decidir_cita(cita, zona, ahora)
    if decision.permitido and not _ocupar_cupo(zona, ahora, simulado, cita=cita):
        decision = Decision(False, Motivo.SIN_CUPO)
    if (decision.permitido and zona.modo == Departamento.Modo.ENCARGADO
            and cita.estado in (Cita.Estado.RESERVADA, Cita.Estado.CONFIRMADA)):
        cambiar_estado(cita, Cita.Estado.EN_ESPERA, ahora=ahora)
    # El código no se guarda en el historial: basta con la cita.
    return _registrar(decision, zona, lector, ahora, simulado, cita=cita, detalle=detalle)


# ---------- Estacionamiento ----------

def _adentro(zona, ahora):
    return Estadia.objects.filter(zona=zona, salida__isnull=True, entrada__lte=ahora)


def _ocupar_cupo(zona, ahora, simulado, **quien):
    """Devuelve False si no queda cupo. Se llama con la sala bloqueada, así no se vende dos veces el último."""
    if zona.cupos is None:
        return True
    adentro = _adentro(zona, ahora)
    # Si ya figuraba adentro, no se registró su salida: se reemplaza y no ocupa dos cupos.
    if not adentro.filter(**quien).update(salida=ahora, salida_estimada=True) and adentro.count() >= zona.cupos:
        return False
    Estadia.objects.create(zona=zona, entrada=ahora, simulado=simulado, **quien)
    return True


@transaction.atomic
def registrar_salida(lector, uid='', codigo='', ahora=None, simulado=False):
    """Salir siempre se permite. Si no se sabe quién sale, se libera el cupo ocupado hace más tiempo."""
    from agenda.models import Cita

    zona = bloquear(lector.zona)
    ahora = ahora or timezone.now()
    uid = uid.strip().upper()
    tarjeta = Sensor.objects.select_related('usuario').filter(uid__iexact=uid).first() if uid else None
    cita = Cita.objects.filter(codigo=codigo.strip().upper()).first() if codigo else None
    usuario = tarjeta.usuario if tarjeta else None

    adentro = _adentro(zona, ahora)
    propia = adentro.filter(usuario=usuario) if usuario else adentro.filter(cita=cita) if cita else adentro.none()
    estadia = propia.first() or adentro.first()
    if estadia:
        estadia.salida, estadia.salida_estimada = ahora, not propia.exists()
        estadia.save(update_fields=['salida', 'salida_estimada'])
    return _registrar(Decision(True, Motivo.SALIDA), zona, lector, ahora, simulado, tipo='SALIDA', accion='SALIR',
                      sensor=tarjeta, uid_leido=uid, usuario=usuario, cita=cita)


def deshacer_cupo(evento):
    """La barrera no se movió: quien iba a entrar no entró, y quien iba a salir sigue adentro."""
    if evento.tipo == 'SALIDA':
        Estadia.objects.filter(zona=evento.zona, salida=evento.fecha_hora).update(salida=None, salida_estimada=False)
    elif evento.usuario_id or evento.cita_id:
        Estadia.objects.filter(
            zona=evento.zona, entrada=evento.fecha_hora, usuario=evento.usuario, cita=evento.cita, salida=None,
        ).update(salida=evento.fecha_hora, salida_estimada=True)


@transaction.atomic
def liberar_cupo(estadia):
    """Corrección manual cuando el vehículo ya no está."""
    Estadia.objects.filter(pk=estadia.pk, salida__isnull=True).update(salida=timezone.now(), salida_estimada=True)


def estado_estacionamientos(ahora=None):
    ahora = ahora or timezone.now()
    lugares = []
    for zona in Departamento.objects.filter(cupos__isnull=False).order_by('nombre'):
        adentro = list(_adentro(zona, ahora).select_related('usuario', 'cita__paciente'))
        lugares.append({'zona': zona, 'adentro': adentro, 'ocupados': len(adentro),
                        'libres': max(0, zona.cupos - len(adentro))})
    return lugares


# ---------- Encargados ----------

def _iniciar_encargo(zona, usuario, ahora, simulado=False):
    Encargo.objects.filter(zona=zona, fin__isnull=True, inicio__lte=ahora).update(fin=ahora, cierre=Encargo.Cierre.RELEVO)
    return Encargo.objects.create(zona=zona, usuario=usuario, inicio=ahora, simulado=simulado)


@transaction.atomic
def tomar_encargo(zona, usuario):
    zona = bloquear(zona)
    ahora = timezone.now()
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
    zona = bloquear(zona)
    ahora = ahora or timezone.now()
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
    elif zona.citas.filter(estado='EN_ATENCION').exists():
        raise ValidationError('Hay un paciente en atención en esta sala. Termina la atención antes de marcarla vacía.')

    encargo.fin = ahora
    encargo.cierre = Encargo.Cierre.TRASPASO if traspasar_a else Encargo.Cierre.SALA_VACIA
    encargo.save(update_fields=['fin', 'cierre'])
    if traspasar_a:
        return Encargo.objects.create(zona=zona, usuario=traspasar_a, inicio=ahora)
    return None


def salas_con_acciones(usuario, ahora):
    """Todas las salas, con lo que esta persona puede hacer en cada una. Lo usan el panel web y la app."""
    salas = estado_salas(ahora)
    for sala in salas:
        zona, encargo = sala['zona'], sala['encargo']
        sala['puede_retirar'] = bool(encargo) and (
            encargo.usuario_id == usuario.pk or usuario.rol == usuario.ROL_ADMIN)
        sala['puede_tomar'] = (
            zona.modo == Departamento.Modo.ENCARGADO and zona.is_active and sala['clase'] in ('cerrada', 'alerta')
            and puede_encargar(usuario, zona, ahora))
    return salas


def salas_a_cargo_de(usuario):
    """Salas que la persona puede llegar a tener a cargo."""
    return set(PermisoZona.objects.filter(usuario=usuario, puede_encargar=True).values_list('zona_id', flat=True))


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
        libres = None if zona.cupos is None else max(0, zona.cupos - _adentro(zona, ahora).count())
        salas.append({'zona': zona, 'encargo': encargo, 'clase': clase, 'texto': texto, 'libres': libres,
                      'marcas': [n >= libres for n in range(zona.cupos)][::-1] if zona.cupos and zona.cupos <= 20 else []})
    return salas
