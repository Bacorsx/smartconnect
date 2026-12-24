from django.core.management.base import BaseCommand, CommandError

from accesos.models import Lector
from zonas.models import Departamento


class Command(BaseCommand):
    help = 'Crea un lector, o renueva su clave si ya existe. La clave se muestra una sola vez.'

    def add_arguments(self, parser):
        parser.add_argument('nombre')
        parser.add_argument('zona', help='Nombre exacto de la sala')
        parser.add_argument('--salida', action='store_true', help='El lector registra salidas, no entradas')

    def handle(self, *args, nombre, zona, salida, **opciones):
        try:
            sala = Departamento.objects.get(nombre=zona)
        except Departamento.DoesNotExist:
            raise CommandError(f'No existe la sala "{zona}".')
        lector = Lector.objects.filter(nombre=nombre).first() or Lector(nombre=nombre)
        lector.zona = sala
        lector.sentido = Lector.Sentido.SALIDA if salida else Lector.Sentido.ENTRADA
        clave = lector.generar_clave()
        lector.save()
        self.stdout.write('Copia esta credencial en el lector. No se volverá a mostrar:')
        self.stdout.write(f'{lector.pk}.{clave}')
