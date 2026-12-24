"""Pruebas de las reglas de la clínica. Todas las personas y tarjetas son ficticias."""
from datetime import date, datetime, time, timedelta
from io import StringIO
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import UserPerfil, UserPerfilAsignacion, UsuarioApp
from agenda.models import Cita
from sensores.models import Barrera, EventoAcceso, Sensor
from zonas.models import Departamento

from . import analisis, servicios
from .models import Encargo, Estadia, Lector, PermisoZona, Turno

Modo = Departamento.Modo
CLAVE = 'clave-de-prueba-1'


def hora(h, m=0):
    return timezone.make_aware(datetime(2027, 1, 11, h, m))


# El cifrado real de claves es lento a propósito; en pruebas basta uno rápido.
clave_rapida = override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])


@clave_rapida
class Base(TestCase):
    def setUp(self):
        self.box = Departamento.objects.create(nombre='Box 1', modo=Modo.ENCARGADO)
        self.bodega = Departamento.objects.create(nombre='Bodega', modo=Modo.AUTORIZADOS)
        self.odonto = self.persona('odonto', 'AA01', 9, 14)
        self.relevo = self.persona('relevo', 'AA02', 13, 19)
        self.asistente = self.persona('asistente', 'AA03', 9, 18)
        for quien in (self.odonto, self.relevo):
            self.permitir(quien, self.box, puede_encargar=True)
        self.permitir(self.asistente, self.box)

    def persona(self, nombre, uid, inicio=None, fin=None, rol=None):
        u = UsuarioApp.objects.create_user(f'{nombre}@clinica.example', nombre, CLAVE, is_active=True)
        if rol:
            perfil, _ = UserPerfil.objects.get_or_create(nombre=rol)
            u.active_asignacion = UserPerfilAsignacion.objects.create(user=u, perfil=perfil)
            u.save()
        Sensor.objects.create(uid=uid, usuario=u, departamento=self.bodega)
        if inicio is not None:
            Turno.objects.create(usuario=u, inicio=hora(inicio), fin=hora(fin))
        return u

    def permitir(self, usuario, zona, **extra):
        return PermisoZona.objects.create(usuario=usuario, zona=zona, **extra)

    def a_las(self, *args):
        return mock.patch('django.utils.timezone.now', return_value=hora(*args))

    def leer(self, uid, zona, *cuando):
        lector, _ = Lector.objects.get_or_create(nombre=zona.nombre, defaults={'zona': zona})
        with self.a_las(*cuando):
            return servicios.registrar_intento(uid, lector)

    def verificar(self, evento, resultado, motivo):
        self.assertEqual((evento.resultado, evento.motivo), (resultado, motivo))


class ReglasTarjeta(Base):
    def test_tarjeta_desconocida_se_rechaza_y_queda_registrada(self):
        e = self.leer('ffff', self.bodega, 10)
        self.verificar(e, 'DENEGADO', 'TARJETA_DESCONOCIDA')
        self.assertEqual((e.uid_leido, e.sensor, e.zona), ('FFFF', None, self.bodega))

    def test_tarjetas_que_no_sirven(self):
        self.permitir(self.asistente, self.bodega)
        for estado in ('PERDIDO', 'BLOQUEADO', 'INACTIVO'):
            Sensor.objects.filter(uid='AA03').update(estado=estado)
            self.verificar(self.leer('AA03', self.bodega, 10), 'DENEGADO', 'TARJETA_NO_ACTIVA')

    def test_tarjeta_sin_persona(self):
        Sensor.objects.create(uid='BB01', departamento=self.bodega)
        self.verificar(self.leer('BB01', self.bodega, 10), 'DENEGADO', 'TARJETA_SIN_PERSONA')

    def test_persona_o_sala_desactivada(self):
        self.permitir(self.asistente, self.bodega)
        UsuarioApp.objects.filter(pk=self.asistente.pk).update(is_active=False)
        self.verificar(self.leer('AA03', self.bodega, 10), 'DENEGADO', 'PERSONA_INACTIVA')
        Departamento.objects.filter(pk=self.bodega.pk).update(is_active=False)
        self.bodega.refresh_from_db()
        self.verificar(self.leer('AA01', self.bodega, 10), 'DENEGADO', 'ZONA_INACTIVA')

    def test_borrar_la_tarjeta_conserva_el_historial(self):
        e = self.leer('AA03', self.box, 10)
        Sensor.objects.get(uid='AA03').delete()
        e.refresh_from_db()
        self.assertIsNone(e.sensor)
        self.assertIn('AA03', str(e))


