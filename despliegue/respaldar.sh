#!/bin/bash
# Guarda la base en /respaldos/clinica-dia-NN.sql.gz. Cada archivo se renueva al mes siguiente,
# así siempre queda cerca de un mes de respaldos sin que el disco se llene.
set -euo pipefail
umask 077
destino="/respaldos/clinica-dia-$(date +%d).sql.gz"
export MYSQL_PWD="$DB_PASSWORD"
# Primero en un archivo aparte: un respaldo cortado a la mitad nunca reemplaza a uno bueno.
mysqldump -h "$DB_HOST" -u clinica --single-transaction --no-tablespaces --set-gtid-purged=OFF "$DB_NAME" \
    | gzip > /respaldos/parcial
# mysqldump escribe esta línea solo si llegó al final.
gzip -dc /respaldos/parcial | tail -n 1 | grep 'Dump completed' > /dev/null
mv /respaldos/parcial "$destino"
touch /respaldos/ultimo
echo "Respaldo listo: $destino"
