"""Genera meses de accesos FICTICIOS pasando cada lectura por las reglas reales."""
import random
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accesos import analisis, servicios
from accesos.models import Encargo, Lector, Turno
from accounts.management.commands.seed_smartconnect import ASEO, BOXES, PERSONAS
from accounts.models import UsuarioApp
from sensores.models import EventoAcceso, Sensor
from zonas.models import Departamento

# Feriados chilenos de fecha fija. Los móviles se omiten para mantener simple la simulación.
FERIADOS = {(1, 1), (5, 1), (5, 21), (7, 16), (8, 15), (9, 18), (9, 19), (11, 1), (12, 8), (12, 25)}
UID_DESCONOCIDO = '99FF1122'
UID_PERDIDA = 'DE00FF99'
OLVIDO = 0.02
AUSENCIA = 0.03


class Command(BaseCommand):
    help = 'Simula accesos pasados de la clínica ficticia. Reemplaza solo los datos simulados anteriores.'

    def add_arguments(self, parser):
        parser.add_argument('--dias', type=int, default=90)
        parser.add_argument('--semilla', type=int, default=2027, help='La misma semilla repite los mismos datos.')

    @transaction.atomic
    def handle(self, *args, dias, semilla, **opciones):
        if not 14 <= dias <= 365:
            raise CommandError('--dias debe estar entre 14 y 365.')
        self.azar = random.Random(semilla)
        self._cargar_clinica()

        EventoAcceso.objects.filter(simulado=True).delete()
        Encargo.objects.filter(simulado=True).delete()
        Turno.objects.filter(simulado=True).delete()

        # Termina ayer, o antes del primer uso real, para no mezclar ambos en un mismo día.
        hasta = timezone.localdate()
        for modelo, campo in ((EventoAcceso, 'fecha_hora'), (Encargo, 'inicio')):
            primero = modelo.objects.order_by(campo).values_list(campo, flat=True).first()
            if primero:
                hasta = min(hasta, timezone.localtime(primero).date())
        hasta -= timedelta(days=1)
        desde = hasta - timedelta(days=dias - 1)

        laborales = [d for d in (desde + timedelta(days=n) for n in range(dias))
                     if d.weekday() != 6 and (d.month, d.day) not in FERIADOS]
        self.sembradas = []
        planes = self._elegir_situaciones(laborales)
        for dia in laborales:
            self._simular_dia(dia, planes.get(dia, ()), ultimo=dia == laborales[-1])
        self._informar(desde, hasta)

    # ---------- preparación ----------

    def _cargar_clinica(self):
        self.gente = {}
        for correo, (_, _, uid, inicio, fin, cargo, _) in PERSONAS.items():
            self.gente[correo] = (uid, inicio, fin, cargo)
        self.gente[ASEO[0]] = (ASEO[2], ASEO[3], ASEO[4], [])
        self.usuarios = {}
        for correo in self.gente:
            usuario = UsuarioApp.objects.filter(email=f'{correo}@clinica.example').first()
            if usuario is None:
                raise CommandError('Falta la clínica de ejemplo. Ejecuta antes "manage.py seed_smartconnect".')
            self.usuarios[correo] = usuario

        self.lectores = {}
        for sala in Departamento.objects.all():
            lector = Lector.objects.filter(zona=sala).first()
            if lector is None:
                # Inactivo y con una clave que nadie conoce: sirve de referencia, no para conectarse.
                lector = Lector(nombre=f'Simulado {sala.nombre}'[:80], zona=sala, activo=False)
                lector.generar_clave()
                lector.save()
            self.lectores[sala.nombre] = lector

        Sensor.objects.get_or_create(uid=UID_PERDIDA, defaults={
            'alias': 'Tarjeta perdida (ficticia)', 'estado': 'PERDIDO',
            'usuario': self.usuarios['asistente'], 'departamento': self.lectores['Bodega'].zona,
        })

    def _elegir_situaciones(self, laborales):
        """Reparte situaciones conocidas en días distintos, para medir después si se detectan."""
        por_tipo = max(1, len(laborales) // 25)
        tipos = ['noche', 'perdida', 'volumen'] * por_tipo
        dias = self.azar.sample(laborales[:-1], len(tipos))
        return {dia: (tipo,) for dia, tipo in zip(dias, tipos)}

    # ---------- un día ----------

    def _momento(self, hora, minutos=0.0):
        return timezone.make_aware(datetime.combine(self.dia, time.min) + timedelta(hours=hora, minutes=minutos))

    def _leer(self, momento, uid, sala):
        self.agenda.append((momento, len(self.agenda), 'leer', uid, sala))

    def _entre(self, desde, hasta):
        """Momento al azar entre dos momentos."""
        return desde + (hasta - desde) * self.azar.random()

    def _varias(self, veces, desde, hasta, uid, salas):
        for _ in range(veces):
            self._leer(self._entre(desde, hasta), uid, self.azar.choice(salas))

    def _simular_dia(self, dia, situaciones, ultimo):
        self.dia, self.agenda = dia, []
        azar, sabado = self.azar, dia.weekday() == 5
        for correo, (uid, inicio, fin, cargo) in self.gente.items():
            if sabado:  # el sábado se atiende solo en la mañana
                if inicio >= 14 and correo != 'aseo':
                    continue
                inicio, fin = (14, 16) if correo == 'aseo' else (inicio, min(fin, 14))
            if azar.random() < AUSENCIA and correo not in ('recepcion', 'asistente'):
                continue
            entra, sale = self._momento(inicio), self._momento(fin)
            if not Turno.objects.filter(usuario=self.usuarios[correo], inicio__lt=sale, fin__gt=entra).exists():
                Turno.objects.create(usuario=self.usuarios[correo], inicio=entra, fin=sale, simulado=True)

            llega = entra + timedelta(minutes=max(-28, min(25, azar.gauss(-7, 7))))
            self._leer(llega, uid, 'Estacionamiento personal')
            trabaja = max(llega, entra) + timedelta(minutes=azar.uniform(2, 7))
            if fin - inicio >= 7:
                self._leer(self._momento(13, azar.uniform(0, 50)), uid, 'Comedor')
            self._rutina(correo, uid, trabaja, sale, sabado)
            if cargo:
                self._abrir_y_cerrar(correo, uid, cargo[0], trabaja, sale, ultimo)
            if azar.random() < 0.04:  # alguien prueba una puerta que no le corresponde
                self._leer(self._entre(trabaja, sale), uid, 'Residuos clínicos' if correo != 'aseo' else 'Bodega')

        for tipo in situaciones:
            self._sembrar(tipo, sabado)
        self._ejecutar()

    def _abrir_y_cerrar(self, correo, uid, sala, trabaja, sale, ultimo):
        self._leer(trabaja, uid, sala)
        horas = (sale - trabaja).total_seconds() / 3600
        self._varias(round(horas * self.azar.uniform(0.6, 1.2)), trabaja, sale - timedelta(minutes=10), uid, [sala])
        if not ultimo and self.azar.random() < OLVIDO:
            self.sembradas.append(('OLVIDO', self.dia))
        else:
            retiro = sale - timedelta(minutes=self.azar.uniform(1, 8))
            self.agenda.append((retiro, len(self.agenda), 'retirar', correo, sala))

    def _rutina(self, correo, uid, desde, hasta, sabado):
        azar = self.azar
        if correo.startswith('dr'):
            self._varias(azar.randint(1, 4), desde + timedelta(minutes=20), hasta, uid, ['Sala de rayos X'])
        elif correo == 'asistente':
            # Sigue la agenda: prepara el box entre pacientes, cada 45 minutos aproximadamente.
            momento = desde
            while momento < hasta:
                atiende = ['Box 1', 'Box 2'] if sabado or momento.hour < 14 else ['Box 2', 'Box 3']
                self._leer(momento, uid, azar.choice(atiende))
                momento += timedelta(minutes=azar.uniform(25, 45))
            self._varias(azar.randint(4, 7), desde, hasta, uid, ['Esterilización'])
            self._varias(azar.randint(1, 4), desde, hasta, uid, ['Bodega'])
        elif correo == 'recepcion':
            self._varias(azar.randint(1, 3), desde, min(hasta, self._momento(18)), uid, ['Oficina'])
        elif correo == 'administracion':
            self._varias(azar.randint(0, 2), desde, hasta, uid, ['Bodega'])
            self._varias(azar.randint(0, 1), desde, hasta, uid, ['Residuos clínicos'])
        elif correo == 'aseo':
            momento = desde + timedelta(minutes=azar.uniform(5, 15))
            for sala in ['Oficina', 'Box 1', 'Box 2', 'Box 4', 'Box 3', 'Residuos clínicos']:
                self._leer(momento, uid, sala)
                momento += timedelta(minutes=azar.uniform(10, 20))

    def _sembrar(self, tipo, sabado):
        azar = self.azar
        if tipo == 'noche':
            inicio = self._momento(azar.choice([1, 2, 3, 4]), azar.uniform(0, 50))
            for n in range(azar.randint(3, 5)):
                self._leer(inicio + timedelta(seconds=40 * n), UID_DESCONOCIDO, 'Bodega')
            self.sembradas.append(('CERRADA', self.dia))
        elif tipo == 'perdida':
            inicio = self._momento(azar.uniform(9, 13))
            for n in range(3):
                self._leer(inicio + timedelta(seconds=70 * n), UID_PERDIDA, 'Estacionamiento personal')
            self.sembradas.append(('RAFAGA', self.dia))
        elif tipo == 'volumen':
            self._varias(14, self._momento(9, 30), self._momento(13 if sabado else 17), self.gente['asistente'][0], ['Bodega'])
            self.sembradas.append(('VOLUMEN', self.dia))

    def _ejecutar(self):
        for momento, _, accion, quien, sala in sorted(self.agenda):
            lector = self.lectores[sala]
            if accion == 'leer':
                servicios.registrar_intento(quien, lector, ahora=momento, simulado=True)
                continue
            usuario = self.usuarios[quien]
            encargo = servicios.encargo_abierto(lector.zona, momento)
            if encargo and encargo.usuario_id == usuario.pk:
                servicios.retirar_encargo(lector.zona, usuario, sala_vacia=True, ahora=momento)

    # ---------- resultado ----------

    def _informar(self, desde, hasta):
        halladas = {(a.tipo, a.momento.date()) for a in analisis.detectar(desde, hasta)}
        sembradas = set(self.sembradas)
        total = EventoAcceso.objects.filter(simulado=True).count()
        self.stdout.write(self.style.SUCCESS(
            f'{total} accesos ficticios, del {desde:%d-%m-%Y} al {hasta:%d-%m-%Y}.'))
        self.stdout.write(
            f'Situaciones sembradas: {len(sembradas)}. Detectadas: {len(sembradas & halladas)}. '
            f'Otras alertas: {len(halladas - sembradas)}.')
