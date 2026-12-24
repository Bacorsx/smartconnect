"""Pruebas de lo que usa la app web: sesión, inicio del personal y cita del paciente."""
from datetime import timedelta

from django.core.cache import cache
from django.test import Client
from rest_framework.test import APIClient

from accesos.models import Estadia, Lector
from accesos.test_equipos import BaseEquipos
from accesos.tests import CLAVE, Modo, hora
from agenda.models import Cita, Paciente
from sensores.models import EventoAcceso
from zonas.models import Departamento


class BaseApp(BaseEquipos):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.patio = Departamento.objects.create(
            nombre='Clientes', modo=Modo.PUBLICO, hora_apertura='08:00', hora_cierre='20:00', cupos=2)
        self.barrera, self.k_barrera = self.equipo('Barrera', self.patio)
        ana = Paciente.objects.create(nombre='Ana Ruiz Soto', telefono='+56911111111')
        self.cita = Cita.objects.create(
            paciente=ana, profesional=self.odonto, box=self.box, inicio=hora(10, 30), fin=hora(11, 15))
        self.publico = APIClient()

    def mi_cita(self, ruta='', codigo=None, **datos):
        return self.publico.post(f'/api/mi-cita/{ruta}', {'codigo': codigo or self.cita.codigo, **datos}, format='json')


class PacienteEnLaApp(BaseApp):
    def test_ve_su_cita_y_nada_mas(self):
        datos = self.mi_cita(codigo=self.cita.codigo.lower()).json()
        self.assertEqual((datos['nombre'], datos['estado'], datos['estacionamiento']), ('Ana', 'RESERVADA', 2))
        self.assertNotIn('Ruiz', str(datos))
        self.assertNotIn('911111111', str(datos))

    def test_el_codigo_deja_de_servir(self):
        self.ahora = hora(11, 14) + timedelta(days=1)
        self.assertEqual(self.mi_cita().status_code, 200)
        self.pasan(120)
        self.assertEqual(self.mi_cita().status_code, 404)

    def test_probar_codigos_al_azar_se_bloquea(self):
        for malo in ('', None, 5, ['x'], {'a': 1}, 'ZZZZZZZZ', 'x' * 5000, 'á', '%', 'AAAAAAAA'):
            r = self.publico.post('/api/mi-cita/', {'codigo': malo}, format='json')
            self.assertEqual(r.status_code, 404, malo)
        self.assertEqual(self.mi_cita().status_code, 429)
        # Falsear la dirección de origen no evita el bloqueo.
        r = self.publico.post('/api/mi-cita/', {'codigo': 'BBBBBBBB'}, format='json', HTTP_X_FORWARDED_FOR='9.9.9.9')
        self.assertEqual(r.status_code, 429)

    def test_confirma_y_cancela_antes_de_la_hora(self):
        r = self.mi_cita(estado='CONFIRMADA').json()
        self.assertEqual((r['estado'], r['pasos']), ('CONFIRMADA', ['CANCELADA']))
        for prohibido in ('EN_ESPERA', 'ATENDIDA', 'NO_ASISTIO', 'cualquiera'):
            self.assertEqual(self.mi_cita(estado=prohibido).status_code, 400, prohibido)
        self.ahora = hora(10, 30)
        self.assertEqual(self.mi_cita(estado='CANCELADA').status_code, 400)
        self.ahora = hora(10, 29)
        self.assertEqual(self.mi_cita(estado='CANCELADA').json()['estado'], 'CANCELADA')

    def test_abre_el_estacionamiento_y_nunca_el_box(self):
        self.latido()
        self.latido(self.k_barrera, timbre=True)
        puertas = self.mi_cita().json()['puertas']
        self.assertEqual([(p['nombre'], p['puede']) for p in puertas], [('Barrera', True)])
        Lector.objects.update(timbre=self.ahora)
        r = self.mi_cita('abrir/', equipo=self.puerta.pk)
        self.assertEqual((r.status_code, r.json()['motivo']), (403, 'SOLO_ACOMPANADO'))
        r = self.mi_cita('abrir/', equipo=self.barrera.pk)
        self.assertEqual(r.status_code, 202)
        self.assertEqual(Estadia.objects.get().cita, self.cita)
        self.assertTrue(self.mi_cita().json()['estacionado'])
        orden = r.json()['orden']['id']
        self.assertEqual(self.mi_cita('orden/', orden=orden).json()['estado'], 'PENDIENTE')
        self.assertEqual(EventoAcceso.objects.filter(detalle='Desde la app').count(), 2, 'el rechazo también queda')

    def test_no_consulta_ordenes_ajenas_ni_datos_raros(self):
        self.latido()
        ajena = self.pedir(self.odonto).json()['orden']['id']
        for valor in (ajena, 'x', None, True, -1, 2**70, 1.5):
            self.assertEqual(self.mi_cita('orden/', orden=valor).status_code, 404, valor)
            self.assertEqual(self.mi_cita('abrir/', equipo=valor if valor != ajena else 999).status_code, 404, valor)


