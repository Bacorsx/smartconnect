"""Pruebas de pacientes, citas y estacionamiento. Todos los datos son ficticios."""
import re
from datetime import date, time, timedelta

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accesos import servicios as acceso
from accesos.models import Encargo, Estadia, Lector
from accesos.tests import Base as BaseAcceso
from accesos.tests import hora
from sensores.models import EventoAcceso
from zonas.models import Departamento

from . import dia, indicadores
from .forms import CitaForm
from .models import Cita, Paciente
from .servicios import cambiar_estado, eliminar_paciente, guardar_cita

Estado = Cita.Estado
Modo = Departamento.Modo


class Base(BaseAcceso):
    def setUp(self):
        super().setUp()
        self.recepcion = Departamento.objects.create(nombre='Recepción', modo=Modo.ENCARGADO, libre_con_encargado=True)
        self.autos = Departamento.objects.create(
            nombre='Autos', modo=Modo.PUBLICO, hora_apertura=time(8), hora_cierre=time(20), cupos=2)
        self.recepcionista = self.persona('recepcion', 'RR01', 8, 20, rol='OPERADOR')
        self.permitir(self.recepcionista, self.recepcion, puede_encargar=True)
        self.paciente = Paciente.objects.create(nombre='Ana Lagos Toro', telefono='+56900000001')

    def cita(self, h=10, m=0, minutos=45, **cambios):
        datos = {'paciente': self.paciente, 'profesional': self.odonto, 'box': self.box,
                 'inicio': hora(h, m), 'fin': hora(h, m) + timedelta(minutes=minutos), **cambios}
        return guardar_cita(Cita(**datos))

    def api(self, usuario):
        c = APIClient()
        c.force_authenticate(usuario)
        return c

    def otro(self, n):
        return Paciente.objects.create(nombre=f'Paciente {n}')

    def lector(self, zona, sentido='ENTRADA'):
        return Lector.objects.get_or_create(nombre=f'{zona} {sentido}', defaults={'zona': zona, 'sentido': sentido})[0]

    def codigo(self, codigo, zona, *cuando):
        return acceso.registrar_codigo(codigo, self.lector(zona), ahora=hora(*cuando))

    def salir(self, *cuando, **quien):
        return acceso.registrar_salida(self.lector(self.autos, 'SALIDA'), ahora=hora(*cuando), **quien)

    def libres(self, *cuando):
        return acceso.estado_estacionamientos(hora(*cuando))[0]['libres']


class Reservas(Base):
    def test_no_se_cruzan_profesional_box_ni_paciente(self):
        self.cita(10)
        box2 = Departamento.objects.create(nombre='Box 2', modo=Modo.ENCARGADO, atiende_pacientes=True)
        self.permitir(self.asistente, box2, puede_encargar=True)
        for campo, cambios in (
            ('profesional', {'paciente': self.otro(1)}),
            ('paciente', {'profesional': self.asistente, 'box': box2}),
        ):
            with self.subTest(campo), self.assertRaises(ValidationError) as e:
                self.cita(10, 30, **cambios)
            self.assertIn(campo, e.exception.message_dict)
        self.cita(10, 45)  # justo después sí se puede

    def test_dos_profesionales_no_comparten_box_a_la_misma_hora(self):
        self.cita(13)
        with self.assertRaises(ValidationError) as e:
            self.cita(13, profesional=self.relevo, paciente=self.otro(1))
        self.assertIn('box', e.exception.message_dict)

    def test_cancelar_libera_la_hora(self):
        cambiar_estado(self.cita(10), Estado.CANCELADA, self.recepcionista, hora(9))
        self.cita(10)

    def test_exige_turno_completo_y_permiso_en_el_box(self):
        with self.assertRaises(ValidationError):
            self.cita(13, 30)  # terminaría 14:15 y el turno acaba a las 14:00
        with self.assertRaises(ValidationError):
            self.cita(10, box=self.bodega)
        with self.assertRaises(ValidationError):
            self.cita(10, minutos=-5)

    def test_no_se_agenda_en_una_sala_que_no_atiende(self):
        oficina = Departamento.objects.create(nombre='Oficina', modo=Modo.ENCARGADO)
        self.permitir(self.odonto, oficina, puede_encargar=True)
        with self.assertRaises(ValidationError) as e:
            self.cita(10, box=oficina)
        self.assertIn('box', e.exception.message_dict)
        self.assertNotIn(oficina, CitaForm().fields['box'].queryset)

    def test_no_se_modifica_una_cita_en_curso(self):
        c = self.cita(10)
        c = cambiar_estado(c, Estado.EN_ESPERA, self.recepcionista, hora(9, 50))
        c.inicio, c.fin = hora(11), hora(12)
        with self.assertRaises(ValidationError):
            guardar_cita(c)


