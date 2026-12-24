from unittest import mock

from django.db import OperationalError
from django.test import TestCase


class Salud(TestCase):
    def test_con_base(self):
        self.assertEqual(self.client.get('/api/health/').status_code, 200)

    def test_sin_base_avisa_y_no_muestra_detalles(self):
        with mock.patch('api.views.connection.cursor', side_effect=OperationalError('detalle interno')):
            with self.assertLogs('api.views', 'ERROR'):
                r = self.client.get('/api/health/')
        self.assertEqual(r.status_code, 503)
        self.assertNotContains(r, 'detalle interno', status_code=503)