class PersonalEnLaApp(BaseApp):
    def inicio(self, usuario):
        r = self.app(usuario).get('/api/app/inicio/')
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_profesional_ve_solo_lo_suyo(self):
        datos = self.inicio(self.odonto)
        self.assertEqual((datos['gestion'], len(datos['citas']), datos['turno']['ahora']), (False, 1, True))
        self.assertNotIn('codigo', datos['citas'][0])
        self.assertNotIn('clinica', datos)
        self.assertTrue(datos['salas'][0]['puede_tomar'])
        self.assertEqual(self.inicio(self.asistente)['citas'], [])

    def test_ofrece_traspasar_solo_a_quien_puede(self):
        self.app(self.odonto).post(f'/api/zonas/{self.box.pk}/tomar_encargo/')
        self.assertEqual(self.inicio(self.odonto)['salas'][0]['relevos'], [])
        self.ahora = hora(13, 30)
        sala = self.inicio(self.odonto)['salas'][0]
        self.assertEqual((sala['a_mi_cargo'], [r['nombre'] for r in sala['relevos']]), (True, ['relevo']))

    def test_gestion_recibe_el_resumen(self):
        self.latido(puerta='CERRADA')
        self.latido(puerta='ABIERTA')
        datos = self.inicio(self.operador)
        self.assertEqual(len(datos['clinica']['alertas']), 1)
        self.assertEqual([a['estado'] for a in datos['citas'][0]['acciones']], ['CONFIRMADA', 'EN_ESPERA', 'CANCELADA'])

    def test_puertas_propias(self):
        self.latido()
        ver = lambda u: [(p['nombre'], p['puede']) for p in self.app(u).get('/api/app/puertas/').json()]
        self.assertEqual(ver(self.odonto), [('Puerta box', True), ('Barrera', False)])
        self.assertEqual(ver(self.asistente), [('Puerta box', False), ('Barrera', False)])


class SesionDeLaApp(BaseApp):
    def entrar(self, clave=CLAVE):
        return self.publico.post('/api/auth/app/login/', {'email': self.odonto.email, 'password': clave}, format='json')

    def test_el_token_de_renovacion_no_llega_a_javascript(self):
        # El reloj de prueba está en 2027 y JWT usa el del sistema: aquí se usa el real.
        r = self.entrar()
        self.assertEqual(list(r.json()), ['access'])
        cookie = r.cookies['sc_refresco']
        self.assertEqual((cookie['httponly'], cookie['samesite'], cookie['path']), (True, 'Strict', '/api/auth/app/'))

    def test_renovar_y_salir(self):
        renovar = lambda: self.publico.post('/api/auth/app/refresh/').json()['access']
        self.assertIsNone(renovar())
        self.entrar()
        acceso = renovar()
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION=f'Bearer {acceso}')
        self.assertEqual(c.get('/api/app/inicio/').status_code, 200)
        type(self.odonto).objects.filter(pk=self.odonto.pk).update(is_active=False)
        self.assertEqual(c.get('/api/app/inicio/').status_code, 401)
        self.publico.post('/api/auth/app/logout/')
        self.assertIsNone(renovar())

    def test_clave_errada_y_sin_sesion(self):
        self.assertEqual(self.entrar('otra').status_code, 401)
        for ruta in ('inicio', 'puertas'):
            self.assertEqual(APIClient().get(f'/api/app/{ruta}/').status_code, 401)

    def test_se_sirven_la_app_y_su_trabajador(self):
        r = Client().get('/app/')
        self.assertContains(r, 'id="raiz"')
        self.assertIn("default-src 'self'", r['Content-Security-Policy'])
        self.assertEqual(Client().get('/app/sw.js')['Content-Type'], 'text/javascript')
