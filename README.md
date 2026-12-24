# SmartConnect

Gestión y control de acceso para una clínica dental **ficticia**: puertas con tarjeta RFID, turnos, pacientes, citas y estacionamiento. Cada lector consulta una API que decide si la persona puede entrar, según la sala, su permiso y su turno. Todo intento queda registrado con su motivo.

Hecho con Django 5, Django REST Framework, JWT, MySQL (o SQLite para probar) y Bootstrap 5.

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
- El control es solo para entrar. En una instalación real, la salida nunca debe depender del sistema.

Las reglas están en un solo lugar: [`accesos/servicios.py`](smartconnect/accesos/servicios.py), función `decidir`.

## Pacientes, citas y estacionamiento

1. Recepción agenda la cita. El sistema comprueba el turno del profesional, su permiso en el box y que nadie más use esa hora.
2. La cita genera un código que abre el estacionamiento de clientes y la recepción, desde 45 minutos antes. En recepción también marca la llegada.
3. El código **nunca** abre boxes, rayos X ni salas del personal: el paciente entra acompañado.
4. La atención comienza solo si el box tiene encargado, y nadie puede marcar vacío un box con un paciente en atención.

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

## Simular un lector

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
| `/api/barreras/{id}/abrir/` y `/cerrar/` | POST | Barrera manual |

## Pruebas

```powershell
python manage.py test
```

Cubren las reglas de acceso, el traspaso, la clave del lector, los permisos por perfil, el bloqueo de cuentas, las alertas, la agenda, el estacionamiento, la simulación y las pantallas.

## Estructura

```
smartconnect/
├── accesos/    reglas, permisos, turnos, encargados, lectores, simulación y análisis
├── agenda/     pacientes, citas e indicadores de atención
├── accounts/   personas, perfiles e ingreso
├── zonas/      salas
├── sensores/   tarjetas, barrera e historial
├── api/        API REST
└── templates/  pantallas web
```

## Pendiente

- Conectar la placa ESP8266 a esta API (hoy usa un servicio PHP aparte).
- Aplicación web instalable para pacientes, profesionales y trabajadores.