class Atencion(Base):
    def test_recorrido_completo_y_espera(self):
        c = self.cita(10)
        self.leer('AA01', self.box, 9, 5)
        for estado, cuando in ((Estado.CONFIRMADA, (9,)), (Estado.EN_ESPERA, (9, 50)),
                               (Estado.EN_ATENCION, (10, 12)), (Estado.ATENDIDA, (10, 50))):
            c = cambiar_estado(c, estado, self.recepcionista, hora(*cuando))
        self.assertEqual(c.espera_minutos, 12)  # llegar antes no cuenta como espera

    def test_no_se_atiende_si_el_box_no_tiene_encargado(self):
        c = cambiar_estado(self.cita(10), Estado.EN_ESPERA, None, hora(9, 50))
        with self.assertRaises(ValidationError):
            cambiar_estado(c, Estado.EN_ATENCION, self.odonto, hora(10))

    def test_pasos_no_permitidos(self):
        c = self.cita(10)
        for estado, cuando in ((Estado.ATENDIDA, hora(10)), (Estado.NO_ASISTIO, hora(9, 59)),
                               (Estado.EN_ESPERA, hora(9) - timedelta(days=1)), ('OTRO', hora(10)), ('', hora(10))):
            with self.subTest(estado), self.assertRaises(ValidationError):
                cambiar_estado(c, estado, self.recepcionista, cuando)

    def test_cada_quien_cambia_lo_suyo(self):
        c = self.cita(10)
        with self.assertRaises(ValidationError):
            cambiar_estado(c, Estado.CANCELADA, self.odonto, hora(9))
        self.leer('AA01', self.box, 9, 5)
        c = cambiar_estado(c, Estado.EN_ESPERA, self.recepcionista, hora(9, 50))
        with self.assertRaises(ValidationError):
            cambiar_estado(c, Estado.EN_ATENCION, self.relevo, hora(10))
        cambiar_estado(c, Estado.EN_ATENCION, self.odonto, hora(10))

    def test_no_se_marca_vacio_un_box_con_paciente(self):
        self.leer('AA01', self.box, 9, 5)
        c = cambiar_estado(self.cita(10), Estado.EN_ESPERA, None, hora(9, 50))
        c = cambiar_estado(c, Estado.EN_ATENCION, self.odonto, hora(10))
        with self.assertRaises(ValidationError):
            acceso.retirar_encargo(self.box, self.odonto, sala_vacia=True, ahora=hora(10, 10))
        cambiar_estado(c, Estado.ATENDIDA, self.odonto, hora(10, 40))
        acceso.retirar_encargo(self.box, self.odonto, sala_vacia=True, ahora=hora(10, 45))
        self.assertFalse(Encargo.objects.filter(fin=None, zona=self.box).exists())