class ReglasSalaAutorizada(Base):
    def test_exige_permiso_y_turno(self):
        self.verificar(self.leer('AA03', self.bodega, 10), 'DENEGADO', 'SIN_PERMISO')
        self.permitir(self.asistente, self.bodega)
        self.verificar(self.leer('AA03', self.bodega, 10), 'PERMITIDO', 'AUTORIZADO')
        self.verificar(self.leer('AA03', self.bodega, 8, 59), 'DENEGADO', 'FUERA_DE_TURNO')
        self.verificar(self.leer('AA03', self.bodega, 18), 'DENEGADO', 'FUERA_DE_TURNO')

    def test_anticipo_del_estacionamiento(self):
        est = Departamento.objects.create(nombre='Estacionamiento', modo=Modo.AUTORIZADOS, minutos_anticipo=30)
        self.permitir(self.asistente, est)
        self.verificar(self.leer('AA03', est, 8, 30), 'PERMITIDO', 'AUTORIZADO')
        self.verificar(self.leer('AA03', est, 8, 29), 'DENEGADO', 'FUERA_DE_TURNO')

    def test_visita_temporal_no_necesita_turno_pero_vence(self):
        visita = self.persona('tecnico', 'CC01')
        self.permitir(visita, self.bodega, desde=hora(10), hasta=hora(12))
        self.verificar(self.leer('CC01', self.bodega, 9, 59), 'DENEGADO', 'PERMISO_FUERA_DE_FECHA')
        self.verificar(self.leer('CC01', self.bodega, 11), 'PERMITIDO', 'AUTORIZADO')
        self.verificar(self.leer('CC01', self.bodega, 12), 'DENEGADO', 'PERMISO_FUERA_DE_FECHA')


class ReglasSalaPublica(Base):
    def test_abre_en_horario_a_cualquier_tarjeta_registrada(self):
        est = Departamento.objects.create(
            nombre='Clientes', modo=Modo.PUBLICO, hora_apertura=time(8), hora_cierre=time(20))
        self.persona('cliente', 'DD01')
        self.verificar(self.leer('DD01', est, 8), 'PERMITIDO', 'HORARIO_PUBLICO')
        self.verificar(self.leer('DD01', est, 20), 'DENEGADO', 'SIN_PERMISO')


