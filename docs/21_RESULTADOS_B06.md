# B06 · Circuito manual persistente

Base verificada en GitHub y en el checkout limpio de pruebas
`ef02b3fed5c225b86ff968c647269afda74d8e1e` ([PR #3](https://github.com/IgnacioGomez30/HorariosHeladeria/pull/3)).
Entorno de Codex Cloud con terminal operativa, Linux x86_64, CPython 3.12.14 y uv 0.13.9.
Se usaron bases temporales y personas sintéticas.

| Comprobación | Resultado |
|---|---|
| `uv run --locked python -m pytest -q` en la base limpia | 100 aprobadas, 0 fallos, 0 omitidas |
| `uv run --locked python -m pytest -q` con B06 | 120 aprobadas, 0 fallos, 0 omitidas |
| Revisión de los cambios con `git diff --check` | Sin errores de espacios en blanco |

## Trazabilidad

| Criterio original | Evidencia de este incremento |
|---|---|
| B06, RF-24 y T19 · Edición y publicación explícita | Guardar una jornada con diez minutos de cobertura faltante, cerrar, reabrir, rechazar con la franja precisa, corregir y confirmar conservando la revisión anterior. |
| B06 y T40 · Deshacer y rehacer | Volver sobre un lote guardado, rehacerlo y editar una rama nueva. Reabrir y comprobar el cursor y el borrador persistidos. |
| RF-13 y RF-20 · Fijaciones y pasado | Fijar una jornada completa o un bloque exacto, reabrir, protegerlo al editar y quitar explícitamente una fijación futura. Comprobar el instante de inicio y la reparación de una jornada partida. |
| RF-14 y T09 · Reglas versionadas | Rechazar el borrador que utiliza insumos obsoletos y comprobar el impacto de una regla nueva sobre el vigente sin cambiar su contenido. Conservar la ficha histórica. |
| RF-17, RF-18 y T05 · Calendario efectivo y alcance | Consultar solo las celdas de la revisión vigente. Conservar el turno entrante de otra fecha, validarlo y publicar solo el rango autorizado. Conservar en borrador las ediciones restantes. |
| RF-25, RNF-03 y T35 · Conflictos y recuperación | Confirmar dos borradores de la misma base, repetir un intento tras reapertura, inyectar un fallo tardío y terminar un proceso después de mover la cabeza y antes del commit. Simular un límite de páginas SQLite durante autoguardado. |
| T22 · Actualización de la persistencia | Migrar v2 a v3 conservando las asignaciones y la revisión de configuración. Comprobar la presencia de la copia previa y las claves foráneas. |

La [suite de integración](../tests/integracion/test_b06_horarios.py) y las
[pruebas unitarias](../tests/unit/test_b06_protecciones.py) cubren el circuito de
aplicación y el adaptador SQLite. Los escenarios compartidos con hitos posteriores
se verificaron en su componente manual: la interfaz Qt y el ensayo Windows
corresponden a B07, las capturas del worker a B08, la equidad a B11, la reparación
automática a B13 y el intercambio a B15–B16. El ejemplo del resolvedor tipado
se prueba con perfiles sintéticos y reglas persistidas de B04.
