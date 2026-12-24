# 1) Compila las dependencias. El compilador no llega a la imagen final.
FROM python:3.12-slim-bookworm AS dependencias
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc pkg-config default-libmysqlclient-dev
COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /paquetes -r requirements.txt

# 2) Imagen que se ejecuta.
FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN --mount=type=tmpfs,target=/var/lib/apt/lists \
    apt-get update && apt-get install -y --no-install-recommends libmariadb3
RUN --mount=from=dependencias,source=/paquetes,target=/paquetes \
    pip install --no-cache-dir --no-index /paquetes/*.whl

WORKDIR /app
COPY smartconnect/ .
# La clave solo permite cargar los ajustes en este paso; no se usa al funcionar.
RUN SECRET_KEY=solo-para-construir DB_ENGINE=sqlite python manage.py collectstatic --noinput

# Si alguien vulnera la aplicación, no queda como administrador del contenedor.
RUN useradd --create-home --uid 1000 clinica && mkdir media && chown clinica media
USER clinica

EXPOSE 8000
# Un proceso con 8 hilos: el bloqueo por códigos errados se cuenta en la memoria del proceso.
# Con más procesos, cada uno llevaría su propia cuenta.
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn smartconnect.wsgi --bind 0.0.0.0:8000 --workers 1 --threads 8 --worker-tmp-dir /dev/shm"]