class ReglasEncargado(Base):
    def test_la_asistente_entra_solo_cuando_hay_encargado(self):
        self.verificar(self.leer('AA03', self.box, 9, 5), 'DENEGADO', 'SIN_ENCARGADO')
        self.verificar(self.leer('AA01', self.box, 9, 10), 'PERMITIDO', 'ABRE_COMO_ENCARGADO')
        self.verificar(self.leer('AA03', self.box, 9, 15), 'PERMITIDO', 'AUTORIZADO')

    def test_en_un_box_abierto_no_entra_cualquiera(self):
        self.persona('cliente', 'DD01')
        self.leer('AA01', self.box, 9, 10)
        self.verificar(self.leer('DD01', self.box, 10), 'DENEGADO', 'SIN_PERMISO')

    def test_recepcion_abierta_deja_entrar_a_clientes(self):
        rec = Departamento.objects.create(nombre='Recepción', modo=Modo.ENCARGADO, libre_con_encargado=True)
        self.permitir(self.odonto, rec, puede_encargar=True)
        self.persona('cliente', 'DD01')
        self.verificar(self.leer('DD01', rec, 9, 5), 'DENEGADO', 'SIN_PERMISO')
        self.leer('AA01', rec, 9, 10)
        self.verificar(self.leer('DD01', rec, 9, 15), 'PERMITIDO', 'ABIERTA_POR_ENCARGADO')

    def test_si_olvida_marcar_la_sala_se_cierra_al_terminar_su_turno(self):
        self.leer('AA01', self.box, 9, 10)
        self.verificar(self.leer('AA03', self.box, 13, 59), 'PERMITIDO', 'AUTORIZADO')
        self.verificar(self.leer('AA03', self.box, 14), 'DENEGADO', 'SIN_ENCARGADO')
        sala = next(s for s in servicios.estado_salas(hora(14)) if s['zona'] == self.box)
        self.assertEqual(sala['clase'], 'alerta')

    def test_un_encargo_olvidado_no_revive_con_el_turno_del_dia_siguiente(self):
        self.leer('AA01', self.box, 9, 10)
        un_dia = timedelta(days=1)
        for quien in (self.odonto, self.asistente):
            Turno.objects.create(usuario=quien, inicio=hora(9) + un_dia, fin=hora(14) + un_dia)
        lector = Lector.objects.get(zona=self.box)
        antes = servicios.registrar_intento('AA03', lector, ahora=hora(9, 5) + un_dia)
        self.verificar(antes, 'DENEGADO', 'SIN_ENCARGADO')
        llega = servicios.registrar_intento('AA01', lector, ahora=hora(9, 6) + un_dia)
        self.verificar(llega, 'PERMITIDO', 'ABRE_COMO_ENCARGADO')
        self.assertEqual(Encargo.objects.earliest('inicio').cierre, 'RELEVO')

    def test_el_relevo_cierra_el_encargo_olvidado(self):
        self.leer('AA01', self.box, 9, 10)
        self.verificar(self.leer('AA02', self.box, 14, 5), 'PERMITIDO', 'ABRE_COMO_ENCARGADO')
        self.assertEqual(Encargo.objects.filter(zona=self.box, fin__isnull=True).get().usuario, self.relevo)
        self.assertEqual(Encargo.objects.get(usuario=self.odonto).cierre, 'RELEVO')

    def test_el_aseo_entra_solo_con_el_box_desocupado(self):
        aseo = self.persona('aseo', 'EE01', 9, 21)
        self.permitir(aseo, self.box, momento=PermisoZona.Momento.SIN_ENCARGADO)
        self.leer('AA01', self.box, 9, 10)
        self.verificar(self.leer('EE01', self.box, 10), 'DENEGADO', 'SALA_EN_USO')
        self.verificar(self.leer('EE01', self.box, 20), 'PERMITIDO', 'AUTORIZADO')


class RetiroDelEncargado(Base):
    def setUp(self):
        super().setUp()
        self.leer('AA01', self.box, 9, 10)

    def retirar(self, actor, *cuando, **opciones):
        with self.a_las(*cuando):
            return servicios.retirar_encargo(self.box, actor, **opciones)

    def test_no_puede_irse_sin_traspasar_ni_confirmar(self):
        with self.assertRaises(ValidationError):
            self.retirar(self.odonto, 13)
        with self.assertRaises(ValidationError):
            self.retirar(self.odonto, 13, traspasar_a=self.relevo, sala_vacia=True)
        self.assertEqual(servicios.encargo_abierto(self.box, hora(20)).usuario, self.odonto)

    def test_traspaso_mantiene_la_sala_abierta(self):
        self.retirar(self.odonto, 13, 30, traspasar_a=self.relevo)
        self.assertEqual(servicios.encargo_abierto(self.box, hora(20)).usuario, self.relevo)
        self.verificar(self.leer('AA03', self.box, 15), 'PERMITIDO', 'AUTORIZADO')

    def test_sala_vacia_cierra(self):
        self.assertIsNone(self.retirar(self.odonto, 13, sala_vacia=True))
        self.verificar(self.leer('AA03', self.box, 13, 5), 'DENEGADO', 'SIN_ENCARGADO')

    def test_no_se_traspasa_a_quien_no_puede(self):
        for destino, cuando in ((self.asistente, (13,)), (self.relevo, (12,)), (self.odonto, (13,))):
            with self.assertRaises(ValidationError):
                self.retirar(self.odonto, *cuando, traspasar_a=destino)

    def test_solo_el_encargado_o_un_administrador(self):
        with self.assertRaises(ValidationError):
            self.retirar(self.asistente, 13, sala_vacia=True)
        self.retirar(self.persona('admin', 'FF01', rol='ADMIN'), 13, sala_vacia=True)
        self.assertIsNone(servicios.encargo_abierto(self.box, hora(20)))


class Turnos(Base):
    def test_no_se_cruzan(self):
        with self.assertRaises(ValidationError):
            Turno(usuario=self.odonto, inicio=hora(13), fin=hora(15)).full_clean()
        Turno(usuario=self.odonto, inicio=hora(14), fin=hora(15)).full_clean()