class CodigoDeCita(Base):
    def test_ventana_de_horario(self):
        c = self.cita(10)
        for cuando, motivo in (((9, 14), 'CITA_FUERA_DE_HORARIO'), ((9, 15), 'CITA_VALIDA'),
                               ((11, 15), 'CITA_VALIDA'), ((11, 16), 'CITA_FUERA_DE_HORARIO')):
            with self.subTest(cuando):
                self.assertEqual(self.codigo(c.codigo.lower(), self.autos, *cuando).motivo, motivo)

    def test_nunca_abre_salas_del_personal(self):
        c = self.cita(10)
        self.leer('AA01', self.box, 9, 5)
        for zona in (self.box, self.bodega):
            self.verificar(self.codigo(c.codigo, zona, 10), 'DENEGADO', 'SOLO_ACOMPANADO')

    def test_recepcion_marca_la_llegada_una_vez(self):
        c = self.cita(10)
        self.verificar(self.codigo(c.codigo, self.recepcion, 9, 40), 'DENEGADO', 'SALA_CERRADA')
        self.leer('RR01', self.recepcion, 9, 45)
        for m in (50, 55):
            self.verificar(self.codigo(c.codigo, self.recepcion, 9, m), 'PERMITIDO', 'CITA_VALIDA')
        c.refresh_from_db()
        self.assertEqual((c.estado, c.llego_en), (Estado.EN_ESPERA, hora(9, 50)))

    def test_codigo_falso_o_cita_cancelada(self):
        c = cambiar_estado(self.cita(10), Estado.CANCELADA, self.recepcionista, hora(9))
        self.verificar(self.codigo(c.codigo, self.autos, 10), 'DENEGADO', 'CITA_NO_VIGENTE')
        self.verificar(self.codigo('ZZZZZZZZ', self.autos, 10), 'DENEGADO', 'CODIGO_NO_VALIDO')

    def test_el_codigo_no_queda_en_el_historial(self):
        c = self.cita(10)
        self.codigo(c.codigo, self.autos, 10)
        self.assertNotIn(c.codigo, str(EventoAcceso.objects.values().get()))


class Estacionamiento(Base):
    def test_se_llena_y_se_libera(self):
        a, b, c = (self.cita(h, paciente=self.otro(h)) for h in (9, 10, 11))
        self.codigo(a.codigo, self.autos, 9)
        self.codigo(b.codigo, self.autos, 9, 30)
        self.verificar(self.codigo(c.codigo, self.autos, 10, 20), 'DENEGADO', 'SIN_CUPO')
        self.salir(10, 25, codigo=a.codigo)
        self.verificar(self.codigo(c.codigo, self.autos, 10, 30), 'PERMITIDO', 'CITA_VALIDA')
        self.assertEqual(self.libres(10, 31), 0)
        self.assertFalse(Estadia.objects.get(cita=a).salida_estimada)

    def test_entrar_dos_veces_no_ocupa_dos_cupos(self):
        for m in (0, 5):
            self.leer('AA01', self.autos, 9, m)
        self.assertEqual(self.libres(9, 10), 1)

    def test_salir_siempre_se_permite_aunque_no_se_sepa_quien(self):
        self.verificar(self.salir(9), 'PERMITIDO', 'SALIDA')
        self.leer('AA01', self.autos, 9, 10)
        self.leer('AA03', self.autos, 9, 20)
        self.salir(9, 30, uid='FFFF')
        estadia = Estadia.objects.get(usuario=self.odonto)  # la más antigua
        self.assertTrue(estadia.salida and estadia.salida_estimada)
        self.assertEqual(self.libres(9, 31), 1)

    def test_sin_cupos_definidos_no_controla(self):
        Departamento.objects.filter(pk=self.autos.pk).update(cupos=None)
        self.leer('AA01', self.autos, 9)
        self.assertFalse(Estadia.objects.exists())


