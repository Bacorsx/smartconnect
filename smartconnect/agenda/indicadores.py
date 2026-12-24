"""Indicadores de atención: inasistencia, espera y uso del tiempo de cada profesional."""
from collections import defaultdict
from datetime import timedelta
from statistics import median, quantiles

from django.utils import timezone

from accesos.analisis import inicio_dia
from accesos.models import Turno

from .models import Cita

Estado = Cita.Estado
MINIMO_CASOS = 5  # con menos citas, un porcentaje o una mediana engañan


def _porcentaje(parte, total):
    return 100 * parte / total if total else None


def _barras(filas):
    mayor = max((f['valor'] for f in filas), default=0)
    for f in filas:
        f['ancho'] = round(100 * f['valor'] / mayor, 1) if mayor else 0
    return filas


def resumen(desde, hasta):
    ahora = timezone.now()
    limites = {'inicio__gte': inicio_dia(desde), 'inicio__lt': inicio_dia(hasta + timedelta(days=1))}
    citas = list(Cita.objects.filter(**limites).select_related('profesional'))
    cerradas = [c for c in citas if c.estado in (Estado.ATENDIDA, Estado.NO_ASISTIO)]
    faltas = [c for c in cerradas if c.estado == Estado.NO_ASISTIO]
    esperas = [c.espera_minutos for c in citas if c.espera_minutos is not None]

    inasistencia = []
    for texto, confirmada in (('Citas confirmadas', True), ('Citas sin confirmar', False)):
        grupo = [c for c in cerradas if bool(c.confirmada_en) == confirmada]
        if len(grupo) >= MINIMO_CASOS:
            n = sum(c.estado == Estado.NO_ASISTIO for c in grupo)
            inasistencia.append({'nombre': texto, 'valor': _porcentaje(n, len(grupo)), 'casos': len(grupo)})

    por_hora = defaultdict(list)
    for c in citas:
        if c.espera_minutos is not None:
            por_hora[timezone.localtime(c.inicio).hour].append(c.espera_minutos)
    espera_hora = [{'nombre': f'{h}:00', 'valor': median(v), 'casos': len(v)}
                   for h, v in sorted(por_hora.items()) if len(v) >= MINIMO_CASOS]

    # Tiempo atendiendo sobre tiempo de turno ya transcurrido.
    atendido, turno = defaultdict(float), defaultdict(float)
    nombres = {c.profesional_id: c.profesional.name for c in citas}
    for c in citas:
        if c.atendido_en and c.terminado_en:
            atendido[c.profesional_id] += (c.terminado_en - c.atendido_en).total_seconds()
    for t in Turno.objects.filter(usuario__in=nombres, **limites):
        turno[t.usuario_id] += max(0, (min(t.fin, ahora) - t.inicio).total_seconds())
    ocupacion = [{'nombre': nombre, 'valor': _porcentaje(atendido[pk], turno[pk])}
                 for pk, nombre in sorted(nombres.items(), key=lambda x: x[1]) if turno[pk]]

    return {
        'citas': len(citas), 'atendidas': len(cerradas) - len(faltas), 'cerradas': len(cerradas),
        'inasistencia': _porcentaje(len(faltas), len(cerradas)),
        'espera': median(esperas) if esperas else None,
        # 9 de cada 10 pacientes esperaron esto o menos
        'espera_p90': quantiles(esperas, n=10)[-1] if len(esperas) >= 10 else None,
        'por_confirmacion': _barras(inasistencia),
        'espera_hora': _barras(espera_hora),
        'ocupacion': [{**f, 'ancho': round(min(100, f['valor']), 1)} for f in ocupacion],
        'simulados': any(c.simulado for c in citas),
    }