class ApiLector(Base):
    def setUp(self):
        super().setUp()
        self.lector = Lector(nombre='Puerta box', zona=self.box)
        self.clave = self.lector.generar_clave()
        self.lector.save()
        self.api = APIClient()

    def enviar(self, credencial=None, **datos):
        if credencial:
            self.api.credentials(HTTP_AUTHORIZATION=f'Lector {credencial}')
        return self.api.post(reverse('intento_acceso_uid'), datos or {'uid': 'AA01'}, format='json')

    def test_sin_clave_o_con_clave_falsa_no_consulta(self):
        self.assertEqual(self.enviar().status_code, 401)
        for mala in (f'{self.lector.pk}.falsa', 'x', '²·a', '999.' + self.clave, '9' * 40 + '.a'):
            self.assertEqual(self.enviar(mala.encode().decode('latin-1')).status_code, 401, mala)
        self.assertEqual(EventoAcceso.objects.count(), 0)

    def test_lector_valido_usa_su_propia_sala(self):
        with self.a_las(10):
            r = self.enviar(f'{self.lector.pk}.{self.clave}', uid='aa01', zona=self.bodega.pk)
        self.assertEqual((r.status_code, r.json()['motivo']), (200, 'ABRE_COMO_ENCARGADO'))
        e = EventoAcceso.objects.get()
        self.assertEqual((e.zona, e.lector), (self.box, self.lector))

    def test_rechazo_responde_403_y_queda_registrado(self):
        r = self.enviar(f'{self.lector.pk}.{self.clave}', uid='FFFF')
        self.assertEqual((r.status_code, r.json()['resultado']), (403, 'DENEGADO'))
        self.assertEqual(EventoAcceso.objects.count(), 1)

    def test_lector_desactivado(self):
        Lector.objects.update(activo=False)
        self.assertEqual(self.enviar(f'{self.lector.pk}.{self.clave}').status_code, 401)

    def test_la_clave_no_se_guarda(self):
        self.assertNotIn(self.clave, str(Lector.objects.values().get()))


class ApiGestion(Base):
    def setUp(self):
        super().setUp()
        self.admin = self.persona('admin', 'FF01', rol='ADMIN')
        self.operador = self.persona('operador', 'FF02', rol='OPERADOR')

    def api(self, usuario):
        c = APIClient()
        c.force_authenticate(usuario)
        return c

    def test_barrera_guarda_estado_y_evento(self):
        b = Barrera.objects.create()
        r = self.api(self.admin).post(f'/api/barreras/{b.pk}/abrir/')
        self.assertEqual((r.status_code, r.json()['estado']), (200, 'ABIERTA'))
        self.assertEqual(EventoAcceso.objects.get().motivo, 'MANUAL')

    def test_eventos_filtran_y_paginan(self):
        self.leer('FFFF', self.box, 10)
        self.leer('AA01', self.box, 10)
        api = self.api(self.operador)
        self.assertEqual(api.get('/api/eventos/').json()['count'], 2)
        self.assertEqual(api.get('/api/eventos/?resultado=denegado').json()['count'], 1)
        self.assertEqual(api.get(f'/api/eventos/?zona={self.bodega.pk}').json()['count'], 0)
        self.assertEqual(api.get('/api/eventos/?desde=2027-01-12').json()['count'], 0)
        self.assertEqual(api.get('/api/eventos/?hasta=2027-01-11').json()['count'], 2)
        for malo in ('desde=ayer', 'desde=2027-13-40', 'zona=box'):
            self.assertEqual(api.get(f'/api/eventos/?{malo}').status_code, 400, malo)

    def test_permisos_por_perfil(self):
        turno = {'usuario': self.odonto.pk, 'inicio': '2027-01-12T09:00', 'fin': '2027-01-12T14:00'}
        self.assertEqual(self.api(self.operador).post('/api/turnos/', turno).status_code, 403)
        self.assertEqual(self.api(self.odonto).get('/api/eventos/').status_code, 403)
        self.assertEqual(self.api(self.admin).post('/api/turnos/', turno).status_code, 201)
        self.assertEqual(self.api(self.admin).post('/api/turnos/', turno).status_code, 400)

    def test_edicion_parcial_valida_el_registro_completo(self):
        t = Turno.objects.get(usuario=self.odonto)
        r = self.api(self.admin).patch(f'/api/turnos/{t.pk}/', {'fin': '2027-01-11T08:00'})
        self.assertEqual(r.status_code, 400)
        r = self.api(self.admin).patch(f'/api/zonas/{self.bodega.pk}/', {'modo': 'PUBLICO'})
        self.assertEqual(r.status_code, 400)

    def test_bloquear_una_tarjeta_con_persona(self):
        s = Sensor.objects.get(uid='AA01')
        r = self.api(self.admin).patch(f'/api/sensores/{s.pk}/', {'estado': 'BLOQUEADO'})
        self.assertEqual(r.status_code, 200)

    def test_uid_repetido_con_otras_mayusculas(self):
        r = self.api(self.admin).post('/api/sensores/', {'uid': 'aa01', 'departamento': self.box.pk})
        self.assertEqual(r.status_code, 400)

    def test_encargado_sin_perfil_de_gestion_toma_y_traspasa(self):
        api = self.api(self.odonto)
        with self.a_las(13, 30):
            self.assertEqual(api.post(f'/api/zonas/{self.box.pk}/tomar_encargo/').status_code, 201)
            url = f'/api/zonas/{self.box.pk}/retirar_encargo/'
            self.assertEqual(api.post(url).status_code, 400)
            r = api.post(url, {'traspasar_a': self.relevo.pk})
        self.assertEqual(r.json()['encargado']['usuario'], self.relevo.pk)
        self.assertEqual(self.api(self.asistente).post(url, {'sala_vacia': True}).status_code, 400)


