"""Pruebas de los equipos de las puertas: órdenes, confirmaciones, alertas y placa simulada."""
from datetime import timedelta
from unittest import mock

from django.test import Client, LiveServerTestCase
from django.urls import reverse
from rest_framework.test import APIClient

from sensores.models import EventoAcceso
from simulador.placa import Placa
from zonas.models import Departamento

from . import equipos, servicios
from .models import Alerta, Encargo, Estadia, Lector, Orden
from .tests import Base, clave_rapida, hora


class BaseEquipos(Base):
    def setUp(self):
        super().setUp()
        self.admin = self.persona('admin', 'FF01', rol='ADMIN')
        self.operador = self.persona('operador', 'FF02', rol='OPERADOR')
        self.puerta, self.clave = self.equipo('Puerta box', self.box)
        self.ahora = hora(10)
        reloj = mock.patch('django.utils.timezone.now', side_effect=lambda: self.ahora)
        reloj.start()
        self.addCleanup(reloj.stop)

    def equipo(self, nombre, zona, **extra):
        e = Lector(nombre=nombre, zona=zona, controla_cierre=True, **extra)
        clave = e.generar_clave()
        e.save()
        return e, f'{e.pk}.{clave}'

    def pasan(self, segundos):
        self.ahora += timedelta(seconds=segundos)

    def placa(self, ruta, clave=None, **datos):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Lector {clave or self.clave}')
        return c.post(f'/api/{ruta}', datos, format='json')

    def latido(self, clave=None, **datos):
        r = self.placa('equipo/latido/', clave, **datos)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['orden']

    def app(self, usuario):
        c = APIClient()
        c.force_authenticate(usuario)
        return c

    def pedir(self, usuario, equipo=None, timbre=True, **datos):
        if timbre:
            Lector.objects.filter(pk=(equipo or self.puerta).pk).update(timbre=self.ahora)
        return self.app(usuario).post(f'/api/equipos/{(equipo or self.puerta).pk}/abrir/', datos, format='json')

    def alertas(self):
        return sorted(Alerta.objects.values_list('tipo', flat=True))


