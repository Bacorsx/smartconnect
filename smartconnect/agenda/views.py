from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, TemplateView, UpdateView

from accesos.analisis import inicio_dia
from accesos.views import GESTION
from accounts.mixins import RolRequeridoMixin

from . import dia as agenda_dia
from . import indicadores, servicios
from .forms import CitaForm, PacienteForm
from .models import Cita, Paciente

Estado = Cita.Estado
DURACION_HABITUAL = timedelta(minutes=45)


class AgendaView(RolRequeridoMixin, TemplateView):
    """Gestión ve todas las citas del día; cada profesional, solo las suyas."""
    template_name = 'agenda/dia.html'

    def get_context_data(self, **kwargs):
        try:
            dia = parse_date(self.request.GET.get('dia', '')) or timezone.localdate()
            anterior, siguiente = dia - timedelta(days=1), dia + timedelta(days=1)
            inicio_dia(dia), inicio_dia(siguiente)
        except (ValueError, OverflowError):
            return self._con_fecha_invalida(**kwargs)
        gestion, ahora = servicios.es_gestion(self.request.user), timezone.now()
        citas = agenda_dia.citas_de(dia)
        if not gestion:
            citas = [c for c in citas if c.profesional_id == self.request.user.pk]
        espera = agenda_dia.en_espera(citas, ahora)
        for c in citas:
            c.acciones = servicios.acciones(c, self.request.user, ahora)
        return super().get_context_data(
            citas=citas, dia=dia, hoy=timezone.localdate(), ahora=ahora, anterior=anterior, siguiente=siguiente, gestion=gestion,
            cuadro=agenda_dia.cuadro(dia, citas, ahora) if gestion else None, espera=espera,
            lista=not gestion or self.request.GET.get('vista') == 'lista',
            en_atencion=sum(c.estado == Estado.EN_ATENCION for c in citas), **kwargs)

    def _con_fecha_invalida(self, **kwargs):
        self.request.GET = self.request.GET.copy()
        self.request.GET.pop('dia', None)
        return self.get_context_data(**kwargs)


class CitaEstadoView(RolRequeridoMixin, View):
    def post(self, request, pk):
        cita = get_object_or_404(Cita, pk=pk)
        try:
            cita = servicios.cambiar_estado(cita, request.POST.get('estado', ''), request.user)
            messages.success(request, f'{cita.paciente}: {cita.get_estado_display().lower()}.')
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        if request.POST.get('volver') == 'inicio':
            return redirect('home')
        vista = '&vista=lista' if request.POST.get('volver') == 'lista' else ''
        return redirect(f"{reverse('agenda')}?dia={timezone.localdate(cita.inicio)}{vista}")


class CitaDetailView(RolRequeridoMixin, DetailView):
    queryset = Cita.objects.select_related('paciente', 'profesional', 'box')
    template_name = 'agenda/cita.html'
    roles_permitidos = GESTION


class _FormularioMixin(RolRequeridoMixin):
    roles_permitidos = GESTION
    template_name = 'includes/base_form.html'
    titulo = ''

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            title=self.titulo, submit_label='Guardar', cancel_url=self.get_cancel_url(), **kwargs)

    def get_cancel_url(self):
        return self.success_url


class CitaCreateView(_FormularioMixin, CreateView):
    model, form_class, titulo = Cita, CitaForm, 'Agendar cita'

    def get_initial(self):
        # Una hora libre de la agenda llega con el box y el horario ya elegidos.
        datos = {c: self.request.GET.get(c) for c in ('paciente', 'box')}
        try:
            inicio = parse_datetime(self.request.GET.get('inicio', ''))
            if inicio:
                datos.update(inicio=inicio, fin=inicio + DURACION_HABITUAL)
        except (ValueError, OverflowError):
            pass
        return datos

    def get_cancel_url(self):
        return reverse('agenda')

    def form_valid(self, form):
        try:
            self.object = servicios.guardar_cita(form.instance)
        except ValidationError as e:
            form.add_error(None, e.messages)
            return self.form_invalid(form)
        return redirect('cita_detail', pk=self.object.pk)


class CitaUpdateView(CitaCreateView, UpdateView):
    titulo = 'Modificar cita'

    def get_object(self, queryset=None):
        cita = get_object_or_404(Cita, pk=self.kwargs['pk'])
        if not cita.se_puede_editar:
            raise PermissionDenied('Solo se puede modificar una cita que aún no comienza.')
        return cita

    def get_initial(self):
        return {}


class PacienteListView(RolRequeridoMixin, ListView):
    template_name = 'agenda/paciente_list.html'
    context_object_name = 'pacientes'
    paginate_by = 50
    roles_permitidos = GESTION

    def get_queryset(self):
        self.buscar = self.request.GET.get('buscar', '').strip()
        return Paciente.objects.filter(nombre__icontains=self.buscar)

    def get_context_data(self, **kwargs):
        return super().get_context_data(buscar=self.buscar, **kwargs)


class PacienteCreateView(_FormularioMixin, CreateView):
    model, form_class, success_url, titulo = Paciente, PacienteForm, reverse_lazy('paciente_list'), 'Crear paciente'


class PacienteUpdateView(_FormularioMixin, UpdateView):
    model, form_class, success_url, titulo = Paciente, PacienteForm, reverse_lazy('paciente_list'), 'Editar paciente'


class PacienteDeleteView(RolRequeridoMixin, DetailView):
    model = Paciente
    template_name = 'agenda/paciente_eliminar.html'
    roles_permitidos = ['ADMIN']

    def post(self, request, pk):
        try:
            servicios.eliminar_paciente(self.get_object())
            messages.success(request, 'Se eliminaron los datos personales del paciente.')
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        return redirect('paciente_list')


class IndicadoresView(RolRequeridoMixin, TemplateView):
    template_name = 'agenda/indicadores.html'
    roles_permitidos = GESTION
    PERIODOS = [7, 30, 90]

    def get_context_data(self, **kwargs):
        dias = self.request.GET.get('dias')
        dias = int(dias) if dias in map(str, self.PERIODOS) else 30
        hasta = timezone.localdate()
        desde = hasta - timedelta(days=dias - 1)
        return super().get_context_data(
            r=indicadores.resumen(desde, hasta), periodos=self.PERIODOS, dias_elegidos=dias,
            minimo=indicadores.MINIMO_CASOS, **kwargs)