class Ingreso(Base):
    def entrar(self, clave):
        return self.client.post('/api/auth/login/', {'email': self.odonto.email, 'password': clave})

    def test_cinco_claves_malas_bloquean_y_luego_se_libera(self):
        for _ in range(5):
            self.assertEqual(self.entrar('mala').status_code, 401)
        self.assertEqual(self.entrar(CLAVE).status_code, 401)
        self.assertFalse(self.client.login(username=self.odonto.email, password=CLAVE))
        UsuarioApp.objects.update(locked_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.entrar(CLAVE).status_code, 200)

    def test_ingreso_correcto_reinicia_la_cuenta(self):
        for _ in range(4):
            self.entrar('mala')
        self.assertEqual(self.entrar(CLAVE).status_code, 200)
        self.odonto.refresh_from_db()
        self.assertEqual(self.odonto.failed_login_attempts, 0)


class Web(Base):
    def setUp(self):
        super().setUp()
        self.admin = self.persona('admin', 'FF01', 8, 20, rol='ADMIN')
        self.leer('AA01', self.box, 9, 10)

    def test_todas_las_pantallas_abren(self):
        with self.a_las(10):
            self.client.force_login(self.admin)
        t, p = Turno.objects.first(), PermisoZona.objects.first()
        s = Sensor.objects.first()
        for nombre, *args in (
            ('home',), ('analisis',), ('analisis_csv',), ('evento_list',), ('turno_list',), ('turno_create',), ('turno_update', t.pk),
            ('turno_delete', t.pk), ('permiso_list',), ('permiso_create',), ('permiso_update', p.pk),
            ('permiso_delete', p.pk), ('sensor_list',), ('sensor_create',), ('sensor_delete', s.pk),
            ('departamento_list',), ('departamento_update', self.box.pk), ('departamento_delete', self.box.pk),
            ('usuario_list',), ('usuario_create',), ('usuario_delete', self.odonto.pk), ('encargo_retirar', self.box.pk),
        ):
            with self.subTest(nombre), self.a_las(10):
                self.assertEqual(self.client.get(reverse(nombre, args=args)).status_code, 200)
        with self.a_las(10):
            self.assertContains(self.client.get(reverse('usuario_list')), self.odonto.email)

    def test_retiro_web_exige_elegir(self):
        url = reverse('encargo_retirar', args=[self.box.pk])
        with self.a_las(13, 30):
            self.client.force_login(self.odonto)
            self.assertContains(self.client.post(url), 'Elige una opción')
            self.assertRedirects(self.client.post(url, {'traspasar_a': self.relevo.pk}), '/')
        self.assertEqual(servicios.encargo_abierto(self.box, hora(20)).usuario, self.relevo)

    def test_trabajador_ve_solo_sus_salas(self):
        self.client.force_login(self.odonto)
        r = self.client.get('/')
        self.assertContains(r, 'Box 1')
        self.assertNotContains(r, 'Bodega')
        self.assertNotContains(r, 'Últimos accesos')
        self.assertEqual(self.client.get(reverse('evento_list')).status_code, 403)

    def test_eliminar_protege_a_quien_fue_encargado(self):
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(reverse('usuario_delete', args=[self.odonto.pk])), reverse('usuario_list'))
        self.assertTrue(UsuarioApp.objects.filter(pk=self.odonto.pk).exists())
        s = Sensor.objects.get(uid='AA03')
        self.assertRedirects(self.client.post(reverse('sensor_delete', args=[s.pk])), reverse('sensor_list'))
        self.assertFalse(Sensor.objects.filter(pk=s.pk).exists())

    def test_formularios_exigen_csrf(self):
        c = Client(enforce_csrf_checks=True)
        self.assertEqual(c.post(reverse('login'), {}).status_code, 403)

    def test_cerrar_sesion_y_pagina_inexistente(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get('/no-existe/'), 'No encontramos', status_code=404)
        self.assertRedirects(self.client.post(reverse('logout')), reverse('login'))


