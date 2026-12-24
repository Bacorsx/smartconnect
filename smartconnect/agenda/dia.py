"""Agenda de un día ordenada por box: citas, horas libres y sala de espera."""
from datetime import timedelta

from django.utils import timezone

from accesos.analisis import inicio_dia
from accesos.models import PermisoZona, Turno
from zonas.models import Departamento

from .models import Cita

Estado = Cita.Estado
PX_POR_MINUTO = 1.6
MINIMO_LIBRE = timedelta(minutes=30)
JORNADA = (9, 18)  # lo que se dibuja si no hay turnos ni citas


def boxes():
    return Departamento.objects.filter(is_active=True, atiende_pacientes=True).order_by('nombre')


def restar(tramo, ocupados):
    """Partes de `tramo` (inicio, fin) que no toca ningún tramo ocupado."""
    libres, (cursor, fin) = [], tramo
    for desde, hasta in sorted(ocupados):
        if hasta <= cursor or desde >= fin:
            continue
        if desde > cursor:
            libres.append((cursor, desde))
        cursor = max(cursor, hasta)
    if cursor < fin:
        libres.append((cursor, fin))
    return libres


def unir(tramos):
    unidos = []
    for desde, hasta in sorted(tramos):
        if unidos and desde <= unidos[-1][1]:
            unidos[-1] = (unidos[-1][0], max(unidos[-1][1], hasta))
        else:
            unidos.append((desde, hasta))
    return unidos


def _redondear(momento):
    """Al siguiente múltiplo de 5 minutos."""
    limpio = momento.replace(second=0, microsecond=0)
    falta = -limpio.minute % 5
    return limpio + timedelta(minutes=falta if limpio == momento or falta else 5)


def libres_por_box(zonas, turnos, citas, ahora):
    """Horas en que el box está libre y algún profesional que puede usarlo tiene turno y no está ocupado."""
    vigentes = [c for c in citas if c.estado not in Cita.LIBERAN_HORA]
    encargan = {}
    for usuario, zona in PermisoZona.objects.filter(
            puede_encargar=True, usuario__is_active=True, zona__in=zonas).values_list('usuario_id', 'zona_id'):
        encargan.setdefault(zona, set()).add(usuario)
    desde_ahora, libres = _redondear(ahora), {}
    for zona in zonas:
        ocupado_box = [(c.inicio, c.fin) for c in vigentes if c.box_id == zona.pk]
        tramos = []
        for turno in turnos:
            if turno.usuario_id in encargan.get(zona.pk, ()):
                ocupado = ocupado_box + [(c.inicio, c.fin) for c in vigentes if c.profesional_id == turno.usuario_id]
                tramos += restar((turno.inicio, turno.fin), ocupado)
        tramos = [(max(d, desde_ahora), h) for d, h in unir(tramos)]
        libres[zona.pk] = [(d, h) for d, h in tramos if h - d >= MINIMO_LIBRE]
    return libres


def cuadro(dia, citas, ahora):
    """Todo lo que la plantilla necesita para dibujar el día, con posiciones ya calculadas."""
    comienzo = inicio_dia(dia)
    termino = inicio_dia(dia + timedelta(days=1))
    zonas = list(boxes())
    turnos = list(Turno.objects.filter(
        inicio__lt=termino, fin__gt=comienzo, usuario__permisos_zona__puede_encargar=True,
        usuario__permisos_zona__zona__in=zonas).distinct())
    # Si una hora liberada se volvió a ocupar, se muestra solo la cita vigente.
    vigentes = [c for c in citas if c.estado not in Cita.LIBERAN_HORA]
    visibles = vigentes + [c for c in citas if c.estado == Estado.NO_ASISTIO and not any(
        v.box_id == c.box_id and v.inicio < c.fin and v.fin > c.inicio for v in vigentes)]
    extremos = [(max(t.inicio, comienzo), min(t.fin, termino)) for t in turnos] + [(c.inicio, c.fin) for c in visibles]
    if extremos:
        primera = timezone.localtime(min(d for d, _ in extremos)).replace(minute=0, second=0, microsecond=0)
        ultima = max(h for _, h in extremos)
    else:
        primera, ultima = (timezone.localtime(comienzo).replace(hour=h) for h in JORNADA)
    horas = []
    while not horas or horas[-1]['momento'] < ultima:
        momento = primera + timedelta(hours=len(horas))
        horas.append({'momento': momento, 'top': _px(momento - primera)})
    libres = libres_por_box(zonas, turnos, citas, ahora)

    def ubicar(desde, hasta):
        return {'inicio': desde, 'fin': hasta, 'top': _px(desde - primera), 'alto': _px(hasta - desde)}
    return {
        'horas': horas,
        'alto': horas[-1]['top'],
        'ahora': _px(ahora - primera) if primera <= ahora <= horas[-1]['momento'] else None,
        'columnas': [{
            'zona': z,
            'citas': [{'cita': c, **ubicar(c.inicio, c.fin)} for c in visibles if c.box_id == z.pk],
            'libres': [ubicar(d, h) for d, h in libres[z.pk]],
        } for z in zonas],
    }


def _px(duracion):
    # Texto, para que el formato de números en español no altere el estilo.
    return str(round(duracion.total_seconds() / 60 * PX_POR_MINUTO))


def en_espera(citas, ahora):
    """Quien llegó primero va arriba."""
    espera = sorted((c for c in citas if c.estado == Estado.EN_ESPERA), key=lambda c: c.llego_en)
    for c in espera:
        c.esperando = int((ahora - c.llego_en).total_seconds() // 60)
    return espera


def resumen_boxes(salas, citas):
    """Agrega a cada box quién está siendo atendido y qué cita sigue."""
    pendientes = (Estado.RESERVADA, Estado.CONFIRMADA, Estado.EN_ESPERA)
    for sala in salas:
        propias = [c for c in citas if c.box_id == sala['zona'].pk]
        sala['actual'] = next((c for c in propias if c.estado == Estado.EN_ATENCION), None)
        sala['proxima'] = next((c for c in propias if c.estado in pendientes), None)
    return salas


def citas_de(dia):
    return list(Cita.objects.filter(
        inicio__gte=inicio_dia(dia), inicio__lt=inicio_dia(dia + timedelta(days=1)),
    ).select_related('paciente', 'profesional', 'box'))
