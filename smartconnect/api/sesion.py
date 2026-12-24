"""Sesión de la app web.

El token de acceso dura una hora y queda solo en memoria. El de renovación va en una cookie
HttpOnly: aunque una página tuviera código malicioso, no podría leerlo ni llevárselo.
"""
from django.conf import settings
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken

COOKIE = 'sc_refresco'
RUTA = '/api/auth/app/'


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def entrar(request):
    datos = TokenObtainPairSerializer(data=request.data, context={'request': request})
    try:
        datos.is_valid(raise_exception=True)
    except AuthenticationFailed:
        return Response({'detail': 'Correo o clave incorrectos.'}, status=401)
    respuesta = Response({'access': datos.validated_data['access']})
    respuesta.set_cookie(
        COOKIE, datos.validated_data['refresh'], path=RUTA, httponly=True, samesite='Strict',
        secure=not settings.DEBUG, max_age=settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'])
    return respuesta


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def renovar(request):
    """Sin sesión responde `null`, no un error: es lo normal la primera vez que se abre la app."""
    try:
        access = str(RefreshToken(request.COOKIES[COOKIE]).access_token)
    except (KeyError, TokenError):
        access = None
    return Response({'access': access})


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def salir(request):
    respuesta = Response(status=204)
    respuesta.delete_cookie(COOKIE, path=RUTA, samesite='Strict')
    return respuesta
