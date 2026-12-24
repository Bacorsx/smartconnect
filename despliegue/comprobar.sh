#!/bin/sh
# Revisa desde afuera que un sitio publicado esté sano. No modifica datos.
# Uso: sh despliegue/comprobar.sh clinica.example.cl   (con localhost acepta el certificado propio)
set -eu
sitio="${1:-localhost}"
[ "$sitio" = localhost ] && seguro=-k || seguro=
fallas=0
revisar() { # descripción, texto esperado, texto obtenido
    case "$3" in *"$2"*) echo "bien   $1" ;; *) echo "FALLA  $1"; fallas=$((fallas + 1)) ;; esac
}
pedir() { curl -s --max-time 10 $seguro "$@" || true; }
codigo() { pedir -o /dev/null -w '%{http_code}' "$@"; }

ingreso=$(pedir -i "https://$sitio/accounts/login/")
app=$(pedir "https://$sitio/app/")
js=$(echo "$app" | grep -o '/static/app/assets/[^"]*\.js' | head -n 1)

revisar "HTTP pasa a HTTPS" "https://$sitio" "$(pedir -o /dev/null -w '%{redirect_url}' "http://$sitio/")"
revisar "La API y la base responden" '"ok"' "$(pedir "https://$sitio/api/health/")"
revisar "La página de ingreso carga" 'name="password"' "$ingreso"
revisar "El navegador recordará usar HTTPS" 'max-age' "$(echo "$ingreso" | grep -i '^strict-transport-security')"
revisar "Las cookies solo viajan por HTTPS" 'Secure' "$(echo "$ingreso" | grep -i '^set-cookie')"
revisar "Los estilos cargan" 200 "$(codigo "https://$sitio/static/css/styles.css")"
revisar "La app carga" 200 "$(codigo "https://$sitio${js:-/sin-app}")"
revisar "La app funciona sin conexión" 200 "$(codigo "https://$sitio/app/sw.js")"
revisar "Las claves no están a la vista" 404 "$(codigo "https://$sitio/.env")"
revisar "Los errores no muestran detalles internos" 'no-debug' \
    "$(pedir "https://$sitio/no-existe/" | grep -q 'DEBUG = True' || echo no-debug)"

[ "$fallas" -eq 0 ] && echo "Todo bien." || { echo "Fallas: $fallas"; exit 1; }
