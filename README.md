# SmartConnect

Control de acceso con tarjetas RFID para una clínica dental **ficticia**. Cada lector consulta una API que decide si la persona puede entrar, según la sala, su permiso y su turno. Todo intento queda registrado con su motivo.

Hecho con Django 5, Django REST Framework, JWT, MySQL (o SQLite para probar) y Bootstrap 5.

> Las personas, tarjetas y horarios incluidos son inventados. El sistema no guarda información clínica.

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

Crea 90 días de accesos ficticios (unos 6.600). Cada lectura pasa por las mismas reglas que usa un lector real, así que los datos son coherentes con los turnos y permisos. Con la misma `--semilla` se repite el resultado. Al ejecutarlo de nuevo, reemplaza solo los datos simulados.

El menú **Análisis** muestra:

- uso de cada sala por hora;
- intentos por día y motivos de rechazo;
- situaciones por revisar: rechazos seguidos, intentos con la clínica cerrada, uso mayor al habitual y retiros sin marcar;
- descarga CSV, con número de persona en vez de nombre o tarjeta.

El simulador siembra situaciones conocidas y luego informa cuántas se detectan. Eso comprueba que las reglas funcionan, **no** que los umbrales sirvan en una clínica real: habría que ajustarlos con datos reales. Están al comienzo de [`accesos/analisis.py`](smartconnect/accesos/analisis.py).

## Simular un lector

Cada lector tiene su propia clave y pertenece a una sala. La base guarda solo su hash.

```powershell
python manage.py crear_lector "Puerta box 1" "Box 1"
```

Copia la credencial que aparece y envía una lectura:

```powershell
$lector = Read-Host "Credencial del lector"
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/acceso/ -Headers @{ Authorization = "Lector $lector" } -ContentType "application/json" -Body '{"uid":"DE0003C3"}'
```

Responde 200 si puede entrar y 403 si no, siempre con el motivo. Si el lector pierde su clave, ejecuta otra vez `crear_lector` con el mismo nombre: la anterior deja de servir.

## Perfiles

| Perfil | Puede |
|---|---|
| ADMIN | Administrar salas, personas, tarjetas, permisos y turnos; marcar cualquier retiro |
| OPERADOR | Consultar todo, salvo la lista de personas, sin modificar |
| TRABAJADOR | Ver, tomar y traspasar las salas que puede tener a cargo |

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
| `/api/barreras/{id}/abrir/` y `/cerrar/` | POST | Barrera manual |

## Pruebas

```powershell
python manage.py test
```

Cubren las reglas de acceso, el traspaso, la clave del lector, los permisos por perfil, el bloqueo de cuentas, las alertas, la simulación y las pantallas.

## Estructura

```
smartconnect/
├── accesos/    reglas, permisos, turnos, encargados, lectores, simulación y análisis
├── accounts/   personas, perfiles e ingreso
├── zonas/      salas
├── sensores/   tarjetas, barrera e historial
├── api/        API REST
└── templates/  pantallas web
```

## Pendiente

- Conectar la placa ESP8266 a esta API (hoy usa un servicio PHP aparte).
- Pacientes, citas y cupos de estacionamiento.
