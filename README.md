# HorariosHeladeria

## Desarrollo de la fase 1

El dominio se encuentra en `src/heladeria/dominio/`. Los ejemplos y pruebas de aceptación usan personas ficticias y fechas explícitas de Mendoza. El [índice de la especificación](docs/00_INDEX.md) enlaza los requisitos y el [plan de pruebas](docs/12_TESTING_STRATEGY.md).

Desde la raíz del repositorio, con CPython 3.12.14 y uv 0.13.9 disponibles, instalar las versiones y artefactos fijados en `uv.lock`:

```sh
uv sync --locked
source .venv/bin/activate
python -m pytest -q
```

En PowerShell, la activación equivalente es `.venv\Scripts\Activate.ps1`. También se puede ejecutar la suite con `uv run --locked python -m pytest -q`. La primera instalación necesita acceso al índice de paquetes o una caché preparada. Una vez instalado, el dominio y las pruebas funcionan sin conexión. La única dependencia de ejecución es la base horaria IANA empaquetada en `tzdata`. Pytest y sus dependencias son de desarrollo.

La demostración de la semana, los resultados por requisito y el entorno verificado están en el [informe de F1](docs/20_RESULTADOS_F1.md).

## Persistencia local · B04

Desde Python, `abrir_base(raiz, modo)` abre un almacén y aplica las migraciones pendientes. La raíz es un directorio de datos del perfil local. Cada modo tiene su propio archivo (`demo/schedule.sqlite` o `real/schedule.sqlite`), identificador de conjunto y carpeta `respaldos/`. El modo se comprueba también dentro del archivo. Solo puede abrirse un escritor por conjunto.

Este ejemplo guarda una ficha sintética, cierra la conexión y la lee desde otra usando el mismo ID:

```python
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from heladeria.dominio.personas import Persona, Rol
from heladeria.infraestructura.base import Modo, abrir_base
from heladeria.infraestructura.repositorios import guardar_persona, persona_por_id

with TemporaryDirectory() as carpeta:
    raiz = Path(carpeta)
    persona = Persona("Demo Alba", Rol.EMPLEADO, date(2027, 2, 1))
    with abrir_base(raiz, Modo.DEMO) as conexion:
        revision = guardar_persona(conexion, persona)
    with abrir_base(raiz, Modo.DEMO) as conexion:
        assert persona_por_id(conexion, persona.id, revision) == persona
```

La versión 1 conserva personas, revisiones de configuración y reglas personales de cupos de franco y metas de minutos. La versión 2 incorpora casillas materializadas y sus bloques con minutos UTC, desfases locales y etiqueta de la persona al guardarlas. Una casilla guardada se consulta por su ID. La versión 3 incorpora los borradores, fijaciones y revisiones confirmadas de B06.

Al actualizar una base existente, el migrador toma la reserva de escritura y guarda una copia previa `.hhbackup` con `manifest.json` y `schedule.sqlite`. Comprueba la integridad de SQLite, las claves foráneas, la identidad del conjunto y el SHA-256 de la imagen empaquetada. Los cambios de esquema y su historial se confirman en una sola transacción. Si la migración falla, se puede reintentar desde el estado anterior y la copia verificada queda en el directorio de ese modo.

Desde la raíz, `uv run --locked python -m pytest -q` ejecuta F1 y B04 juntas. Las pruebas en `tests/integracion/` usan directorios temporales y reproducen una reapertura, una migración desde v1, errores de copia y de SQL y la terminación abrupta del proceso migrador.

## B05 · Validación manual

`heladeria.validacion.validar` recibe las fechas operativas del período (fin exclusivo), las fichas efectivas de las personas, el calendario conservado y las casillas propuestas. Cada propuesta reemplaza la casilla completa de esa persona y fecha. El informe se calcula en memoria y conserva los hallazgos individuales, incluso si coexisten una infracción demostrada y datos pendientes.

Por ejemplo, este martes se propone un franco y se registra una indisponibilidad de día civil completo. La jornada conservada del lunes termina el martes a la 01:00.

```python
from datetime import date, time

from heladeria.dominio.disponibilidad import Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.validacion import Estado, ReglasValidacion, validar
from heladeria.validacion.autorizaciones import Autorizaciones, ReglaFisica

lunes, martes, miercoles = date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)
a = Persona("Demo Alba", Rol.EMPLEADO, lunes, id="A")
bloque = Intervalo(minuto_local(lunes, time(19)), minuto_local(martes, time(1)))
cierre = Casilla(a.id, lunes, EstadoCasilla.TRABAJO, a.jornada(lunes, (bloque,)))
franco = Casilla(a.id, martes, EstadoCasilla.FRANCO_FIJO)
permiso = ReglaFisica.indisponible("permiso-A", Indisponibilidad.dia_completo(a.id, martes))

informe = validar(
    martes, miercoles, personas=(a,), conservadas=(cierre,), propuestas=(franco,),
    reglas=ReglasValidacion(autorizaciones=Autorizaciones(fisicas=(permiso,))),
    vecinos_completos=True,
)
assert informe.estado is Estado.INCUMPLE
assert informe.hallazgos[0].franja == Intervalo(minuto_local(martes, time(0)), bloque.fin)
```