class Privacidad(Base):
    def test_el_profesional_ve_solo_sus_citas_y_sin_codigo(self):
        c = self.cita(10)
        self.assertNotIn('codigo', self.api(self.odonto).get('/api/citas/').json()[0])
        self.assertIn('codigo', self.api(self.recepcionista).get('/api/citas/').json()[0])
        self.assertEqual(self.api(self.relevo).get('/api/citas/').json(), [])
        self.assertEqual(self.api(self.relevo).post(f'/api/citas/{c.pk}/estado/', {'estado': 'CANCELADA'}).status_code, 404)

    def test_solo_gestion_ve_pacientes(self):
        for ruta in ('/api/pacientes/', '/api/estacionamiento/'):
            self.assertEqual(self.api(self.odonto).get(ruta).status_code, 403)
            self.assertEqual(self.api(self.recepcionista).get(ruta).status_code, 200)
            self.assertEqual(APIClient().get(ruta).status_code, 401)

    def test_eliminar_quita_los_datos_y_conserva_la_cita(self):
        c = self.cita(10)
        eliminar_paciente(self.paciente)
        c.refresh_from_db()
        self.paciente.refresh_from_db()
        self.assertEqual((c.estado, self.paciente.nombre, self.paciente.telefono), (Estado.CANCELADA, 'Paciente eliminado', ''))
        nuevo = self.otro(1)
        eliminar_paciente(nuevo)
        self.assertFalse(Paciente.objects.filter(nombre='Paciente 1').exists())


class Api(Base):
    def test_recepcion_agenda_y_se_valida(self):
        api = self.api(self.recepcionista)
        datos = {'paciente': self.paciente.pk, 'profesional': self.odonto.pk, 'box': self.box.pk,
                 'inicio': '2027-01-11T10:00', 'fin': '2027-01-11T10:45'}
        r = api.post('/api/citas/', datos)
        self.assertEqual((r.status_code, r.json()['estado']), (201, 'RESERVADA'))
        self.assertEqual(api.post('/api/citas/', datos).status_code, 400)
        url = f"/api/citas/{r.json()['id']}/"
        self.assertEqual(api.patch(url, {'fin': '2027-01-11T15:00'}).status_code, 400)
        self.assertEqual(api.patch(url, {'fin': '2027-01-11T11:00'}).status_code, 200)
        self.assertEqual(api.post(url + 'estado/', {'estado': 'CONFIRMADA'}).json()['estado'], 'CONFIRMADA')
        self.assertEqual(self.api(self.odonto).post('/api/citas/', datos).status_code, 403)
        for dia, n in (('2027-01-11', 1), ('2027-01-12', 0)):
            self.assertEqual(len(api.get(f'/api/citas/?dia={dia}').json()), n)
        for dia in ('ayer', '9999-12-31', '2027-02-30'):
            self.assertEqual(api.get(f'/api/citas/?dia={dia}').status_code, 400, dia)

    def test_lector_acepta_tarjeta_o_codigo_y_salida_sin_datos(self):
        c = self.cita(10)

        def enviar(lector, datos):
            clave = lector.generar_clave()
            lector.save()
            api = APIClient(HTTP_AUTHORIZATION=f'Lector {lector.pk}.{clave}')
            with self.a_las(10):
                return api.post('/api/acceso/', datos, format='json')
        entrada, salida = self.lector(self.autos), self.lector(self.autos, 'SALIDA')
        for malo in ({}, {'uid': 'AA01', 'codigo': c.codigo}):
            self.assertEqual(enviar(entrada, malo).status_code, 400)
        self.assertEqual(enviar(entrada, {'codigo': c.codigo}).json()['motivo'], 'CITA_VALIDA')
        self.assertEqual(enviar(salida, {}).json()['motivo'], 'SALIDA')


