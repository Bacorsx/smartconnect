from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from .models import Lector


class LectorAuthentication(BaseAuthentication):
    """Cabecera esperada: `Authorization: Lector <id>.<clave>`."""

    def authenticate(self, request):
        partes = get_authorization_header(request).decode('latin-1').split()
        if not partes or partes[0].lower() != 'lector':
            return None
        lector_id, _, clave = partes[1].partition('.') if len(partes) == 2 else ('', '', '')
        lector = None
        if lector_id.isascii() and lector_id.isdigit() and len(lector_id) < 19:
            lector = Lector.objects.select_related('zona').filter(pk=lector_id, activo=True).first()
        if lector is None or not lector.clave_valida(clave):
            raise AuthenticationFailed('Lector no autorizado.')
        Lector.objects.filter(pk=lector.pk).update(ultimo_contacto=timezone.now())
        return (None, lector)

    def authenticate_header(self, request):
        return 'Lector'


class EsLector(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, Lector)