class Ordenes(BaseEquipos):
    def test_recorrido_completo_desde_la_app(self):
        self.latido(puerta='CERRADA')
        r = self.pedir(self.odonto)
        self.assertEqual((r.status_code, r.json()['orden']['estado']), (202, 'PENDIENTE'))
        orden = self.latido(puerta='CERRADA')
        self.assertEqual((orden['accion'], orden['segundos']), ('ABRIR', 10))
        self.assertIsNone(self.latido(puerta='CERRADA'), 'una orden se entrega una sola vez')
        self.assertEqual(self.placa(f"equipo/ordenes/{orden['id']}/", abrio=True).status_code, 200)
        r = self.app(self.odonto).get(f"/api/ordenes/{orden['id']}/")
        self.assertEqual(r.json()['estado'], 'EJECUTADA')
        self.assertIsNone(self.latido(puerta='ABIERTA'))
        self.assertEqual(self.alertas(), [])

    def test_la_app_usa_las_mismas_reglas_que_la_tarjeta(self):
        self.latido()
        r = self.pedir(self.asistente)
        self.assertEqual((r.status_code, r.json()['motivo'], r.json()['orden']), (403, 'SIN_ENCARGADO', None))
        self.assertEqual(self.pedir(self.odonto).json()['motivo'], 'ABRE_COMO_ENCARGADO')
        self.assertEqual(Encargo.objects.get().usuario, self.odonto)
        self.assertEqual(EventoAcceso.objects.count(), 2)

    def test_la_tarjeta_recibe_la_orden_en_la_misma_respuesta(self):
        orden = self.placa('acceso/', uid='AA01').json()['orden']
        self.assertEqual(Orden.objects.get().estado, 'ENTREGADA')
        self.assertIsNone(self.latido())
        self.assertEqual(self.placa(f"equipo/ordenes/{orden['id']}/", abrio=True).json()['estado'], 'EJECUTADA')

    def test_un_rechazo_no_crea_orden(self):
        r = self.placa('acceso/', uid='FFFF')
        self.assertEqual((r.status_code, r.json()['orden']), (403, None))
        self.assertFalse(Orden.objects.exists())

    def test_un_lector_sin_cierre_no_recibe_ordenes(self):
        Lector.objects.update(controla_cierre=False)
        self.assertIsNone(self.placa('acceso/', uid='AA01').json()['orden'])
        self.assertEqual(self.pedir(self.odonto).status_code, 400)

    def test_la_orden_es_solo_para_su_puerta(self):
        """El defecto de la primera versión: cualquier placa abría con el último permiso."""
        otra, clave = self.equipo('Puerta bodega', self.bodega)
        self.latido()
        self.latido(clave)
        orden = self.pedir(self.odonto).json()['orden']
        self.assertIsNone(self.latido(clave))
        self.assertEqual(self.placa(f"equipo/ordenes/{orden['id']}/", clave, abrio=True).status_code, 404)
        self.assertEqual(self.latido()['id'], orden['id'])

    def test_una_orden_vencida_no_se_entrega(self):
        """El otro defecto: al volver de un corte de luz, la placa obedecía un permiso antiguo."""
        self.latido()
        self.pedir(self.odonto)
        self.pasan(10)
        self.assertIsNone(self.latido())
        self.assertEqual(Orden.objects.get().estado, 'VENCIDA')

    def test_no_se_ordena_a_un_equipo_desconectado(self):
        self.assertEqual(self.pedir(self.odonto).status_code, 400)
        self.latido()
        self.pasan(31)
        self.assertEqual(self.pedir(self.odonto).status_code, 400)
        self.assertFalse(EventoAcceso.objects.exists())

    def test_la_app_no_abre_a_distancia(self):
        self.latido()
        r = self.pedir(self.odonto, timbre=False)
        self.assertEqual((r.status_code, r.json()['codigo']), (409, 'falta_timbre'))
        self.assertFalse(EventoAcceso.objects.exists())
        self.latido(timbre=True)
        self.pasan(30)
        self.latido()
        self.assertEqual(self.pedir(self.odonto, timbre=False).status_code, 202)

    def test_el_timbre_vence_y_sirve_una_vez(self):
        self.latido(timbre=True)
        self.pasan(20)
        self.latido()
        self.pasan(11)
        self.assertEqual(self.pedir(self.odonto, timbre=False).status_code, 409)
        self.latido(timbre=True)
        self.assertEqual(self.pedir(self.odonto, timbre=False).status_code, 202)
        self.latido()
        self.assertEqual(self.pedir(self.odonto, timbre=False).status_code, 409)

    def test_doble_toque_no_abre_dos_veces(self):
        self.latido()
        self.assertEqual(self.pedir(self.odonto).status_code, 202)
        self.assertEqual(self.pedir(self.odonto).status_code, 400)
        self.assertEqual(Orden.objects.count(), 1)

    def test_apertura_manual_solo_para_administrador(self):
        self.latido()
        for quien in (self.odonto, self.operador):
            self.assertEqual(self.pedir(quien, manual=True).status_code, 400)
        self.assertEqual(self.pedir(self.admin, manual=True).status_code, 202)
        e = EventoAcceso.objects.get()
        self.assertEqual((e.tipo, e.usuario, e.zona), ('MANUAL', self.admin, self.box))

    def test_cada_persona_ve_solo_sus_ordenes(self):
        self.latido()
        ruta = f"/api/ordenes/{self.pedir(self.odonto).json()['orden']['id']}/"
        self.assertEqual(self.app(self.relevo).get(ruta).status_code, 404)
        self.assertEqual(self.app(self.operador).get(ruta).status_code, 200)

    def test_confirmar_es_repetible_pero_no_reversible(self):
        orden = self.placa('acceso/', uid='AA01').json()['orden']
        ruta = f"equipo/ordenes/{orden['id']}/"
        for _ in range(2):
            self.assertEqual(self.placa(ruta, abrio=True).status_code, 200)
        self.assertEqual(self.placa(ruta, abrio=False).status_code, 400)
        self.assertEqual(self.placa(ruta).status_code, 400)

    def test_una_persona_no_puede_hacerse_pasar_por_equipo(self):
        for ruta in ('equipo/latido/', 'equipo/ordenes/1/'):
            self.assertEqual(self.app(self.admin).post(f'/api/{ruta}').status_code, 403)
            self.assertEqual(APIClient().post(f'/api/{ruta}').status_code, 401)


