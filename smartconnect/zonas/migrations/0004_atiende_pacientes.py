from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('zonas', '0003_agenda_y_cupos')]
    operations = [
        migrations.AddField(
            model_name='departamento', name='atiende_pacientes',
            field=models.BooleanField(default=False, help_text='Márcalo en los boxes: aparecerán en la agenda.', verbose_name='atiende pacientes'),
        ),
    ]
