"""Indicadores y alertas a partir del historial.

Los eventos se leen una vez y se agrupan en Python. Agrupar por hora local en MySQL
exige instalar sus tablas de zonas horarias, y sin ellas devuelve resultados vacíos.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median

from django.utils import timezone

from sensores.models import EventoAcceso

from .models import Encargo
from .servicios import encargo_vigente

# Umbrales de las alertas. Son decisiones de diseño: conviene ajustarlos con datos reales.
RAFAGA_RECHAZOS = 3
RAFAGA_MINUTOS = 10
CLINICA_ABRE, CLINICA_CIERRA = 7, 22
VOLUMEN_VECES = 2        # veces sobre la mediana diaria de la sala
VOLUMEN_MINIMO = 6       # accesos por encima de la mediana, para ignorar salas de poco uso
VOLUMEN_DIAS = 10        # días de historia necesarios para saber qué es "normal"
DIAS_REFERENCIA = 90

Motivo = EventoAcceso.Motivo


def inicio_dia(dia):
    return timezone.make_aware(datetime.combine(dia, time.min))


@dataclass(frozen=True)
class Fila:
    momento: datetime  # en hora local
    zona_id: int
    zona: str
    uid: str
    persona: str
    permitido: bool
    motivo: str


@dataclass(frozen=True)
class Alerta:
    tipo: str
    momento: datetime
    zona: str
    texto: str

    @property
    def nombre(self):
        return NOMBRES_ALERTA[self.tipo]


NOMBRES_ALERTA = {
    'RAFAGA': 'Rechazos seguidos',
    'CERRADA': 'Intento con la clínica cerrada',
    'VOLUMEN': 'Uso mayor al habitual',
    'OLVIDO': 'Retiro sin marcar',
}


def leer(desde, hasta, zona_id=None):
    """Lecturas de tarjeta entre dos fechas locales, ambas incluidas."""
    eventos = EventoAcceso.objects.filter(
        tipo='INTENTO', fecha_hora__gte=inicio_dia(desde), fecha_hora__lt=inicio_dia(hasta + timedelta(days=1)))
    if zona_id:
        eventos = eventos.filter(zona_id=zona_id)
    campos = ('fecha_hora', 'zona_id', 'zona__nombre', 'uid_leido', 'usuario__name', 'cita_id', 'resultado', 'motivo')
    return [
        Fila(timezone.localtime(f), z, zn or 'Sala eliminada', uid, persona or ('Paciente con cita' if cita else 'Tarjeta sin persona'), r == 'PERMITIDO', m)
        for f, z, zn, uid, persona, cita, r, m in eventos.order_by('fecha_hora', 'id').values_list(*campos)
    ]


def tasa_rechazo(filas):
    return 100 * sum(not f.permitido for f in filas) / len(filas) if filas else None


def por_dia(filas, desde, hasta):
    """Un registro por día del período, también los días sin accesos."""
    total, rechazos = Counter(), Counter()
    for f in filas:
        total[f.momento.date()] += 1
        rechazos[f.momento.date()] += not f.permitido
    dias = [desde + timedelta(days=n) for n in range((hasta - desde).days + 1)]
    return [{'dia': d, 'total': total[d], 'rechazos': rechazos[d]} for d in dias]


def por_hora_y_sala(filas):
    """Entradas permitidas por sala y hora. Devuelve las horas y las filas de la tabla."""
    cuenta = Counter((f.zona, f.momento.hour) for f in filas if f.permitido)
    if not cuenta:
        return [], []
    horas = range(min(h for _, h in cuenta), max(h for _, h in cuenta) + 1)
    mayor = max(cuenta.values())
    tabla = []
    for sala in sorted({z for z, _ in cuenta}):
        # nivel 0 a 5: intensidad del color; 0 queda reservado para "sin entradas"
        celdas = [{'n': cuenta[sala, h], 'nivel': -(-5 * cuenta[sala, h] // mayor), 'hora': h} for h in horas]
        tabla.append({'sala': sala, 'celdas': celdas, 'total': sum(c['n'] for c in celdas)})
    return list(horas), tabla


def _texto_motivo(motivo):
    return Motivo(motivo).label if motivo in Motivo.values else 'Sin registro'


def por_motivo(filas):
    cuenta = Counter(f.motivo for f in filas if not f.permitido).most_common()
    mayor = cuenta[0][1] if cuenta else 0
    return [
        {'motivo': _texto_motivo(m), 'n': n, 'ancho': round(100 * n / mayor)}
        for m, n in cuenta
    ]


def _quien(fila):
    if fila.persona != 'Tarjeta sin persona':
        return fila.persona
    return f'Tarjeta {fila.uid}' if fila.uid else 'Códigos de cita'


def _rafagas(filas):
    """Tres o más rechazos de la misma tarjeta en diez minutos. Los seguidos forman una sola alerta."""
    grupos = defaultdict(list)
    for f in filas:
        # Con la clínica cerrada ya hay una alerta propia; no se avisa dos veces de lo mismo.
        if not f.permitido and not _esta_cerrada(f.momento):
            # Los códigos errados no dejan identificador: se agrupan por lector de cada sala.
            if f.uid or f.motivo == Motivo.CODIGO_NO_VALIDO:
                grupos[f.uid or f'sala {f.zona_id}'].append(f)
    ventana = timedelta(minutes=RAFAGA_MINUTOS)
    for rechazos in grupos.values():
        i = 0
        while i <= len(rechazos) - RAFAGA_RECHAZOS:
            fin = i + RAFAGA_RECHAZOS - 1
            if rechazos[fin].momento - rechazos[i].momento > ventana:
                i += 1
                continue
            while fin + 1 < len(rechazos) and rechazos[fin + 1].momento - rechazos[fin].momento <= ventana:
                fin += 1
            primero, n = rechazos[i], fin - i + 1
            minutos = max(1, round((rechazos[fin].momento - primero.momento).total_seconds() / 60))
            quien = _quien(primero)
            yield Alerta('RAFAGA', primero.momento, primero.zona, 
                         f'{quien}: {n} rechazos en {minutos} min. {_texto_motivo(primero.motivo)}.')
            i = fin + 1


def _esta_cerrada(momento):
    return not CLINICA_ABRE <= momento.hour < CLINICA_CIERRA or momento.weekday() == 6


def _clinica_cerrada(filas):
    grupos = defaultdict(list)
    for f in filas:
        if _esta_cerrada(f.momento):
            grupos[f.uid, f.zona_id, f.momento.date()].append(f)
    for grupo in grupos.values():
        f = grupo[0]
        quien = _quien(f)
        entro = 'Entró' if any(g.permitido for g in grupo) else 'No entró'
        yield Alerta('CERRADA', f.momento, f.zona, f'{quien}: {len(grupo)} intento{"s" if len(grupo) > 1 else ""}. {entro}.')


def _volumen(filas):
    """Compara cada día con la mediana de la sala: unos pocos días extremos no la alteran, como sí a la media."""
    dias = defaultdict(Counter)
    primero = {}
    for f in filas:
        if f.permitido:
            dias[f.zona_id][f.momento.date()] += 1
            primero.setdefault((f.zona_id, f.momento.date()), f)
    for zona_id, cuenta in dias.items():
        if len(cuenta) < VOLUMEN_DIAS:
            continue
        normal = median(cuenta.values())
        for dia, n in cuenta.items():
            if n >= VOLUMEN_VECES * normal and n - normal >= VOLUMEN_MINIMO:
                f = primero[zona_id, dia]
                yield Alerta('VOLUMEN', f.momento, f.zona, f'{n} entradas en el día; lo habitual son {normal:g}.')


def _olvidos(desde, hasta, zona_id, ahora):
    encargos = Encargo.objects.select_related('usuario', 'zona').filter(
        inicio__gte=inicio_dia(desde), inicio__lt=inicio_dia(hasta + timedelta(days=1)))
    if zona_id:
        encargos = encargos.filter(zona_id=zona_id)
    for e in encargos:
        if e.cierre == Encargo.Cierre.RELEVO or (e.fin is None and not encargo_vigente(e, ahora)):
            yield Alerta('OLVIDO', timezone.localtime(e.inicio), e.zona.nombre,
                         f'{e.usuario.name} terminó su turno sin traspasar la sala ni confirmar que quedó vacía.')


def detectar(desde, hasta, zona_id=None, ahora=None):
    ahora = ahora or timezone.now()
    # La referencia de "lo habitual" no depende del período que se esté mirando.
    referencia = leer(min(desde, hasta - timedelta(days=DIAS_REFERENCIA - 1)), hasta, zona_id)
    periodo = [f for f in referencia if f.momento.date() >= desde]
    alertas = [
        *_rafagas(periodo), *_clinica_cerrada(periodo),
        *(a for a in _volumen(referencia) if a.momento.date() >= desde),
        *_olvidos(desde, hasta, zona_id, ahora),
    ]
    return sorted(alertas, key=lambda a: a.momento, reverse=True)


def resumen(desde: date, hasta: date, zona_id=None):
    filas = leer(desde, hasta, zona_id)
    largo = (hasta - desde).days + 1
    inicio_previo = desde - timedelta(days=largo)
    # Comparar con un período a medio registrar haría parecer que el uso creció.
    # Se toleran 3 días sin datos al comienzo, por domingos y feriados.
    completo = EventoAcceso.objects.filter(
        tipo='INTENTO', fecha_hora__lt=inicio_dia(inicio_previo + timedelta(days=3))).exists()
    previas = leer(inicio_previo, desde - timedelta(days=1), zona_id) if completo else []
    horas, mapa = por_hora_y_sala(filas)
    dias = por_dia(filas, desde, hasta)
    mayor = max((d['total'] for d in dias), default=0)
    for d in dias:
        d['alto'] = round(100 * d['total'] / mayor, 1) if mayor else 0
    tasa, tasa_previa = tasa_rechazo(filas), tasa_rechazo(previas)
    return {
        'total': len(filas), 'total_previo': len(previas),
        'tasa': tasa, 'tasa_previa': tasa_previa,
        'dias': dias, 'mayor_dia': mayor,
        'horas': horas, 'mapa': mapa,
        'motivos': por_motivo(filas),
        'alertas': detectar(desde, hasta, zona_id),
    }
