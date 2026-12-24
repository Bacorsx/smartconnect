#!/bin/sh
# Crea el archivo .env del servidor con claves al azar, sin mostrarlas.
# Uso: sh despliegue/crear_env.sh clinica.example.cl
set -eu
cd "$(dirname "$0")/.."
[ $# -eq 1 ] || { echo "Uso: sh despliegue/crear_env.sh tu-dominio.cl"; exit 1; }
# Cambiar las claves de una base ya creada la dejaría sin acceso.
[ ! -e .env ] || { echo "Ya existe .env: no lo reemplazo."; exit 1; }
azar() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
umask 077
cat > .env <<FIN
DOMINIO=$1
SECRET_KEY=$(azar)
DB_PASSWORD=$(azar)
DB_ROOT_PASSWORD=$(azar)
# Cuando el sitio lleve unos días estable, súbelo a 31536000 (un año).
HSTS_SECONDS=3600
FIN
echo "Listo: .env creado para $1. Guarda una copia en un lugar seguro."