class Pantallas(Base):
    def entrar(self, usuario):
        self.client.force_login(usuario)

    def test_abren(self):
        c = self.cita(10)
        self.leer('AA01', self.autos, 9)
        with self.a_las(10):
            self.entrar(self.recepcionista)
            for nombre, *args in (('agenda',), ('indicadores',), ('estacionamiento',), ('home',), ('paciente_list',),
                                  ('paciente_create',), ('paciente_update', self.paciente.pk), ('cita_create',),
                                  ('cita_detail', c.pk), ('cita_update', c.pk), ('evento_list',)):
                with self.subTest(nombre):
                    self.assertEqual(self.client.get(reverse(nombre, args=args)).status_code, 200)
            for dia in ('x', '0001-01-01', '9999-12-31', '2027-02-30'):
                self.assertEqual(self.client.get(reverse('agenda'), {'dia': dia}).status_code, 200, dia)
            self.assertContains(self.client.get(reverse('agenda')), 'Marcar llegada')

    def test_agendar_y_avanzar_desde_la_web(self):
        with self.a_las(9):
            self.entrar(self.recepcionista)
            datos = {'paciente': self.paciente.pk, 'profesional': self.odonto.pk, 'box': self.box.pk,
                     'inicio': '2027-01-11T10:00', 'fin': '2027-01-11T10:45'}
            r = self.client.post(reverse('cita_create'), datos)
            c = Cita.objects.get()
            self.assertRedirects(r, reverse('cita_detail', args=[c.pk]))
            self.assertContains(self.client.post(reverse('cita_create'), datos), 'ya tiene una cita')
            self.client.post(reverse('cita_estado', args=[c.pk]), {'estado': 'CONFIRMADA'})
        c.refresh_from_db()
        self.assertEqual(c.estado, 'CONFIRMADA')

    def test_el_profesional_no_ve_agenda_ajena_ni_contactos(self):
        c = self.cita(10)
        with self.a_las(9):
            self.entrar(self.relevo)
            self.assertNotContains(self.client.get(reverse('agenda')), self.paciente.nombre)
            self.entrar(self.odonto)
            self.assertContains(self.client.get(reverse('agenda')), self.paciente.nombre)
            for nombre, *args in (('cita_detail', c.pk), ('paciente_list',), ('estacionamiento',), ('indicadores',)):
                self.assertEqual(self.client.get(reverse(nombre, args=args)).status_code, 403, nombre)

    def test_liberar_cupo(self):
        self.leer('AA01', self.autos, 9)
        with self.a_las(10):
            self.entrar(self.recepcionista)
            self.client.post(reverse('cupo_liberar', args=[Estadia.objects.get().pk]))
        self.assertEqual(self.libres(10, 1), 2)


class HorasLibres(Base):
    def libres(self, *cuando):
        with self.a_las(*cuando):
            citas = dia.citas_de(hora(9).date())
            c = dia.cuadro(hora(9).date(), citas, hora(*cuando))
        col = next(c for c in c['columnas'] if c['zona'] == self.box)
        return [(timezone.localtime(t['inicio']).strftime('%H:%M'), timezone.localtime(t['fin']).strftime('%H:%M')) for t in col['libres']]

    def test_descuenta_citas_y_une_turnos(self):
        # Odonto 9 a 14 y relevo 13 a 19 comparten el box.
        self.assertEqual(self.libres(8), [('09:00', '19:00')])
        self.cita(10)
        self.assertEqual(self.libres(8), [('09:00', '10:00'), ('10:45', '19:00')])

    def test_no_ofrece_horas_pasadas_ni_muy_cortas(self):
        self.cita(10)
        self.assertEqual(self.libres(9, 41), [('10:45', '19:00')])
        self.assertEqual(self.libres(11, 1), [('11:05', '19:00')])
        self.assertEqual(self.libres(18, 40), [])

    def test_no_ofrece_a_un_profesional_ocupado_en_otro_box(self):
        box2 = Departamento.objects.create(nombre='Box 2', modo=Modo.ENCARGADO, atiende_pacientes=True)
        self.permitir(self.odonto, box2, puede_encargar=True)
        self.cita(10, box=box2)
        self.assertEqual(self.libres(8), [('09:00', '10:00'), ('10:45', '19:00')])

    def test_cancelar_vuelve_a_ofrecer_la_hora(self):
        cambiar_estado(self.cita(10), Estado.CANCELADA, self.recepcionista, hora(9))
        self.assertEqual(self.libres(8), [('09:00', '19:00')])

    def test_toda_hora_ofrecida_se_puede_agendar(self):
        self.cita(10)
        with self.a_las(8):
            self.client.force_login(self.recepcionista)
            html = self.client.get(reverse('agenda')).content.decode()
            enlace = re.search(r'href="([^"]*inicio=2027-01-11T10:45)"', html)[1].replace('&amp;', '&')
            form = self.client.get(enlace).context['form']
        self.assertEqual((str(form['box'].value()), form['fin'].value()[-5:] if isinstance(form['fin'].value(), str)
                          else form['fin'].value().strftime('%H:%M')), (str(self.box.pk), '11:30'))
        self.cita(10, 45, paciente=self.otro(1))

    def test_dia_sin_turnos(self):
        c = dia.cuadro(date(2027, 3, 1), [], hora(9))
        self.assertEqual((len(c['horas']), c['ahora'], c['columnas'][0]['libres']), (10, None, []))


