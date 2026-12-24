"""Varias personas en el mismo instante. Necesita una base que bloquee filas, como MySQL.

SQLite se salta estas pruebas: ahí las escrituras ya se hacen de a una.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from accounts.models import UsuarioApp
from agenda.models import Cita, Paciente
from agenda.servicios import guardar_cita
from sensores.models import EventoAcceso, Sensor
from zonas.models import Departamento

from . import equipos, servicios
from .models import Encargo, Estadia, Lector, Orden, PermisoZona, Turno

PERSONAS = 8


def a_la_vez(accion, datos):
    """Ejecuta `accion` con cada dato en hilos que parten juntos. Devuelve el resultado o el error de reglas."""
    partida = Barrier(len(datos))

    def correr(dato):
        try:
            partida.wait(timeout=10)
            return accion(dato)
        except ValidationError as e:
            return e
        finally:
            connection.close()

    with ThreadPoolExecutor(len(datos)) as hilos:
        return list(hilos.map(correr, datos))


@skipUnlessDBFeature('has_select_for_update')
class Simultaneos(TransactionTestCase):
    def setUp(self):
        self.ahora = timezone.now()
        self.box = Departamento.objects.create(
            nombre='Box 1', modo=Departamento.Modo.ENCARGADO, atiende_pacientes=True)
        self.patio = Departamento.objects.create(nombre='Patio', cupos=1)
        self.puerta = Lector.objects.create(nombre='Puerta', zona=self.box, clave_hash='x', controla_cierre=True)
        self.barrera = Lector.objects.create(nombre='Barrera', zona=self.patio, clave_hash='x', controla_cierre=True)
        self.personas = []
        for n in range(PERSONAS):
            u = UsuarioApp.objects.create(email=f'p{n}@clinica.example', name=f'Persona {n}', is_active=True)
            Sensor.objects.create(uid=f'AA0{n}', usuario=u, departamento=self.patio)
            Turno.objects.create(
                usuario=u, inicio=self.ahora - timedelta(hours=1), fin=self.ahora + timedelta(hours=5))
            for zona in (self.box, self.patio):
                PermisoZona.objects.create(usuario=u, zona=zona, puede_encargar=zona == self.box)
            self.personas.append(u)
        self.tarjetas = [f'AA0{n}' for n in range(PERSONAS)]

    def test_el_ultimo_cupo_es_de_uno_solo(self):
        r = a_la_vez(lambda uid: equipos.atender_lectura(self.barrera, uid=uid)[0].motivo, self.tarjetas)
        self.assertEqual((r.count('AUTORIZADO'), r.count('SIN_CUPO')), (1, PERSONAS - 1))
        self.assertEqual(Estadia.objects.filter(salida=None).count(), 1)
        self.assertEqual(EventoAcceso.objects.count(), PERSONAS)

    def test_la_sala_queda_con_un_solo_encargado(self):
        r = a_la_vez(lambda uid: servicios.registrar_intento(uid, self.puerta).motivo, self.tarjetas)
        self.assertEqual(r.count('ABRE_COMO_ENCARGADO'), 1)
        self.assertEqual(Encargo.objects.count(), 1)

    def test_una_hora_se_reserva_una_sola_vez(self):
        inicio = self.ahora + timedelta(hours=1)
        pacientes = [Paciente.objects.create(nombre=f'Paciente {n}') for n in range(PERSONAS)]
        # Mismo box, distinto profesional y paciente: solo el box impide la segunda reserva.
        citas = [Cita(paciente=p, profesional=u, box=self.box, inicio=inicio, fin=inicio + timedelta(minutes=30))
                 for p, u in zip(pacientes, self.personas)]
        r = a_la_vez(guardar_cita, citas)
        self.assertEqual(sum(isinstance(x, Cita) for x in r), 1)
        self.assertEqual(Cita.objects.count(), 1)

    def test_una_orden_se_entrega_una_sola_vez(self):
        evento = EventoAcceso.objects.create(
            zona=self.box, lector=self.puerta, tipo='MANUAL', accion='ABRIR', resultado='PERMITIDO')
        Orden.objects.create(equipo=self.puerta, evento=evento, creada=self.ahora,
                             vence=self.ahora + timedelta(minutes=5))
        r = a_la_vez(lambda _: equipos.latido(self.puerta, puerta='CERRADA'), range(PERSONAS))
        self.assertEqual(sum(o is not None for o in r), 1)

    def test_un_toque_del_boton_abre_una_sola_vez(self):
        Lector.objects.update(timbre=self.ahora, ultimo_contacto=self.ahora)
        r = a_la_vez(lambda u: equipos.solicitar_apertura(self.puerta, u), self.personas)
        self.assertEqual(sum(isinstance(x, ValidationError) for x in r), PERSONAS - 1)
        self.assertEqual(Orden.objects.count(), 1)

    def test_latidos_y_tarjetas_no_se_traban(self):
        def mezclar(n):
            for _ in range(5):
                if n % 2:
                    equipos.latido(self.barrera, puerta='CERRADA')
                else:
                    equipos.atender_lectura(self.barrera, uid=self.tarjetas[n])
        a_la_vez(mezclar, range(PERSONAS))
        self.assertEqual(EventoAcceso.objects.count(), 5 * PERSONAS // 2)