@clave_rapida
class ClinicaDeEjemplo(TestCase):
    def test_se_puede_repetir_sin_duplicar_ni_mostrar_la_clave(self):
        salida = StringIO()
        with mock.patch.dict('os.environ', {'SEED_PASSWORD': CLAVE}):
            for _ in range(2):
                call_command('seed_smartconnect', stdout=salida)
        self.assertEqual((Departamento.objects.count(), UsuarioApp.objects.count()), (13, 7))
        self.assertEqual(Turno.objects.count(), 49)
        self.assertNotIn(CLAVE, salida.getvalue())

    def test_crear_lector_renueva_la_clave(self):
        call_command('seed_smartconnect', stdout=StringIO())
        claves = []
        for _ in range(2):
            salida = StringIO()
            call_command('crear_lector', 'Puerta bodega', 'Bodega', stdout=salida)
            claves.append(salida.getvalue().split('.')[-1].strip())
        lector = Lector.objects.get()
        self.assertFalse(lector.clave_valida(claves[0]))
        self.assertTrue(lector.clave_valida(claves[1]))


class Alertas(Base):
    """Cada regla se prueba justo en su límite."""
    DIA = date(2027, 1, 11)

    def tipos(self, cuando=(20,), desde=None):
        return [a.tipo for a in analisis.detectar(desde or self.DIA, self.DIA, ahora=hora(*cuando))]

    def test_tres_rechazos_en_diez_minutos(self):
        for m in (0, 5):
            self.leer('FFFF', self.bodega, 10, m)
        self.leer('FFFF', self.bodega, 10, 11)
        self.assertEqual(self.tipos(), [])
        self.leer('FFFF', self.bodega, 10, 12)
        self.leer('FFFF', self.bodega, 10, 14)
        self.assertEqual(self.tipos(), ['RAFAGA'])

    def test_intento_nocturno_avisa_una_sola_vez(self):
        for m in (0, 1, 2, 3):
            self.leer('FFFF', self.bodega, 3, m)
        self.leer('FFFF', self.bodega, 7)
        self.assertEqual(self.tipos(), ['CERRADA'])

    def test_retiro_sin_marcar(self):
        self.leer('AA01', self.box, 9, 10)
        self.assertEqual(self.tipos((13, 59)), [])
        self.assertEqual(self.tipos((14,)), ['OLVIDO'])

    def test_volumen_compara_con_la_mediana(self):
        lector = Lector.objects.create(nombre='b', zona=self.bodega, clave_hash='x')

        def entradas(dia, n):
            EventoAcceso.objects.bulk_create(EventoAcceso(
                zona=self.bodega, lector=lector, uid_leido='AA03', tipo='INTENTO', accion='ENTRAR',
                resultado='PERMITIDO', motivo='AUTORIZADO', fecha_hora=hora(10) - timedelta(days=dia)) for _ in range(n))
        entradas(0, 20)
        self.assertEqual(self.tipos(), [])  # sin historia no se sabe qué es normal
        for d in range(1, 13):
            entradas(d, 4)
        self.assertEqual(self.tipos(), ['VOLUMEN'])
        self.assertEqual(self.tipos(desde=self.DIA - timedelta(days=60)).count('VOLUMEN'), 1)


