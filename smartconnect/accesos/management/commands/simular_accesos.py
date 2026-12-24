"""Genera meses de accesos y citas FICTICIOS pasando cada acción por las reglas reales."""
import random
from functools import partial
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accesos import analisis, servicios
from accesos.models import Encargo, Estadia, Lector, Turno
from accounts.management.commands.seed_smartconnect import ASEO, BOXES, PERSONAS
from accounts.models import UsuarioApp
from agenda.models import Cita, Paciente
from agenda.servicios import cambiar_estado, guardar_cita
from sensores.models import EventoAcceso, Sensor
from zonas.models import Departamento

# Feriados chilenos de fecha fija. Los móviles se omiten para mantener simple la simulación.
FERIADOS = {(1, 1), (5, 1), (5, 21), (7, 16), (8, 15), (9, 18), (9, 19), (11, 1), (12, 8), (12, 25)}
UID_DESCONOCIDO = '99FF1122'
UID_PERDIDA = 'DE00FF99'
OLVIDO = 0.02
AUSENCIA = 0.03

# Supuestos de la agenda. Los indicadores del panel reflejan estos números, no los descubren.
CITA_MINUTOS = 45
OCUPACION = 0.8
CONFIRMA = 0.7
FALTA_CONFIRMADO, FALTA_SIN_CONFIRMAR = 0.05, 0.18
LLEGA_EN_AUTO = 0.55
PACIENTES = 250
NOMBRES = ('Ana', 'Benjamín', 'Camila', 'Daniel', 'Emilia', 'Felipe', 'Gabriela', 'Hugo', 'Isidora', 'Joaquín',
           'Laura', 'Matías', 'Natalia', 'Óscar', 'Pilar', 'Raúl', 'Sofía', 'Tomás', 'Valentina', 'Ximena')
APELLIDOS = ('Aguilar', 'Bravo', 'Cáceres', 'Donoso', 'Espinoza', 'Farías', 'Godoy', 'Herrera', 'Ibarra', 'Jara',
             'Lagos', 'Molina', 'Navarro', 'Olivares', 'Palma', 'Quiroz', 'Reyes', 'Salinas', 'Toro', 'Vergara')
Estado = Cita.Estado


