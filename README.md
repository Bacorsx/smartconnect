# SmartConnect

[![Pruebas](https://github.com/Bacorsx/smartconnect/actions/workflows/pruebas.yml/badge.svg)](https://github.com/Bacorsx/smartconnect/actions/workflows/pruebas.yml)

Gestión y control de acceso para una clínica dental **ficticia**: puertas con tarjeta RFID, turnos, pacientes, citas y estacionamiento. Cada lector consulta una API que decide si la persona puede entrar, según la sala, su permiso y su turno. Todo intento queda registrado con su motivo.

Hecho con Django 5, Django REST Framework, JWT, MySQL (o SQLite para probar), Bootstrap 5 y una app web instalable en React.

> Las personas, tarjetas y horarios incluidos son inventados. De los pacientes se guardan solo contacto y citas, nunca información clínica.

## Cómo se decide un acceso

| Forma de abrir | Regla | Ejemplo |
|---|---|---|
| Público en horario | Entra cualquier tarjeta registrada entre la apertura y el cierre | Estacionamiento de clientes |
| Abierta con encargado | Abre cuando llega el encargado y cierra cuando se retira | Recepción, box, oficina |
| Solo autorizados | Exige permiso para esa sala y turno vigente | Bodega, rayos X, residuos clínicos |

- El encargado **no puede retirarse** sin traspasar la sala o confirmar que quedó vacía.
- Si olvida marcar, la entrada se cierra al terminar su turno y el panel muestra una alerta.
- El aseo entra a los boxes solo cuando no hay encargado.
- Una visita técnica puede recibir un permiso temporal con fecha de término.
- La app y la tarjeta usan las mismas reglas: solo cambia cómo se identifica la persona.
- El control es solo para entrar. En una instalación real, la salida nunca debe depender del sistema.

Las reglas están en un solo lugar: [`accesos/servicios.py`](smartconnect/accesos/servicios.py), función `decidir`.

## Pacientes, citas y estacionamiento

1. Recepción agenda la cita. El sistema comprueba el turno del profesional, su permiso en el box y que nadie más use esa hora.
2. La cita genera un código que abre el estacionamiento de clientes y la recepción, desde 45 minutos antes. En recepción también marca la llegada.
3. El código **nunca** abre boxes, rayos X ni salas del personal: el paciente entra acompañado.
4. La atención comienza solo si el box tiene encargado, y nadie puede marcar vacío un box con un paciente en atención.

La agenda del día se muestra por box, con la hora actual, la sala de espera y las **horas libres**. Una hora aparece libre solo si el box está desocupado y algún profesional que puede usarlo tiene turno y no atiende en otro lugar. Al elegirla, el formulario se abre con el box y el horario listos. Un box es una sala marcada como "atiende pacientes".

El estacionamiento cuenta sus cupos con un lector de entrada y otro de salida. Salir siempre se permite; si no se sabe quién sale, se libera el cupo más antiguo y se marca como estimado. Recepción puede corregirlo en el menú **Estacionamiento**.

Privacidad: cada profesional ve solo sus citas, sin teléfonos ni códigos. Al eliminar un paciente se borran sus datos y sus citas quedan sin nombre.

## Probarlo sin instalar MySQL

Usa Python 3.12: las versiones fijadas en `requirements.txt` no se instalan en 3.13 o posterior. En PowerShell, dentro de la carpeta del repositorio:

```powershell
py -3.12 -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
cd smartconnect
```

Crea `smartconnect/.env` (no se sube a GitHub):

```ini
SECRET_KEY=escribe-aqui-un-texto-largo-y-aleatorio
DEBUG=True
DB_ENGINE=sqlite
```

Prepara la base y carga la clínica de ejemplo:

```powershell
python manage.py migrate
python manage.py seed_smartconnect
python manage.py changepassword administracion@clinica.example
python manage.py runserver
```

Abre http://127.0.0.1:8000 e ingresa con ese correo y la clave que elegiste.

Los turnos se crean para 7 días desde hoy. Vuelve a ejecutar `seed_smartconnect` para agregar los siguientes; no duplica datos.

### Con MySQL

Quita `DB_ENGINE` y agrega `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` y `DB_PORT`.

### Si ya tenías datos de una versión anterior

`migrate` conserva tus registros, pero todas las salas quedan como **Solo autorizados**. Nadie entra hasta que crees permisos y turnos. El antiguo `/api/login/` se eliminó; usa `/api/auth/login/`.

## Publicarlo en un servidor

Necesitas un servidor Linux con Docker y un dominio que apunte a él. Todo parte con dos comandos:

```bash
sh despliegue/crear_env.sh clinica.example.cl   # crea .env con claves al azar, sin mostrarlas
docker compose up -d --build --wait
```

| Contenedor | Qué hace |
|---|---|
| `web` | Única entrada desde internet. Obtiene y renueva solo el certificado HTTPS |
| `app` | Aplica las migraciones y atiende la web, la API y la app |
| `db` | MySQL 8.0, sin acceso desde internet |
| `respaldo` | Copia la base cada 6 horas y conserva cerca de un mes |

Crea la primera cuenta de administración y revisa el sitio desde afuera:

```bash
docker compose exec app python manage.py createsuperuser
sh despliegue/comprobar.sh clinica.example.cl
```

Para ensayarlo en tu computador usa `localhost` como dominio. El navegador advertirá que el certificado es propio; es lo esperado.

**Errores:** `docker compose logs app`. **Estado:** `docker compose ps`; un contenedor en `unhealthy` necesita atención, y `respaldo` pasa a ese estado si lleva más de un día sin una copia correcta.

### Recuperar un respaldo

```bash
docker compose exec respaldo ls -l /respaldos
docker compose exec respaldo bash /scripts/restaurar.sh clinica-dia-15.sql.gz
```

El respaldo se carga en una base **nueva** y el comando muestra una línea `DB_NAME=...`. Déjala en `.env` y ejecuta `docker compose up -d`. La base anterior queda intacta, por si hay que volver.

Los respaldos quedan en el mismo servidor: copia algunos a otro lugar, porque si se pierde el servidor también se pierden. Contienen datos de pacientes, así que guárdalos cifrados.

## Datos simulados y análisis

```powershell
python manage.py simular_accesos
```

Tarda cerca de un minuto. Crea 90 días ficticios, con unos 9.000 accesos y 1.200 citas, más las citas de la próxima semana. Cada acción pasa por las mismas reglas que usa el sistema real. Con la misma `--semilla` y el mismo día se repiten los datos, salvo los códigos de las citas. Al ejecutarlo de nuevo, reemplaza solo los datos simulados.

El menú **Análisis** muestra:

- uso de cada sala por hora;
- intentos por día y motivos de rechazo;
- situaciones por revisar: rechazos seguidos, intentos con la clínica cerrada, uso mayor al habitual y retiros sin marcar;
- atención: inasistencia, espera por hora y tiempo de turno dedicado a atender;
- descarga CSV, con número de persona en vez de nombre o tarjeta.

El simulador siembra situaciones conocidas y luego informa cuántas se detectan. También aparecen algunas alertas no sembradas, por variación normal. Eso comprueba que las reglas funcionan, **no** que los umbrales sirvan en una clínica real: habría que ajustarlos con datos reales. Del mismo modo, la inasistencia y las esperas son supuestos escritos en el simulador, no hallazgos. Los umbrales están al comienzo de [`accesos/analisis.py`](smartconnect/accesos/analisis.py).

## App web instalable

Está en `/app/` y usa la misma API. Se abre en el navegador y se puede instalar en el teléfono.

| Quién | Cómo entra | Qué puede hacer |
|---|---|---|
| Paciente | Con el código de su cita, sin cuenta | Ver, confirmar o cancelar su cita, ver cupos y abrir estacionamiento y recepción |
| Personal | Correo y clave | Ver su turno y sus citas, tomar o traspasar salas y abrir sus puertas |
| Recepción y administración | Correo y clave | Además, ver todas las citas del día, el estado de las salas y las alertas |

- **No abre a distancia por error.** Para abrir, alguien debe presionar el botón de la puerta hasta 30 segundos antes. Eso prueba que hay alguien en la puerta, no quién es.
- **La sesión está protegida.** El token de renovación va en una cookie que JavaScript no puede leer; el de acceso queda solo en memoria.
- **Los códigos no se pueden adivinar probando.** Tras 10 errores desde una misma dirección, se bloquean 15 minutos.
- **Sin conexión** muestra la última cita guardada y su código, pero no abre puertas ni guarda datos del personal.

La versión compilada está incluida en `smartconnect/static/app`, así que no necesitas Node para usarla. Para modificarla:

```powershell
cd appweb
npm install
npm run dev      # desarrollo en http://localhost:5173/app/, con Django en el puerto 8000
npm run build    # actualiza la versión que sirve Django
```

Instalarla en un teléfono exige publicar el sitio con HTTPS; en el mismo computador basta `127.0.0.1`. Detrás de un proxy, define `NUM_PROXIES` con la cantidad de proxies de confianza para que el bloqueo de códigos reconozca a cada visitante.

## Equipos de las puertas

La API decide y ordena; el equipo ejecuta y confirma.

1. La persona acerca su tarjeta o pide abrir desde la app con su sesión.
2. La API aplica las reglas y crea una orden **para esa puerta**.
3. El equipo pregunta cada segundo si tiene órdenes. Con tarjeta, la orden llega en la misma respuesta.
4. Abre y confirma si funcionó. El sensor informa además si la puerta está abierta o cerrada.

| Problema | Qué hace el sistema |
|---|---|
| El equipo se reinicia o vuelve la red | La orden se entrega una sola vez y vence en 10 segundos: no abre por un permiso antiguo |
| El motor falla o la orden vence | El cupo de estacionamiento vuelve a como estaba |
| El equipo no confirma | Queda como "no confirmó" y se avisa; no se supone que abrió |
| La puerta se abre sin orden ni botón de salida | Alerta de puerta forzada |
| Queda abierta más de 60 segundos, o el equipo se desconecta más de 30 | Alerta |
| No hay conexión | No se abre desde afuera; el botón interior sigue funcionando |

El menú **Configurar, Equipos** muestra el estado de cada puerta y las alertas por revisar. Un administrador puede abrir desde ahí y queda registrado. El código está en [`accesos/equipos.py`](smartconnect/accesos/equipos.py).

### Probar sin una placa

La placa simulada usa la API igual que lo haría una real, sin acceso a la base. Con el servidor funcionando, abre otra consola:

```powershell
python manage.py crear_lector "Puerta box 1" "Box 1" --con-cierre
python simulador/placa.py
```

Pega la credencial y escribe, por ejemplo, `tarjeta DE0003C3`, `timbre` (para abrir con la app), `boton`, `forzar`, `trabar` o `red`. El resultado aparece en la pantalla **Equipos**.

## Simular solo un lector

Cada lector tiene su propia clave y pertenece a una sala. La base guarda solo su hash.

```powershell
python manage.py crear_lector "Puerta box 1" "Box 1"
python manage.py crear_lector "Salida clientes" "Estacionamiento clientes" --salida
```

Copia la credencial que aparece y envía una lectura:

```powershell
$lector = Read-Host "Credencial del lector"
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/acceso/ -Headers @{ Authorization = "Lector $lector" } -ContentType "application/json" -Body '{"uid":"DE0003C3"}'
```

Para una cita, envía `{"codigo":"..."}` en vez de `uid`. Un lector de salida acepta también `{}`.

Responde 200 si puede entrar y 403 si no, siempre con el motivo. Si el lector pierde su clave, ejecuta otra vez `crear_lector` con el mismo nombre: la anterior deja de servir.

## Perfiles

| Perfil | Puede |
|---|---|
| ADMIN | Administrar salas, personas, tarjetas, permisos y turnos; marcar cualquier retiro |
| OPERADOR | Gestionar pacientes, citas y estacionamiento; consultar lo demás, salvo la lista de personas |
| TRABAJADOR | Ver, tomar y traspasar las salas que puede tener a cargo; atender sus propias citas |

Tras 5 claves erradas, la cuenta se bloquea 15 minutos.

## API

Ingreso: `POST /api/auth/login/` con `email` y `password`. Luego, cabecera `Authorization: Bearer <token>`.

| Ruta | Métodos | Uso |
|---|---|---|
| `/api/acceso/` | POST | Lectura de tarjeta, solo con clave de lector |
| `/api/zonas/` | GET, POST, PUT, PATCH, DELETE | Salas |
| `/api/zonas/estado/` | GET | Estado actual de cada sala |
| `/api/zonas/{id}/tomar_encargo/` | POST | Quedar a cargo |
| `/api/zonas/{id}/retirar_encargo/` | POST | `traspasar_a` o `sala_vacia` |
| `/api/sensores/`, `/api/permisos/`, `/api/turnos/` | GET, POST, PUT, PATCH, DELETE | Tarjetas, permisos y turnos |
| `/api/encargos/` | GET | Historial de encargados |
| `/api/eventos/` | GET | Historial; filtros `resultado`, `motivo`, `zona`, `desde`, `hasta` |
| `/api/pacientes/` | GET, POST, PUT, PATCH | Datos de contacto |
| `/api/citas/` | GET, POST, PUT, PATCH | Citas; filtro `dia` |
| `/api/citas/{id}/estado/` | POST | Confirmar, marcar llegada, atender, cancelar |
| `/api/estacionamiento/` | GET | Cupos ocupados y libres |
| `/api/equipos/` | GET | Conexión y puerta de cada equipo |
| `/api/equipos/{id}/abrir/` | POST | Pedir abrir una puerta; `manual` solo para ADMIN |
| `/api/ordenes/{id}/` | GET | Resultado de una apertura |
| `/api/app/inicio/`, `/api/app/puertas/` | GET | Pantallas del personal en la app |
| `/api/mi-cita/`, `/abrir/`, `/orden/` | POST | Paciente, con el código de su cita |
| `/api/auth/app/login/`, `/refresh/`, `/logout/` | POST | Sesión de la app |
| `/api/equipo/latido/` | POST | Aviso periódico del equipo, con clave de lector |
| `/api/equipo/ordenes/{id}/` | POST | Confirmación del equipo: `abrio` |

## Pruebas

```powershell
python manage.py test
```

Son 155 y cubren las reglas de acceso, el traspaso, la clave del lector, las órdenes a los equipos, la app, los permisos por perfil, el bloqueo de cuentas, las alertas, la agenda, el estacionamiento, la simulación y las pantallas.

En cada cambio, GitHub las ejecuta con SQLite y con MySQL 8.0, revisa que no falten migraciones y comprueba que la app compilada esté al día. También levanta la instalación completa con Docker, la revisa por HTTPS y recupera la clínica desde un respaldo. La configuración está en [`pruebas.yml`](.github/workflows/pruebas.yml).

Seis pruebas necesitan MySQL y con SQLite se omiten: ponen a 8 personas a actuar en el mismo instante sobre el último cupo, la misma hora o la misma puerta. Encontraron un error real: dos vehículos podían tomar el último cupo, porque la hora se anotaba antes de esperar el turno en la base. Ahora se bloquea la sala primero y se mira la hora después.

## Estructura

```
compose.yaml    instalación con Docker
despliegue/     HTTPS, claves, respaldos y comprobación del sitio
appweb/         código de la app en React
smartconnect/
├── accesos/    reglas, permisos, turnos, encargados, equipos, simulación y análisis
├── agenda/     pacientes, citas e indicadores de atención
├── accounts/   personas, perfiles e ingreso
├── zonas/      salas
├── sensores/   tarjetas e historial
├── simulador/  placa simulada, sin acceso a la base
├── api/        API REST
└── templates/  pantallas web
```

## Pendiente

- Conectar la placa ESP8266 real a esta API (hoy usa un servicio PHP aparte).
- Elegir dónde publicarlo, para instalar la app en teléfonos.
- Sensores de uso de las salas, para comparar el uso real con la agenda.
