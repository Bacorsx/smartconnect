"""
URL configuration for smartconnect project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from accesos.views import PanelView
from .views import app_web, trabajador_app

urlpatterns = [
    path('admin/', admin.site.urls),

    path('', PanelView.as_view(), name='home'),

    # App web instalable. El archivo sw.js debe servirse desde /app/ para poder controlarla.
    path('app/', app_web, name='app_web'),
    path('app/sw.js', trabajador_app, name='app_sw'),

    path('accounts/', include('accounts.urls')),
    path('zonas/', include('zonas.urls')),
    path('sensores/', include('sensores.urls')),
    path('accesos/', include('accesos.urls')),
    path('agenda/', include('agenda.urls')),

    # 👇 MÁS ESPECÍFICA PRIMERO
    path('api/auth/', include('api.jwt_urls')),

    # 👇 LUEGO EL RESTO DE LA API
    path('api/', include('api.urls')),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

handler404 = "smartconnect.views.custom_404_view"