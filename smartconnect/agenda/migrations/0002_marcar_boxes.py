"""Marca como sala de atención a los boxes que ya existían."""
from django.db import migrations
from django.db.models import Q


def marcar(apps, schema_editor):
    Sala = apps.get_model('zonas', 'Departamento')
    con_citas = apps.get_model('agenda', 'Cita').objects.values('box_id')
    Sala.objects.filter(Q(nombre__istartswith='box') | Q(pk__in=con_citas), modo='ENCARGADO').update(atiende_pacientes=True)


class Migration(migrations.Migration):
    dependencies = [('agenda', '0001_agenda_y_cupos'), ('zonas', '0004_atiende_pacientes')]
    operations = [migrations.RunPython(marcar, migrations.RunPython.noop)]