class Alertas(BaseEquipos):
    def test_puerta_forzada(self):
        self.latido(puerta='CERRADA')
        self.latido(puerta='ABIERTA')
        self.latido(puerta='ABIERTA')
        self.assertEqual(self.alertas(), ['FORZADA'])

    def test_salir_con_el_boton_no_es_forzar(self):
        self.latido(puerta='CERRADA')
        self.latido(puerta='ABIERTA', boton_salida=True)
        self.assertEqual(self.alertas(), [])

    def test_el_margen_de_apertura_se_acaba(self):
        self.latido(puerta='CERRADA')
        self.placa('acceso/', uid='AA01')
        self.pasan(21)
        self.latido(puerta='ABIERTA')
        self.assertEqual(self.alertas(), ['FORZADA'])

    def test_puerta_abierta_demasiado_tiempo(self):
        self.latido(puerta='ABIERTA')
        for _ in range(3):
            self.pasan(20)
            self.assertEqual(self.alertas(), [])
            self.latido(puerta='ABIERTA')
        self.assertEqual(self.alertas(), ['ABIERTA'])
        self.pasan(5)
        self.latido(puerta='ABIERTA')
        self.latido(puerta='CERRADA')
        a = Alerta.objects.get()
        self.assertEqual(a.fin - a.inicio, timedelta(seconds=65))

    def test_desconexion_queda_anotada_al_volver(self):
        self.latido()
        self.pasan(30)
        self.latido()
        self.assertEqual(self.alertas(), [])
        self.pasan(300)
        self.assertEqual(equipos.estado_equipos()[0]['texto'], 'Desconectado')
        self.latido()
        a = Alerta.objects.get()
        self.assertEqual((a.tipo, a.fin - a.inicio), ('DESCONEXION', timedelta(seconds=300)))

    def test_equipo_que_no_confirma(self):
        orden = self.placa('acceso/', uid='AA01').json()['orden']
        self.pasan(30)
        self.latido()
        self.latido()
        self.assertEqual((Orden.objects.get().estado, self.alertas()), ('SIN_RESPUESTA', ['SIN_RESPUESTA']))
        # Si la red vuelve, vale más saber la verdad tarde que nunca.
        self.assertEqual(self.placa(f"equipo/ordenes/{orden['id']}/", abrio=True).json()['estado'], 'EJECUTADA')


class CuposSinMovimiento(BaseEquipos):
    """Si la barrera no se mueve, el contador del estacionamiento no debe cambiar."""

    def setUp(self):
        super().setUp()
        self.patio = Departamento.objects.create(nombre='Patio', cupos=1)
        self.permitir(self.odonto, self.patio)
        self.entrada, self.k_entrada = self.equipo('Entrada', self.patio)
        self.salida, self.k_salida = self.equipo('Salida', self.patio, sentido='SALIDA')

    def adentro(self):
        return Estadia.objects.filter(salida=None).count()

    def mover(self, clave, abrio):
        orden = self.placa('acceso/', clave, uid='AA01').json()['orden']
        self.placa(f"equipo/ordenes/{orden['id']}/", clave, abrio=abrio)
        self.pasan(5)

    def test_entrada_y_salida_que_fallan(self):
        self.mover(self.k_entrada, False)
        self.assertEqual((self.adentro(), self.alertas()), (0, ['FALLA']))
        self.mover(self.k_entrada, True)
        self.assertEqual(self.adentro(), 1)
        self.mover(self.k_salida, False)
        self.assertEqual(self.adentro(), 1)
        self.mover(self.k_salida, True)
        self.assertEqual(self.adentro(), 0)

    def test_la_hora_se_mira_con_la_sala_bloqueada(self):
        """Otro vehículo toma el último cupo mientras este espera su turno en la base."""
        original = servicios.bloquear

        def espera(zona):
            self.pasan(1)
            Estadia.objects.get_or_create(zona=zona, usuario=self.relevo, defaults={'entrada': self.ahora})
            return original(zona)

        with mock.patch.object(servicios, 'bloquear', espera):
            r = self.placa('acceso/', self.k_entrada, uid='AA01')
        self.assertEqual((r.status_code, r.json()['motivo']), (403, 'SIN_CUPO'))

    def test_orden_vencida_devuelve_el_cupo(self):
        self.latido(self.k_entrada)
        self.assertEqual(self.pedir(self.odonto, self.entrada).status_code, 202)
        self.assertEqual(self.adentro(), 1)
        self.pasan(11)
        equipos.cerrar_vencidas()
        self.assertEqual(self.adentro(), 0)

    def test_sin_respuesta_conserva_el_cupo(self):
        self.placa('acceso/', self.k_entrada, uid='AA01')
        self.pasan(31)
        equipos.cerrar_vencidas()
        self.assertEqual(self.adentro(), 1)

    def test_la_salida_no_se_pide_desde_la_app(self):
        self.latido(self.k_salida)
        self.assertEqual(self.pedir(self.odonto, self.salida).status_code, 400)


