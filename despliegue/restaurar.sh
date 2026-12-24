#!/bin/bash
# Carga un respaldo en una base NUEVA. La base en uso no se toca: si algo sale mal, sigue ahí.
# Uso: docker compose exec respaldo bash /scripts/restaurar.sh clinica-dia-15.sql.gz
set -euo pipefail
[ $# -eq 1 ] || { echo "Indica cuál de estos respaldos:"; ls -l /respaldos; exit 1; }
archivo="/respaldos/$(basename "$1")"
gzip -dc "$archivo" | tail -n 1 | grep 'Dump completed' > /dev/null || { echo "El respaldo no existe o está incompleto."; exit 1; }
nueva="clinica_$(date +%Y%m%d_%H%M%S)"
export MYSQL_PWD="$DB_ROOT_PASSWORD"
mysql -h "$DB_HOST" -u root -e "CREATE DATABASE $nueva; GRANT ALL ON $nueva.* TO 'clinica'@'%'"
gzip -dc "$archivo" | mysql -h "$DB_HOST" -u root "$nueva"
echo "Respaldo cargado. Para usarlo, deja esta línea en .env y ejecuta: docker compose up -d"
echo "DB_NAME=$nueva"
