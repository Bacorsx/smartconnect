from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db import transaction

MAX_INTENTOS = 5
MINUTOS_BLOQUEO = 15


class BloqueoBackend(ModelBackend):
    """Tras 5 claves erradas bloquea la cuenta 15 minutos. Sirve para la web y para JWT."""

    @transaction.atomic
    def authenticate(self, request, username=None, password=None, **kwargs):
        Usuario = get_user_model()
        email = username or kwargs.get(Usuario.USERNAME_FIELD)
        cuenta = Usuario.objects.select_for_update().filter(email=email).first() if email else None
        if cuenta and cuenta.is_locked():
            return None
        usuario = super().authenticate(request, username=email, password=password)
        if cuenta is None:
            return usuario
        if usuario is None:
            cuenta.failed_login_attempts += 1
            if cuenta.failed_login_attempts >= MAX_INTENTOS:
                cuenta.lock_for_minutes(MINUTOS_BLOQUEO)
            else:
                cuenta.save(update_fields=['failed_login_attempts'])
        elif cuenta.failed_login_attempts or cuenta.locked_until:
            cuenta.failed_login_attempts, cuenta.locked_until = 0, None
            cuenta.save(update_fields=['failed_login_attempts', 'locked_until'])
        return usuario
