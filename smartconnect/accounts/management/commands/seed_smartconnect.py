import os
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accesos.models import PermisoZona, Turno
from accounts.models import UserPerfil, UserPerfilAsignacion, UsuarioApp
from sensores.models import Sensor
from zonas.models import Departamento

Modo = Departamento.Modo
DIAS_CON_TURNO = 7

# nombre: (modo, opciones)
SALAS = {
    'Estacionamiento clientes': (Modo.PUBLICO, {'hora_apertura': time(8), 'hora_cierre': time(20), 'cupos': 3}),
    'Estacionamiento personal': (Modo.AUTORIZADOS, {'minutos_anticipo': 30, 'cupos': 8}),
    'Recepción y espera': (Modo.ENCARGADO, {'libre_con_encargado': True}),
    'Box 1': (Modo.ENCARGADO, {'atiende_pacientes': True}),
    'Box 2': (Modo.ENCARGADO, {'atiende_pacientes': True}),
    'Box 3': (Modo.ENCARGADO, {'atiende_pacientes': True}),
    'Box 4': (Modo.ENCARGADO, {'atiende_pacientes': True}),
    'Sala de rayos X': (Modo.AUTORIZADOS, {}),
    'Esterilización': (Modo.AUTORIZADOS, {}),
    'Bodega': (Modo.AUTORIZADOS, {}),
    'Residuos clínicos': (Modo.AUTORIZADOS, {}),
    'Oficina': (Modo.ENCARGADO, {}),
    'Comedor': (Modo.AUTORIZADOS, {}),
}
BOXES = ['Box 1', 'Box 2', 'Box 3', 'Box 4']
COMUNES = ['Estacionamiento personal', 'Comedor', 'Recepción y espera']

# correo: (nombre, perfil, uid, inicio, fin, salas a cargo, salas permitidas)
PERSONAS = {
    'administracion': ('Marta Rivas', 'ADMIN', 'DE0001A1', 8, 18, ['Oficina'], ['Bodega', 'Residuos clínicos']),
    'recepcion': ('Paula Soto', 'OPERADOR', 'DE0002B2', 8, 20, ['Recepción y espera'], ['Oficina']),
    'dra.leiva': ('Carla Leiva', 'TRABAJADOR', 'DE0003C3', 9, 14, ['Box 1'], ['Sala de rayos X']),
    'dr.munoz': ('Andrés Muñoz', 'TRABAJADOR', 'DE0004D4', 9, 18, ['Box 2', 'Box 1'], ['Sala de rayos X']),
    'dra.pinto': ('Elena Pinto', 'TRABAJADOR', 'DE0005E5', 14, 19, ['Box 3', 'Box 1'], ['Sala de rayos X']),
    'asistente': ('Diego Araya', 'TRABAJADOR', 'DE0006F6', 9, 18, [], BOXES + ['Esterilización', 'Bodega']),
}
ASEO = ('aseo', 'Rosa Fuentes', 'DE0007A7', 18, 21)


class Command(BaseCommand):
    help = (
        'Carga una clínica FICTICIA: salas, personas, tarjetas, permisos y turnos de una semana. '
        'Puede ejecutarse varias veces sin duplicar. Las cuentas nuevas usan la clave de la '
        'variable de entorno SEED_PASSWORD; sin ella, quedan sin clave.'
    )

    @transaction.atomic
    def handle(self, *args, **opciones):
        self.clave = os.getenv('SEED_PASSWORD')
        self.salas = {
            nombre: Departamento.objects.get_or_create(nombre=nombre, defaults={'modo': modo, **extra})[0]
            for nombre, (modo, extra) in SALAS.items()
        }
        # Para quienes cargaron la clínica antes de que existieran los cupos.
        for nombre, (_, extra) in SALAS.items():
            if 'cupos' in extra:
                Departamento.objects.filter(nombre=nombre, cupos=None).update(cupos=extra['cupos'])
        for correo, (nombre, perfil, uid, inicio, fin, cargo, permitidas) in PERSONAS.items():
            persona = self._persona(correo, nombre, perfil, uid, inicio, fin)
            for sala in cargo + permitidas + COMUNES:
                self._permiso(persona, sala, puede_encargar=sala in cargo)

        correo, nombre, uid, inicio, fin = ASEO
        aseo = self._persona(correo, nombre, 'TRABAJADOR', uid, inicio, fin)
        for sala in BOXES + ['Oficina']:
            self._permiso(aseo, sala, momento=PermisoZona.Momento.SIN_ENCARGADO)
        for sala in COMUNES + ['Residuos clínicos']:
            self._permiso(aseo, sala)

        self.stdout.write(self.style.SUCCESS(
            f'Clínica ficticia lista: {len(SALAS)} salas y {len(PERSONAS) + 1} personas.'))
        if not self.clave:
            self.stdout.write('Define SEED_PASSWORD o usa "manage.py changepassword <correo>" para poder ingresar.')

    def _persona(self, correo, nombre, perfil, uid, inicio, fin):
        persona, creada = UsuarioApp.objects.get_or_create(
            email=f'{correo}@clinica.example', defaults={'name': nombre, 'is_active': True})
        if creada:
            persona.set_password(self.clave)  # sin clave, Django deja la cuenta sin ingreso posible
            rol, _ = UserPerfil.objects.get_or_create(nombre=perfil)
            persona.active_asignacion = UserPerfilAsignacion.objects.create(user=persona, perfil=rol)
            persona.save()
        Sensor.objects.get_or_create(uid=uid, defaults={
            'alias': f'Tarjeta de {nombre}', 'usuario': persona,
            'departamento': self.salas['Estacionamiento personal'],
        })
        hoy = timezone.localdate()
        for dia in (hoy + timedelta(days=n) for n in range(DIAS_CON_TURNO)):
            desde, hasta = (timezone.make_aware(datetime.combine(dia, time(h))) for h in (inicio, fin))
            if not Turno.objects.filter(usuario=persona, inicio__lt=hasta, fin__gt=desde).exists():
                Turno.objects.create(usuario=persona, inicio=desde, fin=hasta)
        return persona

    def _permiso(self, persona, sala, **opciones):
        PermisoZona.objects.get_or_create(usuario=persona, zona=self.salas[sala], defaults=opciones)
