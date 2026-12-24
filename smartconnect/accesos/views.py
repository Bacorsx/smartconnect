import csv
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DeleteView, ListView, TemplateView, UpdateView

from accounts.mixins import RolRequeridoMixin
from accounts.models import UsuarioApp
from agenda import dia as agenda_dia
from sensores.models import EventoAcceso
from zonas.models import Departamento

from . import analisis, equipos, servicios
from .forms import PermisoForm, RetiroForm, TurnoForm
from .models import Alerta, Estadia, Lector, PermisoZona, Turno

GESTION = [UsuarioApp.ROL_ADMIN, UsuarioApp.ROL_OPERADOR]


class PanelView(RolRequeridoMixin, TemplateView):
    """Gestión ve todo; el resto del personal ve solo las salas que puede tener a cargo."""
    template_name = 'home.html'

    def get_context_data(self, **kwargs):
        ahora = timezone.now()
        gestion = self.request.user.rol in GESTION
        salas = servicios.salas_con_acciones(self.request.user, ahora)
        if not gestion:
            propias = servicios.salas_a_cargo_de(self.request.user)
            salas = [s for s in salas if s['zona'].pk in propias]
        citas = agenda_dia.citas_de(timezone.localdate())
        if not gestion:  # cada quien ve solo a sus propios pacientes
            citas = [c for c in citas if c.profesional_id == self.request.user.pk]
        agenda_dia.resumen_boxes(salas, citas)
        if not gestion:
            return super().get_context_data(boxes=salas, gestion=False, **kwargs)
        hoy = EventoAcceso.objects.filter(fecha_hora__gte=analisis.inicio_dia(timezone.localdate()), tipo='INTENTO')
        return super().get_context_data(
            boxes=[s for s in salas if s['zona'].atiende_pacientes],
            otras=[s for s in salas if not s['zona'].atiende_pacientes],
            espera=agenda_dia.en_espera(citas, ahora),
            en_atencion=sum(c.estado == 'EN_ATENCION' for c in citas),
            por_llegar=sum(c.estado in ('RESERVADA', 'CONFIRMADA') for c in citas),
            gestion=True, hoy=timezone.localdate(),
            alertas=[s for s in salas if s['clase'] == 'alerta'],
            alertas_equipos=equipos.pendientes().count(),
            total=hoy.count(),
            rechazados=hoy.filter(resultado='DENEGADO').count(),
            eventos=EventoAcceso.objects.select_related('usuario', 'zona')[:6],
            **kwargs,
        )


class EventoListView(RolRequeridoMixin, ListView):
    queryset = EventoAcceso.objects.select_related('usuario', 'zona')
    template_name = 'accesos/evento_list.html'
    context_object_name = 'eventos'
    paginate_by = 50
    roles_permitidos = GESTION

    def get_queryset(self):
        eventos = super().get_queryset()
        if self.request.GET.get('ver') == 'rechazados':
            eventos = eventos.filter(resultado='DENEGADO')
        return eventos


class _AnalisisMixin(RolRequeridoMixin):
    roles_permitidos = GESTION
    PERIODOS = [7, 30, 90]

    def filtros(self):
        """Un valor inválido en la dirección vuelve al filtro por defecto."""
        dias, sala = self.request.GET.get('dias', ''), self.request.GET.get('sala', '')
        dias = int(dias) if dias in map(str, self.PERIODOS) else 30
        sala = Departamento.objects.filter(pk=sala).first() if sala.isascii() and sala.isdigit() and len(sala) < 19 else None
        hasta = timezone.localdate()
        return hasta - timedelta(days=dias - 1), hasta, dias, sala


