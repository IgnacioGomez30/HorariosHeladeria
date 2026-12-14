# 05 · Persistencia relacional y revisiones

**Decisión de diseño.** Una base SQLite por conjunto de datos. Datos reales y demostración utilizan archivos y directorios diferentes. El instalador escribe binarios en su propio directorio, la aplicación guarda datos en la carpeta local del perfil Windows (`QStandardPaths.AppLocalDataLocation`). La interfaz trabaja con casos de uso, ajena a nombres de tablas. Una sola instancia con permiso de escritura por base; una segunda apertura enfoca la primera o informa que ya está abierta. La restricción de instancia complementa las transacciones. [Qt · ubicaciones estándar](https://doc.qt.io/qt-6/qstandardpaths.html) · [Python · sqlite3](https://docs.python.org/3/library/sqlite3.html)

## Convenciones de esquema V1

Usar identificadores opacos estables como `TEXT` (UUID para los persistidos), enteros para minutos UTC y revisiones de control, fechas civiles `YYYY-MM-DD` validadas y UTC explícito para las marcas de auditoría. Las vigencias son `[desde,hasta)`, con `NULL` para final abierto. Las fechas del selector UI que se muestran inclusivas se convierten una sola vez al entrar al dominio. Las duraciones, saldos de equidad y cobertura se calculan desde sus datos de origen; no mantener saldos editables.

### Catálogo y entradas

| Relación | Claves y columnas esenciales | Integridad |
|---|---|---|
| `app_state` | Una fila. `dataset_id, mode, config_head_id, schedule_head_id, input_epoch`. Fecha de creación; `schema_migration` lleva versión y fecha de cada migración. | Modo real o demo fijo. Punteros como FK a revisiones existentes; cabeza de horario inicialmente vacía. |
| `person` | `person_id PK`. Identidad persistente referenciada por todas las versiones. | No borrar una identidad utilizada. El nombre no participa en ninguna relación. |
| `config_revision` | `id PK, parent_id FK, created_at, source, import_id?`. | Inmutable. Contiene el conjunto lógico completo de versiones de configuración, incluidas vigencias pasadas y futuras conocidas en esa revisión. |
| `config_item_version` | `id PK, item_id, kind, scope_id?, from_date, until_date?, payload_version, payload_json`. `scope_id` referencia persona cuando la familia es personal; FK real a `person`. | Versión inmutable. El validador tipado por `kind,payload_version` verifica esquema, referencias y semántica. Nunca se evalúan expresiones de código. |
| `config_member` | `(config_revision_id,item_version_id) PK` y FK a ambas tablas. | Cambiar una regla crea nuevas versiones y una nueva membresía. Cerrar una vigencia crea en la nueva revisión la versión recortada y su sucesora; la revisión previa permanece intacta. Rechazar traslape de la misma regla/lugar/atributo y nivel, salvo composición definida. |
| `exception_version` | `id PK, event_id, person_id FK, type, intent, status, op_date?, start_min?, end_min?, private_note?, supersedes_id?, created_at`. | Fechas o intervalo según tipo. Aprobación, cancelación o cambio de fecha crean versión. `exception_head(event_id PK,version_id FK)` da el estado operativo. El permiso de patrón identifica la versión o la definición exacta habilitada. |
| `owner_commitment_version` | `id PK, commitment_id, person_id FK, start_min, end_min, mode, cap_minutes?, allowed_options?, status, supersedes_id?, recorded_at`. Cabeza por compromiso lógico como en las excepciones. | Intervalo positivo. Diferenciar presencia fija exigida y autorización electiva por ventana. Esta última versiona opciones aceptadas y límites acumulados, por ejemplo minutos máximos en la semana y fechas autorizadas; la compilación genera candidatos y cotas exactamente correspondientes. Garantizado exige aprobación expresa. La retirada preserva la versión anterior; una persona ya comprometida y bloqueada no se puede quitar del horario mediante un cambio de etiqueta. |
| `lock_version` | `id PK, lock_id, person_id FK, op_date, scope_kind, frozen_value_json, status, supersedes_id?, created_at`. Cabeza por fijación lógica. | `frozen_value` contiene estado y bloques o bloque exacto normalizado; comparación por valor semántico. Motivo breve de desbloqueo opcional. Diferenciar fijaciones de una exploración local, que viven en el borrador, y fijaciones vigentes de la planificación. |

**Familias de configuración**. El discriminador indica exactamente cómo validar cada contenido. En V1 la lista es cerrada. Una entrada desconocida requiere un lector/migrador compatible. Para búsquedas habituales indexar persona, familia, fechas e ID lógico. Si una familia crece, puede normalizarse sin cambiar el contrato del motor.

| Familia | Contenido mínimo | Validaciones previas a activación |
|---|---|---|
| Ficha y actividad | Nombre visible, rol, intervalos de actividad, etiqueta si es necesaria | Rol y período inequívocos; nunca asignar por coincidencia de nombres. Conservar etiqueta histórica utilizada al publicar. |
| Patrón/autorización | Destinatario, días/condiciones, variantes, bloques con ancla día/hora o apertura/cierre, ventanas y paso si flexible | Inicio/fin positivos al instanciar; límites finitos para buscar; jornada partida consistente. Las referencias a patrones dentro de una configuración deben resolver su versión por fecha. |
| Disponibilidad | Repetición local por día o intervalos explícitos, autorización para trabajar fuera de apertura | Intersección con fechas de actividad y excepciones físicas. |
| Calendario del local y feriado | Día semanal, selección especial o fecha; abierto/cerrado, apertura/cierre, fecha del feriado y su tipo | Permitida una sola resolución compatible por atributo; detectar víspera que también sea feriado. |
| Cobertura | Selector de fechas, franjas ancladas, mínimo e ideal por colectivo, elegibilidad y condiciones de apertura/cierre | Enteros no negativos; ideal ≥ su mínimo comparable. Indicar cómo se cuentan empleados y propietarios. |
| Jornada, descanso y francos | Límites, objetivos, duro/flexible, ventana/base temporal, separación, cuotas fijas y rotativas, política para semanas parciales | Unidades explícitas, mínimos ≤ máximos, criterio de cambios por ciclo. Origen y estado de revisión de la regla obligatoria. |
| Equidad e historial de arranque | Políticas versionadas de cohorte, elegibilidad, fines de semana, objetivo y ventana; contexto inicial de arranque con alcance y procedencia | Un dato observado o declarado debe tener período cubierto. No sustituir con ceros fechas desconocidas. El historial individual de arranque no forma parte de una exportación reutilizable de ajustes. |

### Horarios y auditoría

| Relación | Claves y columnas esenciales | Integridad |
|---|---|---|
| `input_snapshot` | `id PK, config_revision_id FK, base_schedule_id?, input_epoch, contract_version, tzdb_version, snapshot_bytes, digest`. | Instantánea del problema compilado y de los insumos necesarios para revalidar: IDs de versiones concretas de reglas, excepciones, fijaciones, compromisos, estado/material de fronteras e historial usado. Omitir notas privadas. Guardar la representación canónica y el algoritmo de hash; un hash sin el contenido/referencias recuperables es insuficiente. |
| `optimizer_run` | `id PK, request_id UNIQUE, snapshot_id FK, engine_version, options, status, termination, metadata`. | Solo metadatos necesarios para explicar objetivos, tiempo y solución. Si la app se cierra durante la ejecución, el arranque la trata como interrumpida; se conserva el confirmado anterior. |
| `draft` y `draft_change` | `draft(id PK,base_schedule_id?,snapshot_id?,generation,updated_at)`; cambios tipados (casilla/fijación), secuencia y valor anterior/nuevo, punto de deshacer. | Edición y avance de generación en la misma transacción. Un borrador puede quedar incompleto; guardar errores de entrada de formulario separados de bloques tipados. Una edición tras deshacer descarta la rama de rehacer del borrador. |
| `schedule_revision` | `id PK, parent_id?, snapshot_id FK, run_id?, change_id UNIQUE, created_at, authorized_scope, source`. | Publicación inmutable. `change_id` permite repetir un clic tras error de respuesta y recuperar la misma revisión. En una revisión manual también guardar la instantánea y versión del comprobador. |
| `day_assignment` | `id PK, person_id FK, op_date, state, pattern_version_id?, exception_version_id?, origin, published_display_label, published_role`. | Valor materializado inmutable. Restricción única adicional `(id,person_id,op_date)` para verificar su relación con la casilla. Conservar identificadores o detalles de autorización usados. |
| `work_block` | `(assignment_id,ordinal) PK, start_min,end_min, start_offset_min,end_offset_min`. `assignment_id FK`. | `CHECK(start_min<end_min)`. Minutos UTC reales. Desplazamientos congelados para lectura histórica; la zona y versión IANA están en la instantánea. Los compromisos parcialmente coincidentes se verifican por intersección. |
| `revision_cell` | `(schedule_revision_id,person_id,op_date) PK, assignment_id, origin_revision_id`. | FK compuesta `(assignment_id,person_id,op_date)`; FK a las dos revisiones. Manifiesto de todas las celdas confirmadas conocidas **hasta esta publicación**. Celdas heredadas reutilizan el mismo valor y la revisión en que se confirmaron; las afectadas reciben nueva procedencia. Sin fila significa no publicado. |
| `audit_event` | `id PK, action_id, type, entity_id?, occurred_at, result_code`. | Eventos breves de confirmación, importación, recuperación y cambios de reglas/fijaciones. Las operaciones de negocio y su evento se confirman juntas cuando comparten la misma base. Identificar la revisión restaurada también en el registro local de mantenimiento. |

El manifiesto completo por revisión simplifica lectura y equidad para el tamaño inicial del local. Reutiliza los bloques, que suelen constituir el detalle más costoso. Medir crecimiento con la retención real antes de cambiar a deltas o compactación. Una futura optimización debe reconstruir la misma revisión bajo el mismo ID. Índices mínimos: `revision_cell(schedule_revision_id,op_date,person_id)`, `day_assignment(person_id,op_date)`, `work_block(start_min,end_min)`, referencias de membresía, fechas/estado de excepciones y claves foráneas de búsqueda. Para presencia física, seleccionar la vista de revisión y luego los bloques con intersección; recorrer toda la tabla histórica de bloques contabilizaría versiones repetidas.

## Transacciones y errores recuperables

- Abrir con `PRAGMA foreign_keys=ON` **por conexión antes de iniciar transacciones** y comprobar el resultado. Elegir `journal_mode=DELETE`, `synchronous=FULL` en el archivo local como política inicial para un escritor; fijar espera de bloqueo acotada. Mantener las transacciones de escritura cortas. Evaluar WAL solo si hay un problema medido que lo justifique. No usar un recurso de red ni una carpeta sincronizada como base activa. [SQLite · claves foráneas](https://www.sqlite.org/foreignkeys.html) · [SQLite · PRAGMA](https://www.sqlite.org/pragma.html)
- **Autosave.** Confirmar el comando de edición, su valor y la generación del borrador juntos. La UI muestra «Guardado» solo tras el commit. Al reabrir recuperar la última edición guardada y el confirmado. Si falta espacio o permisos, conservar lo editable en memoria, señalar el fallo y ofrecer reintentar antes de cerrar. No prometer recuperar caracteres que todavía estaban en el editor.
- **Proponer.** Leer una instantánea consistente, cerrar lectura y resolver fuera de SQLite. El token de solicitud incluye identidad de base, generación de sesión, `input_epoch`, cabeza y generación del borrador. Un reloj que avanza puede iniciar un bloque durante el cálculo: volver a contrastar el instante de corte cuando se aplica. Guardar el resultado como borrador requiere un token vigente. La operación de elegir crea una nueva generación del borrador de forma atómica y registra como procedencia el token consumido. La confirmación posterior coteja tanto la generación actual del borrador como la vigencia de las dependencias externas de la búsqueda; nunca exige que el contador del borrador siga teniendo su valor previo a elegir. El borrador es privado de la sesión de edición, y las propuestas ajenas quedan desactualizadas ante cambios.
- **Confirmar.** En una sola transacción de escritura (`BEGIN IMMEDIATE`) comparar cabeza/versión esperadas e idempotencia; revalidar el cambio materializado con los insumos actuales, alcance, apoyos y fronteras. Crear revisión, reutilizar celdas heredadas, insertar asignaciones nuevas, evento y mover la cabeza condicionada al valor anterior. Al fallar cualquier operación, rollback. No cerrar el borrador hasta que el commit se haya completado. Un conflicto por cambio simultáneo presenta diferencias y exige revalidación.
- **Consultar.** Para un histórico leer el manifiesto de esa revisión y la procedencia de cada celda. En equidad leer una sola vez por persona/fecha de la cabeza vigente; nunca sumar tablas de todas las revisiones. Una publicación de otra semana no refecha celdas heredadas ni cambia sus nombres históricos. Un reporte compuesto puede indicar la revisión de consulta y fechas de confirmación originales.
- **Migrar.** Fijar versiones monotónicas de esquema y migradores deterministas para cada salto admitido. Leer versión antes de escribir. Crear y verificar respaldo obligatorio previo. Migrar dentro de una transacción por actualización completa cuando SQLite lo permita; operaciones que exijan salir de transacción se ejecutan en una copia validada siguiendo el circuito de restauración. Verificar estructura, integridad, FK y casos representativos antes de activar. Si el binario es más antiguo que la base, ofrecer salida y apertura con versión compatible, sin intentar downgrade. Cubrir instalación limpia, actualización desde la versión soportada más antigua y corte a mitad de migración. [SQLite · commit y recuperación](https://www.sqlite.org/atomiccommit.html)
- **Recuperar.** Los respaldos y el archivo activo siguen el protocolo de [importación y respaldo](11_IMPORT_EXPORT.md). Después de una restauración, generar una época de sesión nueva antes de aceptar operaciones; cancelar ejecuciones previas y no reutilizar tokens del conjunto reemplazado.

**Verificaciones por capa.** FK/UNIQUE/CHECK protegen identidades y valores locales. El caso de uso y el comprobador independiente protegen invariantes entre filas (bloques de la misma persona en jornadas diferentes, cupos, intersecciones de vigencias, trabajo disponible, cobertura por minuto y ausencia de privados en salidas). Todas las vías de ingreso pasan por el mismo modelo tipado. El validador no consulta las variables internas del solver.

[Índice](00_INDEX.md) · [Dominio](04_DOMAIN_MODEL.md) · [Tiempo](06_TIME_MODEL.md) · [Importación y respaldo](11_IMPORT_EXPORT.md)


### Representación SQLite del circuito manual B06

La migración v3 incorpora la FK de la cabeza del horario y conserva las asignaciones
materializadas de v2 consultables por ID. Una base anterior arranca sin cabeza publicada.
El manifiesto `revision_cell` conserva la procedencia de cada asignación heredada.

`draft_change` guarda comandos ordenados con sus valores tipados. El valor anterior se
obtiene reproduciendo los comandos anteriores sobre la revisión base inmutable. El
cursor marca el último comando activo y la generación aumenta también al deshacer,
rehacer o actualizar la configuración. Todos los cambios de un autoguardado constituyen
un paso de deshacer. Una confirmación parcial conserva las ediciones activas exteriores
en un nuevo borrador. Conserva el orden, los límites de cada comando y los pasos
exteriores disponibles para rehacer.

`revision_lock` guarda las fijaciones efectivas por revisión y referencia el manifiesto.
Un valor congelado corresponde a la casilla completa o a un intervalo exacto dentro de
una jornada. La edición explícita de una fijación futura registra el cambio en el borrador
y en la revisión que lo publica. Quitar una fijación de bloque o casilla tiene el mismo
control temporal que agregarla. El reloj se coteja nuevamente al concluir la validación.

La revisión manual almacena en línea la captura versionada de B05, el hash SHA-256,
la versión de tzdata y las referencias a configuración y cabeza previa. El manifiesto
de la nueva revisión conserva las asignaciones y fijaciones con las que se validó.
`schedule_event` registra la publicación atómica y la clave de intento vincula los
reintentos a la solicitud original. Las capturas del contrato del worker se incorporan en B08.