class Inicio(Base):
    def test_muestra_atencion_y_espera(self):
        self.leer('AA01', self.box, 9, 5)
        a = cambiar_estado(self.cita(10), Estado.EN_ESPERA, None, hora(9, 50))
        cambiar_estado(a, Estado.EN_ATENCION, self.odonto, hora(10))
        b = cambiar_estado(self.cita(11, paciente=self.otro(7)), Estado.EN_ESPERA, None, hora(10, 5))
        with self.a_las(10, 17):
            self.client.force_login(self.recepcionista)
            r = self.client.get(reverse('home'))
            self.assertContains(r, 'Atendiendo a Ana Lagos Toro desde las 10:00')
            self.assertContains(r, '12 min')
            # Un trabajador no ve pacientes ajenos, aunque pueda usar el mismo box.
            self.client.force_login(self.relevo)
            self.assertNotContains(self.client.get(reverse('home')), 'Ana Lagos')
            self.client.force_login(self.recepcionista)
            r = self.client.post(reverse('cita_estado', args=[b.pk]), {'estado': 'CANCELADA', 'volver': 'inicio'})
            self.assertRedirects(r, reverse('home'))

    def test_vista_lista_e_inicio_invalido(self):
        self.cita(10)
        with self.a_las(9):
            self.client.force_login(self.recepcionista)
            self.assertNotContains(self.client.get(reverse('agenda'), {'vista': 'lista'}), 'class="cuadro"')
            for malo in ('x', '2027-02-30T10:00', '9999-12-31T23:59', '2027-01-11T10:00+99:00'):
                self.assertEqual(self.client.get(reverse('cita_create'), {'inicio': malo, 'box': 'x'}).status_code, 200, malo)


class Indicadores(Base):
    def test_calculos_conocidos(self):
        for n in range(6):  # 6 confirmadas: 1 falta. 4 sin confirmar: bajo el mínimo, no se muestran.
            Cita.objects.create(
                paciente=self.otro(n), profesional=self.odonto, box=self.box, inicio=hora(9 + n % 4), fin=hora(10 + n % 4),
                estado=Estado.NO_ASISTIO if n == 0 else Estado.ATENDIDA, confirmada_en=hora(8),
                **({} if n == 0 else {'llego_en': hora(9 + n % 4), 'atendido_en': hora(9 + n % 4, n), 'terminado_en': hora(9 + n % 4, n + 30)}))
        for n in range(4):
            Cita.objects.create(paciente=self.paciente, profesional=self.odonto, box=self.box, inicio=hora(9), fin=hora(10),
                                estado=Estado.NO_ASISTIO)
        with self.a_las(20):
            r = indicadores.resumen(hora(9).date(), hora(9).date())
        self.assertEqual((r['citas'], r['atendidas'], r['inasistencia'], r['espera']), (10, 5, 50, 3))
        self.assertEqual([f['casos'] for f in r['por_confirmacion']], [6])
        self.assertAlmostEqual(r['por_confirmacion'][0]['valor'], 100 / 6)
        self.assertAlmostEqual(r['ocupacion'][0]['valor'], 50)  # 150 minutos atendiendo en 5 horas de turno

    def test_sin_datos(self):
        self.assertEqual(indicadores.resumen(hora(9).date(), hora(9).date())['inasistencia'], None)