La persona que llama debe aportar todos los bloques que puedan tocar las ventanas físicas, las jornadas vecinas relevantes por persona y las fechas que abarcan las cuotas o los límites. `vecinos_completos=False` indica que la carga física está incompleta. Una regla de descanso requiere evidencia de la jornada contigua, del borde de actividad o de inactividad acreditada durante la ventana necesaria.

`reglas=None` indica que falta identificar las políticas aplicables. En un perfil explícito, las colecciones vacías indican que esa familia no aplica al caso. Se pueden declarar reglas de disponibilidad, patrones autorizados, descanso, límites de minutos, cupos, rachas y cobertura por franja. Las franjas sin demanda deben tener mínimos explícitos de cero. Un objetivo preferente puede generar un aviso con el desvío observado.

El estado del informe es **incumple** si hay una infracción probada, **faltan datos** si hay comprobaciones pendientes y **cumple** cuando se satisfacen todas las reglas obligatorias declaradas. Los intervalos de los hallazgos usan la misma representación semiabierta en minutos UTC que las jornadas. Para mostrar sus extremos en Mendoza se usa `fecha_hora_local`.

La suite se ejecuta con `uv run --locked python -m pytest -q`. Los dos casos de aceptación están en [las pruebas de validación manual](tests/integracion/test_b05_validacion_manual.py).


## B06 · Circuito manual persistente

Con una conexión de `abrir_base`, el caso de uso `Horarios(HorariosSQLite(conexion), resolver)`
ofrece las operaciones del circuito manual. `resolver` recibe la revisión de configuración,
el alcance y el calendario combinado, y entrega las reglas tipadas de B05 y la evidencia
sobre vecinos. Puede consultar las reglas de B04 por la revisión recibida. Una fuente sin
reglas resueltas entrega `reglas=None`. Para una familia que no aplica, se usa su colección
vacía dentro del perfil resuelto. El resolvedor solo lee insumos y se ejecuta dentro de la
transacción de confirmación.

1. `abrir_borrador()` parte del vigente. `autosalvar(id, generacion, *ediciones)`
   guarda un comando atómico. Cada comando puede editar una casilla, fijarla, fijar
   un bloque exacto o quitar explícitamente esas fijaciones. Un lote permite aplicar
   el comando a varias fechas. `deshacer` y `rehacer` operan por comando.
2. `borradores()` enumera los guardados y `recuperar(id)` lee su estado materializado.
   `vigente()` devuelve el ID y calendario publicados. `historico(revision)` consulta
   una revisión anterior. Las presentaciones congeladas y sus orígenes se consultan
   mediante `HorariosSQLite.presentado`.
3. Construir una `SolicitudConfirmacion` con ID de intento, ID de borrador,
   generación y fechas autorizadas con fin exclusivo. `previsualizar` devuelve un
   informe sin publicar. `confirmar` vuelve a validar y devuelve el ID publicado.
   Ante `ConfirmacionRechazada`, su atributo `informe` muestra los hallazgos.
   Repetir la misma solicitud recupera el mismo ID publicado.
4. Si solo cambió la configuración, `revisar_configuracion` actualiza la base de
   reglas del borrador y la confirmación exige otra validación. `evaluar_vigente`
   muestra el impacto de las reglas actuales sin modificar el histórico. Si cambió
   la cabeza del horario, recuperar el borrador y comparar con el vigente antes de
   volver a aplicar ediciones sobre una base nueva.

Si una confirmación cubre parte de un borrador, el resto de sus comandos queda
guardado en un nuevo borrador sobre la cabeza recién publicada. Las reglas y criterios
verificados figuran en el [registro de B06](docs/21_RESULTADOS_B06.md).

## B07 · Primera interfaz Qt

Instalá las dependencias fijadas con `uv sync --locked`. PySide6 Essentials aporta
Qt Widgets. El lock también fija Shiboken y la base IANA. Para arrancar sin
acceso al índice una vez instalado:

```sh
uv run --offline --locked horarios-heladeria
```

La aplicación ofrece **Cargar mi local** y **Ver un ejemplo**. También podés
arrancar directamente con `--real` o `--demo`. La carpeta por defecto es
`QStandardPaths.AppLocalDataLocation`. `--datos RUTA` permite usar otra carpeta
local. Cada espacio usa un archivo separado con su modo verificado al abrirlo.

En la demostración, agregá una persona y elegí una fecha futura. Usá las flechas
en la cuadrícula y Enter o **Editar casilla** para editar. El editor usa fecha
operativa y fechas civiles explícitas para cada extremo. **Guardar** autosalva el
comando del borrador. **Vista** permite recuperar un borrador por fecha de guardado
o volver al vigente. Elegí las fechas inclusivas en **Revisar y confirmar**.
Primero validá y luego confirmá explícitamente el rango seleccionado.

**Demostración** usa un perfil sintético sin restricciones personales y con
demanda cero declarada. En **Datos del local** podés crear personas, consultar
y guardar borradores. La publicación requiere resolver las reglas y el contexto
reales. Los campos pendientes se indican en la revisión del rango.

La guía de verificación y las capturas están en el [informe de B07](docs/22_RESULTADOS_B07.md).