class Pantalla(BaseEquipos):
    def entrar(self, usuario):
        c = Client()
        c.force_login(usuario, backend='accounts.backends.BloqueoBackend')
        return c

    def test_quien_ve_y_quien_abre(self):
        self.latido(puerta='CERRADA')
        abrir = reverse('equipo_abrir', args=[self.puerta.pk])
        self.assertEqual(self.entrar(self.odonto).get(reverse('equipos')).status_code, 403)
        self.assertNotContains(self.entrar(self.operador).get(reverse('equipos')), abrir)
        self.assertEqual(self.entrar(self.operador).post(abrir).status_code, 403)
        admin = self.entrar(self.admin)
        self.assertContains(admin.get(reverse('equipos')), abrir)
        self.assertContains(admin.post(abrir, follow=True), 'Esperando al equipo')

    def test_revisar_una_alerta(self):
        self.latido(puerta='CERRADA')
        self.latido(puerta='ABIERTA')
        c, alerta = self.entrar(self.operador), Alerta.objects.get()
        self.assertContains(c.get(reverse('home')), '1 alerta de puertas sin revisar')
        c.post(reverse('alerta_revisar', args=[alerta.pk]))
        alerta.refresh_from_db()
        self.assertEqual(alerta.revisada_por, self.operador)
        self.assertNotContains(c.get(reverse('home')), 'sin revisar')

    def test_lista_en_la_api(self):
        self.latido(puerta='CERRADA')
        fila = self.app(self.operador).get('/api/equipos/').json()[0]
        self.assertEqual((fila['estado'], fila['puerta']), ('Conectado', 'Cerrada'))
        self.assertEqual(self.app(self.odonto).get('/api/equipos/').status_code, 403)


@clave_rapida
class PlacaSimulada(LiveServerTestCase):
    """La placa habla con un servidor real por HTTP, sin acceso a la base."""
    host = '127.0.0.1'  # con "localhost", Windows prueba antes IPv6 y cada pedido tarda 2 segundos

    def setUp(self):
        zona = Departamento.objects.create(nombre='Bodega')
        self.equipo = Lector(nombre='Puerta', zona=zona, controla_cierre=True)
        clave = self.equipo.generar_clave()
        self.equipo.save()
        self.dichos, self.segundos = [], 0
        self.placa = Placa(self.live_server_url, f'{self.equipo.pk}.{clave}',
                           decir=self.dichos.append, reloj=lambda: self.segundos)
        self.placa.paso()

    def ordenar(self):
        self.equipo.refresh_from_db()
        ahora = self.equipo.ultimo_contacto
        evento = EventoAcceso.objects.create(
            zona=self.equipo.zona, lector=self.equipo, tipo='MANUAL', accion='ABRIR', resultado='PERMITIDO')
        return equipos._crear_orden(evento, ahora)

    def test_abre_confirma_y_cierra(self):
        orden = self.ordenar()
        self.placa.paso()
        self.placa.paso()
        orden.refresh_from_db()
        self.equipo.refresh_from_db()
        self.assertEqual((orden.estado, self.equipo.puerta), ('EJECUTADA', 'ABIERTA'))
        self.segundos = 5
        self.placa.paso()
        self.equipo.refresh_from_db()
        self.assertEqual(self.equipo.puerta, 'CERRADA')
        self.assertFalse(Alerta.objects.exists())

    def test_motor_trabado(self):
        self.placa.accion('trabar')
        orden = self.ordenar()
        self.placa.paso()
        self.placa.paso()
        orden.refresh_from_db()
        self.assertEqual((orden.estado, Alerta.objects.get().tipo), ('FALLIDA', 'FALLA'))

    def test_sin_red_no_abre_desde_afuera_y_si_desde_adentro(self):
        self.placa.accion('red')
        self.placa.accion('tarjeta DE0003C3')
        self.assertEqual(self.placa.puerta, 'CERRADA')
        self.placa.accion('boton')
        self.placa.paso()
        self.assertEqual(self.placa.puerta, 'ABIERTA')
        self.placa.accion('red')
        self.placa.paso()  # el aviso del botón se guardó hasta recuperar la red
        self.assertFalse(Alerta.objects.exists())

    def test_avisa_el_timbre(self):
        self.placa.accion('timbre')
        self.placa.paso()
        self.equipo.refresh_from_db()
        self.assertIsNotNone(self.equipo.timbre)
        self.assertFalse(self.placa.timbre)

    def test_descarta_una_orden_repetida_o_que_llego_tarde(self):
        self.segundos = 10
        self.placa.cumplir({'id': 5, 'segundos': 10}, pedida_a_las=0)
        self.assertEqual(self.placa.puerta, 'CERRADA')
        self.placa.cumplir({'id': 5, 'segundos': 10}, pedida_a_las=9)
        self.segundos = 20
        self.placa.paso()
        self.assertEqual(self.placa.puerta, 'CERRADA')
        self.placa.cumplir({'id': 5, 'segundos': 10}, pedida_a_las=20)
        self.assertEqual(self.placa.puerta, 'CERRADA')
