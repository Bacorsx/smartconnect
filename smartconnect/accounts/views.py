from django.contrib import messages
from django.db.models import ProtectedError
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import ListView, CreateView, UpdateView, DeleteView
from django.contrib.auth.views import LoginView, LogoutView

from .models import UsuarioApp
from .forms import UsuarioForm, LoginForm
from .mixins import RolRequeridoMixin


# ========== AUTH ==========

class UserLoginView(LoginView):
    """
    Login usando UsuarioApp como AUTH_USER_MODEL.
    Usa LoginForm (subclase de AuthenticationForm).
    """
    form_class = LoginForm
    template_name = "accounts/login.html"

    def form_valid(self, form):
        messages.success(self.request, "Has iniciado sesión correctamente.")
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, "Correo o contraseña incorrectos. Tras 5 intentos fallidos, la cuenta se bloquea 15 minutos.")
        return super().form_invalid(form)


class UserLogoutView(LogoutView):
    """
    Cierre de sesión simple.
    """
    next_page = reverse_lazy("login")


# ========== CRUD USUARIOS ==========

class UsuarioListView(RolRequeridoMixin, ListView):
    queryset = UsuarioApp.objects.select_related("active_asignacion__perfil").order_by("name")
    template_name = "accounts/usuario_list.html"
    context_object_name = "usuarios"
    roles_permitidos = [UsuarioApp.ROL_ADMIN]


class UsuarioCreateView(RolRequeridoMixin, CreateView):
    model = UsuarioApp
    form_class = UsuarioForm
    template_name = "includes/base_form.html"
    success_url = reverse_lazy("usuario_list")
    roles_permitidos = [UsuarioApp.ROL_ADMIN]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = "Crear usuario"
        ctx["submit_label"] = "Guardar"
        ctx["cancel_url"] = self.success_url
        return ctx

    def form_valid(self, form):
        messages.success(self.request, "Usuario creado correctamente.")
        return super().form_valid(form)


class UsuarioUpdateView(UsuarioCreateView, UpdateView):
    roles_permitidos = [UsuarioApp.ROL_ADMIN]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = "Editar usuario"
        return ctx


class UsuarioDeleteView(RolRequeridoMixin, DeleteView):
    model = UsuarioApp
    template_name = "includes/base_confirm_delete.html"
    success_url = reverse_lazy("usuario_list")
    roles_permitidos = [UsuarioApp.ROL_ADMIN]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["title"] = "Eliminar usuario"
        ctx["cancel_url"] = self.success_url
        return ctx

    # Desde Django 4, DeleteView borra en form_valid y ya no llama a delete().
    def form_valid(self, form):
        try:
            respuesta = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, "Esta persona tiene citas o registros como encargada. Desactívala en vez de eliminarla.")
            return redirect(self.success_url)
        messages.success(self.request, "Usuario eliminado correctamente.")
        return respuesta