class AnalisisView(_AnalisisMixin, TemplateView):
    template_name = 'accesos/analisis.html'

    def get_context_data(self, **kwargs):
        desde, hasta, dias, sala = self.filtros()
        return super().get_context_data(
            r=analisis.resumen(desde, hasta, sala and sala.pk), reglas=analisis,
            desde=desde, hasta=hasta, periodos=self.PERIODOS, dias_elegidos=dias,
            sala_elegida=sala and sala.pk, salas=Departamento.objects.order_by('nombre'),
            consulta=f'dias={dias}' + (f'&sala={sala.pk}' if sala else ''),
            hay_simulados=EventoAcceso.objects.filter(
                simulado=True, fecha_hora__gte=analisis.inicio_dia(desde)).exists(),
            **kwargs)


class AnalisisCsvView(_AnalisisMixin, View):
    """Datos para analizar fuera del sistema. Sale el número de persona, no su nombre ni su tarjeta."""

    def get(self, request):
        desde, hasta, _, sala = self.filtros()
        eventos = EventoAcceso.objects.filter(tipo='INTENTO', fecha_hora__gte=analisis.inicio_dia(desde))
        if sala:
            eventos = eventos.filter(zona=sala)
        respuesta = HttpResponse(content_type='text/csv; charset=utf-8')
        respuesta['Content-Disposition'] = f'attachment; filename="accesos_{desde}_{hasta}.csv"'
        respuesta.write('\ufeff')  # Excel lo necesita para reconocer las tildes
        salida = csv.writer(respuesta, delimiter=';')
        salida.writerow(['fecha', 'hora', 'sala', 'persona_id', 'resultado', 'motivo', 'simulado'])
        campos = ('fecha_hora', 'zona__nombre', 'usuario_id', 'resultado', 'motivo', 'simulado')
        for f, nombre, persona, resultado, motivo, simulado in eventos.order_by('fecha_hora', 'id').values_list(*campos):
            local = timezone.localtime(f)
            nombre = nombre or ''
            if nombre[:1] in '=+-@':  # evita que Excel ejecute el texto como fórmula
                nombre = f"'{nombre}" if nombre else ''
            salida.writerow([f'{local:%Y-%m-%d}', f'{local:%H:%M:%S}', nombre, persona or '', resultado, motivo,
                             'si' if simulado else 'no'])
        return respuesta


class EstacionamientoView(RolRequeridoMixin, TemplateView):
    template_name = 'accesos/estacionamiento.html'
    roles_permitidos = GESTION

    def get_context_data(self, **kwargs):
        equipos.cerrar_vencidas()
        return super().get_context_data(lugares=servicios.estado_estacionamientos(), **kwargs)


class LiberarCupoView(RolRequeridoMixin, View):
    roles_permitidos = GESTION

    def post(self, request, pk):
        servicios.liberar_cupo(get_object_or_404(Estadia, pk=pk))
        messages.success(request, 'Cupo liberado.')
        return redirect('estacionamiento')


class EquiposView(RolRequeridoMixin, TemplateView):
    """Estado de cada puerta. La página se actualiza sola mientras está abierta."""
    template_name = 'accesos/equipos.html'
    roles_permitidos = GESTION

    def get_context_data(self, **kwargs):
        equipos.cerrar_vencidas()
        alertas = equipos.pendientes()
        return super().get_context_data(
            filas=equipos.estado_equipos(), alertas=alertas[:20], total_alertas=alertas.count(), **kwargs)


class AbrirEquipoView(RolRequeridoMixin, View):
    roles_permitidos = [UsuarioApp.ROL_ADMIN]

    def post(self, request, pk):
        equipo = get_object_or_404(Lector, pk=pk)
        try:
            equipos.solicitar_apertura(equipo, request.user, manual=True)
            messages.success(request, f'Orden enviada a {equipo}. El resultado aparece en la tabla.')
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        return redirect('equipos')


class RevisarAlertaView(RolRequeridoMixin, View):
    roles_permitidos = GESTION

    def post(self, request, pk):
        alerta = get_object_or_404(Alerta, pk=pk)
        if alerta.revisada is None:
            alerta.revisada, alerta.revisada_por = timezone.now(), request.user
            alerta.save(update_fields=['revisada', 'revisada_por'])
        return redirect('equipos')


