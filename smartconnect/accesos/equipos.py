"""Conversación con los equipos de las puertas: órdenes, confirmaciones y alertas.

La API decide y ordena, el equipo ejecuta y confirma. Aquí no se decide quién entra:
eso está solo en `servicios.py`.
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from sensores.models import EventoAcceso
from zonas.models import Departamento

from . import servicios
from .models import Alerta, Lector, Orden

VIGENCIA_ORDEN = timedelta(seconds=10)      # una orden vieja nunca abre una puerta
ESPERA_RESPUESTA = timedelta(seconds=30)    # después de esto se avisa que no confirmó
DESCONEXION = timedelta(seconds=30)         # sin avisos por este tiempo, está desconectado
MARGEN_APERTURA = timedelta(seconds=20)     # entre recibir la orden y que alguien empuje la puerta
PUERTA_ABIERTA = timedelta(seconds=60)
VIGENCIA_TIMBRE = timedelta(seconds=30)     # entre presionar el botón de la puerta y pedir en la app

Estado = Orden.Estado


# ---------- Conexión ----------

def conectado(equipo, ahora):
    return bool(equipo.ultimo_contacto and ahora - equipo.ultimo_contacto <= DESCONEXION)


def registrar_contacto(equipo):
    """Si vuelve después de un corte, deja anotado cuánto duró.

    Los lectores que no controlan el cierre hablan solo cuando alguien pasa una tarjeta:
    en ellos el silencio no significa desconexión.
    """
    ahora = timezone.now()
    if equipo.controla_cierre and equipo.ultimo_contacto and not conectado(equipo, ahora):
        Alerta.objects.create(
            equipo=equipo, tipo=Alerta.Tipo.DESCONEXION, inicio=equipo.ultimo_contacto, fin=ahora)
    Lector.objects.filter(pk=equipo.pk).update(ultimo_contacto=ahora)


# ---------- Órdenes ----------

def _pasar(orden, desde, hacia, **campos):
    """Cambia el estado solo si nadie lo cambió antes. Así una orden no se entrega ni se cierra dos veces."""
    return bool(Orden.objects.filter(pk=orden.pk, estado__in=desde).update(estado=hacia, **campos))


def _crear_orden(evento, ahora, entregada=False):
    if evento.resultado != 'PERMITIDO' or not evento.lector.controla_cierre:
        return None
    return Orden.objects.create(
        equipo=evento.lector, evento=evento, creada=ahora, vence=ahora + VIGENCIA_ORDEN,
        estado=Estado.ENTREGADA if entregada else Estado.PENDIENTE, entregada=ahora if entregada else None)


def _atrasadas(ahora):
    return Orden.objects.filter(
        Q(estado=Estado.PENDIENTE, vence__lte=ahora)
        | Q(estado=Estado.ENTREGADA, entregada__lte=ahora - ESPERA_RESPUESTA))


def cerrar_vencidas():
    """Cierra las órdenes que ya no pueden cumplirse. Se llama al mostrar el estado, sin un proceso aparte."""
    for zona in Departamento.objects.filter(lectores__ordenes__in=_atrasadas(timezone.now())).distinct():
        with transaction.atomic():
            servicios.bloquear(zona)
            _cerrar_vencidas_de(zona, timezone.now())


def _cerrar_vencidas_de(zona, ahora):
    """Con la sala ya bloqueada."""
    for orden in _atrasadas(ahora).filter(equipo__zona=zona).select_related('evento', 'equipo'):
        if orden.estado == Estado.PENDIENTE:
            if _pasar(orden, [Estado.PENDIENTE], Estado.VENCIDA, terminada=ahora):
                servicios.deshacer_cupo(orden.evento)
        elif _pasar(orden, [Estado.ENTREGADA], Estado.SIN_RESPUESTA):
            # No se sabe si abrió: el cupo se conserva y una persona lo revisa.
            Alerta.objects.create(equipo=orden.equipo, tipo=Alerta.Tipo.SIN_RESPUESTA, inicio=orden.entregada)


@transaction.atomic
def atender_lectura(equipo, uid='', codigo=''):
    """Tarjeta o código leído en la puerta. La orden va en la misma respuesta, sin esperar otro aviso."""
    zona = servicios.bloquear(equipo.zona)
    ahora = timezone.now()
    _cerrar_vencidas_de(zona, ahora)
    if equipo.sentido == Lector.Sentido.SALIDA:
        evento = servicios.registrar_salida(equipo, uid=uid, codigo=codigo, ahora=ahora)
    elif codigo:
        evento = servicios.registrar_codigo(codigo, equipo, ahora=ahora)
    else:
        evento = servicios.registrar_intento(uid, equipo, ahora=ahora)
    return evento, _crear_orden(evento, ahora, entregada=True)


class FaltaTimbre(ValidationError):
    """La persona puede pedir abrir, pero nadie ha presionado el botón de esa puerta."""


@transaction.atomic
def solicitar_apertura(equipo, usuario=None, codigo='', manual=False):
    """Pide abrir desde la app o la web. Devuelve el evento y la orden, o el evento sin orden si se rechaza.

    Quien pide es una persona con sesión o un paciente con el código de su cita. Alguien debe
    presionar antes el botón de la puerta: así nadie la abre por error desde otra parte.
    `manual` es la apertura de un administrador, sin botón ni reglas. Queda registrada con su nombre.
    """
    zona = servicios.bloquear(equipo.zona)
    ahora = timezone.now()
    _cerrar_vencidas_de(zona, ahora)
    equipo = Lector.objects.select_related('zona').get(pk=equipo.pk)
    if not equipo.activo or not equipo.controla_cierre:
        raise ValidationError('Este equipo no abre puertas.')
    if manual and usuario.rol != usuario.ROL_ADMIN:
        raise ValidationError('Solo un administrador puede abrir sin pasar por las reglas.')
    if not manual and equipo.sentido == Lector.Sentido.SALIDA:
        raise ValidationError('La salida se abre desde adentro, no desde la app.')
    if not conectado(equipo, ahora):
        raise ValidationError('El equipo está desconectado. Usa la llave de respaldo.')
    if equipo.ordenes.filter(estado=Estado.PENDIENTE).exists():
        raise ValidationError('Ya hay una apertura en curso en esta puerta.')
    if not manual:
        if not equipo.timbre or ahora - equipo.timbre > VIGENCIA_TIMBRE:
            raise FaltaTimbre('Presiona el botón que está junto a la puerta.')
        Lector.objects.filter(pk=equipo.pk).update(timbre=None)  # cada toque sirve para una sola petición
    if manual:
        evento = EventoAcceso.objects.create(
            zona=equipo.zona, lector=equipo, usuario=usuario, tipo='MANUAL', accion='ABRIR',
            resultado='PERMITIDO', motivo=EventoAcceso.Motivo.MANUAL, fecha_hora=ahora)
    elif codigo:
        evento = servicios.registrar_codigo(codigo, equipo, ahora=ahora, detalle='Desde la app')
    else:
        evento = servicios.registrar_solicitud(usuario, equipo, ahora)
    return evento, _crear_orden(evento, ahora)


@transaction.atomic
def confirmar(equipo, orden_id, abrio):
    """El equipo informa el resultado. Repetir la misma confirmación no cambia nada."""
    servicios.bloquear(equipo.zona)
    ahora = timezone.now()
    orden = Orden.objects.select_related('evento').filter(pk=orden_id, equipo=equipo).first()
    if orden is None:
        raise Orden.DoesNotExist
    final = Estado.EJECUTADA if abrio else Estado.FALLIDA
    if _pasar(orden, [Estado.ENTREGADA, Estado.SIN_RESPUESTA], final, terminada=ahora):
        if not abrio:
            servicios.deshacer_cupo(orden.evento)
            Alerta.objects.create(equipo=equipo, tipo=Alerta.Tipo.FALLA, inicio=ahora)
    orden.refresh_from_db()
    if orden.estado != final:
        raise ValidationError('La orden ya no admite esa confirmación.')
    return orden


# ---------- Aviso periódico del equipo ----------

@transaction.atomic
def latido(equipo, puerta='', boton_salida=False, timbre=False):
    """El equipo dice cómo está la puerta y recibe la orden que tenga pendiente, si hay una."""
    zona = servicios.bloquear(equipo.zona)
    ahora = timezone.now()
    _cerrar_vencidas_de(zona, ahora)
    equipo = Lector.objects.get(pk=equipo.pk)
    if timbre:
        equipo.timbre = ahora
        equipo.save(update_fields=['timbre'])
    if puerta:
        _anotar_puerta(equipo, puerta, boton_salida, ahora)
    orden = equipo.ordenes.filter(estado=Estado.PENDIENTE).order_by('creada').first()
    if orden and _pasar(orden, [Estado.PENDIENTE], Estado.ENTREGADA, entregada=ahora):
        orden.refresh_from_db()
        return orden
    return None


def _anotar_puerta(equipo, puerta, boton_salida, ahora):
    abiertas = equipo.alertas.filter(tipo=Alerta.Tipo.ABIERTA, fin=None)
    if puerta != equipo.puerta:
        if puerta == Lector.Puerta.CERRADA:
            abiertas.update(fin=ahora)
        elif equipo.puerta and not boton_salida and not _hubo_orden(equipo, ahora):
            Alerta.objects.create(equipo=equipo, tipo=Alerta.Tipo.FORZADA, inicio=ahora)
        equipo.puerta, equipo.puerta_desde = puerta, ahora
        equipo.save(update_fields=['puerta', 'puerta_desde'])
    elif (puerta == Lector.Puerta.ABIERTA and ahora - equipo.puerta_desde >= PUERTA_ABIERTA
            and not abiertas.exists()):
        Alerta.objects.create(equipo=equipo, tipo=Alerta.Tipo.ABIERTA, inicio=equipo.puerta_desde)


def _hubo_orden(equipo, ahora):
    # Se mira la sala completa: el lector de entrada y el de salida pueden compartir la puerta.
    ordenes = Orden.objects.filter(equipo__zona=equipo.zona_id, entregada__gte=ahora - MARGEN_APERTURA)
    return ordenes.exclude(estado=Estado.FALLIDA).exists()


# ---------- Puertas que alguien puede abrir desde la app ----------

def _puertas(decidir, ahora, ocultar):
    filas = []
    equipos = Lector.objects.filter(activo=True, controla_cierre=True, sentido=Lector.Sentido.ENTRADA)
    for equipo in equipos.select_related('zona').order_by('zona__nombre', 'nombre'):
        decision = decidir(equipo.zona)
        if decision.motivo in ocultar:
            continue
        en_linea = conectado(equipo, ahora)
        detalle = EventoAcceso.Motivo(decision.motivo).label if en_linea else 'Equipo desconectado'
        filas.append({'id': equipo.pk, 'nombre': equipo.nombre, 'zona': equipo.zona.nombre,
                      'puede': decision.permitido and en_linea, 'detalle': detalle})
    return filas


def puertas_de_persona(usuario, ahora):
    """Las reglas se vuelven a aplicar al pedir la apertura: esto solo evita mostrar botones inútiles."""
    return _puertas(lambda zona: servicios.decidir_persona(usuario, zona, ahora), ahora,
                    ocultar=(EventoAcceso.Motivo.SIN_PERMISO, EventoAcceso.Motivo.ZONA_INACTIVA))


def puertas_de_cita(cita, ahora):
    return _puertas(lambda zona: servicios.decidir_cita(cita, zona, ahora), ahora,
                    ocultar=(EventoAcceso.Motivo.SOLO_ACOMPANADO, EventoAcceso.Motivo.ZONA_INACTIVA))


# ---------- Pantalla ----------

def pendientes():
    return Alerta.objects.filter(revisada=None).select_related('equipo__zona')


def estado_equipos(ahora=None):
    """Resumen para el panel y la API. `clase` indica el estado sin depender solo del color."""
    ahora = ahora or timezone.now()
    filas = []
    for equipo in Lector.objects.filter(activo=True).select_related('zona').order_by('zona__nombre', 'sentido'):
        en_linea = conectado(equipo, ahora)
        if not equipo.controla_cierre:
            clase, texto = 'lector', 'Solo lee tarjetas'
        elif equipo.ultimo_contacto is None:
            clase, texto = 'alerta', 'Nunca se ha conectado'
        elif en_linea:
            clase, texto = 'conectado', 'Conectado'
        else:
            clase, texto = 'alerta', 'Desconectado'
        filas.append({
            'equipo': equipo, 'clase': clase, 'texto': texto, 'conectado': en_linea,
            # Sin conexión, lo último que informó la puerta ya no es confiable.
            'puerta': equipo.get_puerta_display() if en_linea else '',
            'orden': equipo.ordenes.select_related('evento__usuario', 'evento__cita').first(),
        })
    return filas
