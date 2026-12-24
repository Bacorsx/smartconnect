# api/jwt_urls.py
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from rest_framework.permissions import AllowAny
from rest_framework_simplejwt.views import (
    TokenObtainPairView,
    TokenRefreshView,
)

from . import sesion


class LoginView(TokenObtainPairView):
    # Forzamos que este endpoint siempre permita acceso sin autenticación previa
    permission_classes = [AllowAny]


urlpatterns = [
    # IMPORTANTÍSIMO: marcar la vista como csrf_exempt
    path('login/', csrf_exempt(LoginView.as_view()), name='jwt_login'),
    # Para la app web: el token de renovación viaja en una cookie que JavaScript no puede leer.
    path('app/login/', sesion.entrar, name='app_entrar'),
    path('app/refresh/', sesion.renovar, name='app_renovar'),
    path('app/logout/', sesion.salir, name='app_salir'),
    path('refresh/', csrf_exempt(TokenRefreshView.as_view()), name='jwt_refresh'),
]