@clave_rapida
class Simulacion(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_smartconnect', stdout=StringIO())
        cls.salida = StringIO()
        call_command('simular_accesos', dias=14, stdout=cls.salida)

    def entrar(self, correo='administracion'):
        self.client.force_login(UsuarioApp.objects.get(email=f'{correo}@clinica.example'))

    def test_detecta_todo_lo_sembrado(self):
        n = self.salida.getvalue().split('sembradas: ')[1].split('.')[0]
        self.assertGreaterEqual(int(n), 3)
        self.assertIn(f'Detectadas: {n}.', self.salida.getvalue())

    def test_la_simulacion_deja_todo_cerrado(self):
        self.assertFalse(Estadia.objects.filter(salida=None).exists())
        pasadas = Cita.objects.filter(inicio__lt=analisis.inicio_dia(timezone.localdate()))
        self.assertTrue(pasadas.filter(estado='ATENDIDA').exists())
        self.assertFalse(pasadas.exclude(estado__in=['ATENDIDA', 'NO_ASISTIO', 'CANCELADA']).exists())
        self.assertTrue(Cita.objects.filter(inicio__gt=timezone.now()).exists())

    def test_no_toca_datos_reales_y_se_puede_repetir(self):
        lector = Lector.objects.first()
        real = servicios.registrar_intento('FFFF', lector)
        antes = EventoAcceso.objects.count()
        call_command('simular_accesos', dias=14, stdout=StringIO())
        self.assertEqual(EventoAcceso.objects.count(), antes)
        self.assertTrue(EventoAcceso.objects.filter(pk=real.pk).exists())
        self.assertFalse(EventoAcceso.objects.filter(simulado=True, fecha_hora__gte=analisis.inicio_dia(timezone.localdate())).exists())

    def test_los_lectores_simulados_no_pueden_conectarse(self):
        self.assertFalse(Lector.objects.filter(activo=True).exists())

    def test_el_panel_cuadra_con_la_base(self):
        self.entrar()
        r = self.client.get(reverse('analisis'), {'dias': 90})
        datos = r.context['r']
        intentos = EventoAcceso.objects.filter(tipo='INTENTO')
        total = intentos.count()
        permitidos = intentos.filter(resultado='PERMITIDO').count()
        self.assertContains(r, 'datos simulados')
        self.assertEqual(datos['total'], total)
        self.assertEqual(sum(d['total'] for d in datos['dias']), total)
        self.assertEqual(sum(f['total'] for f in datos['mapa']), permitidos)
        self.assertEqual(sum(m['n'] for m in datos['motivos']), total - permitidos)

    def test_solo_compara_con_un_periodo_completo(self):
        self.entrar()
        # Hay 14 días de datos: alcanza para comparar 7 días, pero no 30.
        self.assertGreater(self.client.get(reverse('analisis'), {'dias': 7}).context['r']['total_previo'], 0)
        r = self.client.get(reverse('analisis'), {'dias': 30})
        self.assertEqual(r.context['r']['total_previo'], 0)
        self.assertContains(r, 'Sin período anterior')

    def test_filtros_invalidos_no_rompen(self):
        self.entrar()
        for q in ({'dias': 'x', 'sala': '²'}, {'dias': '-1', 'sala': '9' * 30}, {'sala': '999'}):
            self.assertEqual(self.client.get(reverse('analisis'), q).status_code, 200)

    def test_csv_no_incluye_nombres_ni_tarjetas(self):
        self.entrar()
        bodega = Departamento.objects.get(nombre='Bodega')
        texto = self.client.get(reverse('analisis_csv'), {'dias': 90, 'sala': bodega.pk}).content.decode('utf-8-sig')
        self.assertEqual(len(texto.splitlines()) - 1, EventoAcceso.objects.filter(zona=bodega, tipo='INTENTO').count())
        for secreto in ('Diego', 'DE0006F6', 'clinica.example'):
            self.assertNotIn(secreto, texto)

    def test_un_trabajador_no_ve_el_analisis(self):
        self.entrar('dra.leiva')
        for nombre in ('analisis', 'analisis_csv'):
            self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)