class TomarEncargoView(RolRequeridoMixin, View):
    def post(self, request, pk):
        zona = get_object_or_404(Departamento, pk=pk)
        try:
            servicios.tomar_encargo(zona, request.user)
            messages.success(request, f'Quedaste a cargo de {zona}.')
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        return redirect('home')


class RetirarEncargoView(RolRequeridoMixin, View):
    def dispatch(self, request, *args, pk, **kwargs):
        self.zona = get_object_or_404(Departamento, pk=pk)
        self.encargo = servicios.encargo_abierto(self.zona, timezone.now())
        if request.user.is_authenticated and self.encargo is None:
            messages.error(request, 'Esta sala no tiene encargado.')
            return redirect('home')
        return super().dispatch(request, *args, **kwargs)

    def _form(self, datos=None):
        return RetiroForm(datos, zona=self.zona, encargado=self.encargo.usuario, ahora=timezone.now())

    def _mostrar(self, form):
        return render(self.request, 'includes/base_form.html', {
            'form': form, 'title': f'Marcar retiro de {self.zona}',
            'intro': 'Antes de retirarte, traspasa la sala o confirma que quedó vacía.',
            'submit_label': 'Marcar retiro', 'cancel_url': reverse_lazy('home'),
        })

    def get(self, request):
        return self._mostrar(self._form())

    def post(self, request):
        form = self._form(request.POST)
        if form.is_valid():
            try:
                nuevo = servicios.retirar_encargo(self.zona, request.user, **form.cleaned_data)
            except ValidationError as e:
                form.add_error(None, e)
            else:
                messages.success(request, f'{self.zona}: ' + (
                    f'ahora está a cargo {nuevo.usuario.name}.' if nuevo else 'cerrada y vacía.'))
                return redirect('home')
        return self._mostrar(form)


class _GestionMixin(RolRequeridoMixin):
    roles_permitidos = [UsuarioApp.ROL_ADMIN]
    template_name = 'includes/base_form.html'
    titulo = ''

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            title=self.titulo, submit_label='Guardar', cancel_url=self.success_url, **kwargs)


class TurnoListView(RolRequeridoMixin, ListView):
    template_name = 'accesos/turno_list.html'
    context_object_name = 'turnos'
    paginate_by = 50
    roles_permitidos = GESTION

    def get_queryset(self):
        # Los terminados no se necesitan para operar el día.
        return Turno.objects.filter(fin__gt=timezone.now()).select_related('usuario').order_by('inicio')


class TurnoCreateView(_GestionMixin, CreateView):
    model, form_class, success_url, titulo = Turno, TurnoForm, reverse_lazy('turno_list'), 'Crear turno'


class TurnoUpdateView(_GestionMixin, UpdateView):
    model, form_class, success_url, titulo = Turno, TurnoForm, reverse_lazy('turno_list'), 'Editar turno'


class TurnoDeleteView(_GestionMixin, DeleteView):
    model, success_url, titulo = Turno, reverse_lazy('turno_list'), 'Eliminar turno'
    template_name = 'includes/base_confirm_delete.html'


class PermisoListView(RolRequeridoMixin, ListView):
    queryset = PermisoZona.objects.select_related('usuario', 'zona')
    template_name = 'accesos/permiso_list.html'
    context_object_name = 'permisos'
    roles_permitidos = GESTION


class PermisoCreateView(_GestionMixin, CreateView):
    model, form_class, success_url, titulo = PermisoZona, PermisoForm, reverse_lazy('permiso_list'), 'Crear permiso'


class PermisoUpdateView(_GestionMixin, UpdateView):
    model, form_class, success_url, titulo = PermisoZona, PermisoForm, reverse_lazy('permiso_list'), 'Editar permiso'


class PermisoDeleteView(_GestionMixin, DeleteView):
    model, success_url, titulo = PermisoZona, reverse_lazy('permiso_list'), 'Eliminar permiso'
    template_name = 'includes/base_confirm_delete.html'