class Command(BaseCommand):
    help = 'Simula accesos y citas de la clínica ficticia. Reemplaza solo los datos simulados anteriores.'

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
        Estadia.objects.filter(simulado=True).delete()
        Cita.objects.filter(simulado=True).delete()
        # Se conserva un paciente ficticio si alguien le agendó una cita a mano.
        Paciente.objects.filter(simulado=True, citas=None).delete()
        Turno.objects.filter(simulado=True).delete()

        # Termina ayer, o antes del primer uso real, para no mezclar ambos en un mismo día.
        hasta = timezone.localdate()
        for modelo, campo in ((EventoAcceso, 'fecha_hora'), (Encargo, 'inicio'), (Cita, 'inicio')):
            primero = modelo.objects.order_by(campo).values_list(campo, flat=True).first()
            if primero:
                hasta = min(hasta, timezone.localtime(primero).date())
        hasta -= timedelta(days=1)
        desde = hasta - timedelta(days=dias - 1)

        laborales = [d for d in (desde + timedelta(days=n) for n in range(dias))
                     if d.weekday() != 6 and (d.month, d.day) not in FERIADOS]
        self.sembradas = []
        self._crear_pacientes(self._dia_a_las(desde, 8))
        planes = self._elegir_situaciones(laborales)
        for dia in laborales:
            self._simular_dia(dia, planes.get(dia, ()), ultimo=dia == laborales[-1])
        self._reservar_proximos()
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

        self.lectores, self.salidas = {}, {}
        for sala in Departamento.objects.all():
            self.lectores[sala.nombre] = self._lector(sala, Lector.Sentido.ENTRADA, 'Simulado')
            if sala.cupos is not None:
                self.salidas[sala.nombre] = self._lector(sala, Lector.Sentido.SALIDA, 'Simulado salida')

        Sensor.objects.get_or_create(uid=UID_PERDIDA, defaults={
            'alias': 'Tarjeta perdida (ficticia)', 'estado': 'PERDIDO',
            'usuario': self.usuarios['asistente'], 'departamento': self.lectores['Bodega'].zona,
        })

    def _lector(self, sala, sentido, prefijo):
        lector = Lector.objects.filter(zona=sala, sentido=sentido).first()
        if lector is None:
            # Inactivo y con una clave que nadie conoce: sirve de referencia, no para conectarse.
            lector = Lector(nombre=f'{prefijo} {sala.nombre}'[:80], zona=sala, sentido=sentido, activo=False)
            lector.generar_clave()
            lector.save()
        return lector

    def _crear_pacientes(self, creado_en):
        azar = self.azar
        Paciente.objects.bulk_create(Paciente(
            nombre=f'{azar.choice(NOMBRES)} {azar.choice(APELLIDOS)} {azar.choice(APELLIDOS)}',
            telefono=f'+569000{n:05d}', correo=f'paciente{n}@correo.example', creado_en=creado_en, simulado=True,
        ) for n in range(PACIENTES))
        self.pacientes = list(Paciente.objects.filter(simulado=True).order_by('pk'))

    def _elegir_situaciones(self, laborales):
        """Reparte situaciones conocidas en días distintos, para medir después si se detectan."""
        por_tipo = max(1, len(laborales) // 25)
        tipos = ['noche', 'perdida', 'volumen'] * por_tipo
        dias = self.azar.sample(laborales[:-1], len(tipos))
        return {dia: (tipo,) for dia, tipo in zip(dias, tipos)}

    # ---------- un día ----------

    @staticmethod
    def _dia_a_las(dia, hora, minutos=0.0):
        return timezone.make_aware(datetime.combine(dia, time.min) + timedelta(hours=hora, minutes=minutos))

    def _momento(self, hora, minutos=0.0):
        return self._dia_a_las(self.dia, hora, minutos)

    def _en(self, momento, accion, *datos):
        """Anota algo que ocurrirá en un momento del día. Después se ejecuta todo en orden."""
        self.plan.append((momento, len(self.plan), partial(accion, *datos)))

    def _leer(self, momento, uid, sala):
        self._en(momento, self._pasar_tarjeta, uid, self.lectores[sala])

    def _entre(self, desde, hasta):
        """Momento al azar entre dos momentos."""
        return desde + (hasta - desde) * self.azar.random()

    def _varias(self, veces, desde, hasta, uid, salas):
        for _ in range(veces):
            self._leer(self._entre(desde, hasta), uid, self.azar.choice(salas))

    def _simular_dia(self, dia, situaciones, ultimo):
        self.dia, self.plan = dia, []
        self.en_auto = set()
        self.disponibles = self.azar.sample(self.pacientes, 60)  # nadie se atiende dos veces el mismo día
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
            if correo.startswith('dr'):
                self._atender(correo, cargo[0], entra, trabaja, sale)
            self._en(sale + timedelta(minutes=azar.uniform(2, 12)), self._salir, uid, '', 'Estacionamiento personal')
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
            self._en(retiro, self._retirar, correo, sala)

    def _horas(self, entra, sale):
        """Horas de atención de un turno. Las jornadas largas dejan libre la colación."""
        largo = timedelta(minutes=CITA_MINUTOS)
        hora = entra
        while hora + largo <= sale - timedelta(minutes=15):
            colacion = sale - entra >= timedelta(hours=7) and timezone.localtime(hora).hour == 13
            if not colacion:
                yield hora, hora + largo
            hora += largo

    def _atender(self, correo, box, entra, trabaja, sale):
        azar, minutos = self.azar, lambda n: timedelta(minutes=n)
        libre = trabaja + minutos(5)  # si una atención se alarga, la siguiente se atrasa
        for inicio, fin in self._horas(entra, sale):
            if azar.random() > OCUPACION or not self.disponibles:
                continue
            confirma = azar.random() < CONFIRMA
            cita = Cita(
                paciente=self.disponibles.pop(), profesional=self.usuarios[correo], box=self.lectores[box].zona,
                inicio=inicio, fin=fin, simulado=True, estado=Estado.CONFIRMADA if confirma else Estado.RESERVADA,
                confirmada_en=inicio - timedelta(days=1, hours=azar.uniform(0, 5)) if confirma else None)
            if azar.random() < 0.04:
                cita.estado = Estado.CANCELADA
            cita.save()
            if cita.estado == Estado.CANCELADA:
                continue
            if azar.random() < (FALTA_CONFIRMADO if confirma else FALTA_SIN_CONFIRMAR):
                self._en(inicio + minutos(20), self._cambiar, cita, Estado.NO_ASISTIO)
                continue

            llega = inicio + minutos(max(-35, min(15, azar.gauss(-8, 7))))
            pasa = max(libre, inicio, llega + minutos(2))
            if pasa > sale - minutos(25):  # el atraso acumulado ya no deja tiempo para atenderlo
                self._en(llega, self._llegar, cita)
                self._en(max(llega, sale - minutos(20)) + minutos(1), self._cambiar, cita, Estado.CANCELADA)
                continue
            termina = min(pasa + minutos(max(20, min(75, azar.gauss(44, 10)))), sale - minutos(9))
            if azar.random() < LLEGA_EN_AUTO:
                self._en(llega - minutos(4), self._estacionar, cita)
                self._en(termina + minutos(azar.uniform(4, 12)), self._sacar_auto, cita)
            self._en(llega, self._llegar, cita)
            self._en(pasa, self._cambiar, cita, Estado.EN_ATENCION)
            self._en(termina, self._cambiar, cita, Estado.ATENDIDA)
            libre = termina + minutos(azar.uniform(3, 7))

    def _reservar_proximos(self):
        """Citas de los próximos días, para que la agenda no aparezca vacía."""
        ahora = timezone.now()
        for correo, (_, _, _, cargo) in self.gente.items():
            if not correo.startswith('dr'):
                continue
            for turno in Turno.objects.filter(usuario=self.usuarios[correo], fin__gt=ahora):
                for inicio, fin in self._horas(turno.inicio, turno.fin):
                    if inicio < ahora or self.azar.random() > OCUPACION * 0.7:
                        continue
                    cita = Cita(paciente=self.azar.choice(self.pacientes), profesional=turno.usuario,
                                box=self.lectores[cargo[0]].zona, inicio=inicio, fin=fin, simulado=True)
                    if self.azar.random() < CONFIRMA:
                        cita.estado, cita.confirmada_en = Estado.CONFIRMADA, ahora
                    try:
                        guardar_cita(cita)
                    except ValidationError:
                        pass  # la hora ya está tomada por una cita real, o el paciente tiene otra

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
        for momento, _, accion in sorted(self.plan, key=lambda x: x[:2]):
            accion(momento)

    def _pasar_tarjeta(self, uid, lector, momento):
        servicios.registrar_intento(uid, lector, ahora=momento, simulado=True)

    def _pasar_codigo(self, cita, sala, momento):
        return servicios.registrar_codigo(cita.codigo, self.lectores[sala], ahora=momento, simulado=True)

    def _retirar(self, correo, sala, momento):
        usuario, zona = self.usuarios[correo], self.lectores[sala].zona
        encargo = servicios.encargo_abierto(zona, momento)
        if encargo and encargo.usuario_id == usuario.pk:
            servicios.retirar_encargo(zona, usuario, sala_vacia=True, ahora=momento)

    def _salir(self, uid, codigo, sala, momento):
        servicios.registrar_salida(self.salidas[sala], uid, codigo, ahora=momento, simulado=True)

    def _estacionar(self, cita, momento):
        if self._pasar_codigo(cita, 'Estacionamiento clientes', momento).resultado == 'PERMITIDO':
            self.en_auto.add(cita.pk)

    def _sacar_auto(self, cita, momento):
        if cita.pk in self.en_auto:
            self._salir('', cita.codigo, 'Estacionamiento clientes', momento)

    def _llegar(self, cita, momento):
        if self._pasar_codigo(cita, 'Recepción y espera', momento).resultado == 'DENEGADO':
            self._cambiar(cita, Estado.EN_ESPERA, momento)  # recepción marca la llegada a mano

    def _cambiar(self, cita, estado, momento):
        cambiar_estado(cita, estado, ahora=momento)

    # ---------- resultado ----------

    def _informar(self, desde, hasta):
        halladas = {(a.tipo, a.momento.date()) for a in analisis.detectar(desde, hasta)}
        sembradas = set(self.sembradas)
        total = EventoAcceso.objects.filter(simulado=True).count()
        self.stdout.write(self.style.SUCCESS(
            f'{total} accesos ficticios, del {desde:%d-%m-%Y} al {hasta:%d-%m-%Y}.'))
        citas = Cita.objects.filter(simulado=True)
        self.stdout.write(f'{citas.filter(inicio__lt=timezone.now()).count()} citas pasadas y '
                          f'{citas.filter(inicio__gte=timezone.now()).count()} próximas.')
        self.stdout.write(
            f'Situaciones sembradas: {len(sembradas)}. Detectadas: {len(sembradas & halladas)}. '
            f'Otras alertas: {len(halladas - sembradas)}.')
