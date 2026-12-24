from django.test import TestCase

from .forms import UsuarioForm
from .models import UserPerfil, UsuarioApp


class ClaveSegura(TestCase):
    def errores(self, clave):
        perfil = UserPerfil.objects.create(nombre='TRABAJADOR')
        form = UsuarioForm({
            'email': 'laura.vidal@clinica.example', 'name': 'Laura Vidal', 'perfil': perfil.pk,
            'is_active': True, 'password': clave, 'password_confirm': clave})
        return form.errors

    def test_rechaza_una_clave_comun(self):
        self.assertIn('password', self.errores('12345678'))

    def test_rechaza_el_correo_como_clave(self):
        self.assertIn('password', self.errores('laura.vidal'))

    def test_acepta_una_clave_larga(self):
        self.assertEqual(self.errores('mate-lluvia-42-norte'), {})


class PrimeraCuenta(TestCase):
    def test_en_una_instalacion_nueva_puede_administrar(self):
        self.client.force_login(UsuarioApp.objects.create_superuser('jefa@clinica.example', 'Jefa'))
        self.assertEqual(self.client.get('/accounts/usuarios/crear/').status_code, 200)
