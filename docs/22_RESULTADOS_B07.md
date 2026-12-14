# B07 · Primera semana Qt

Base de trabajo `573dfc1b3b3de3e569929ae947cb8422fbd4f989`, commit de integración
del [PR #4](https://github.com/IgnacioGomez30/HorariosHeladeria/pull/4).
El clon limpio del PR original aprobó 120 pruebas. La revisión de B06 corrigió
tres casos y el commit integrado aprobó 123 pruebas.

La semana Qt usa el circuito manual de B06 y el validador B05. El punto de entrada
`heladeria.__main__` conecta Qt, el reloj y el almacén. La vista semanal y los
editores consumen `AgendaSemanal`. El adaptador SQLite construye la presentación
del horario confirmado y entrega errores de persistencia sin rutas ni datos de los
registros. La UI conserva los campos del editor ante errores y permite reintentar.
El primer autoguardado coteja el estado mostrado al abrir el editor y crea el borrador y su primera edición en una sola transacción. El modo real señala las reglas pendientes. Solo el modo demostración incorpora un
perfil sintético.

## Trazabilidad

| Criterio | Evidencia en B07 |
|---|---|
| B07, RF-23, RNF-05 | Alta de persona con ID estable, cuadrícula semanal, navegación por teclado y retorno del foco al salir de un editor. Ayuda de celda con persona, fecha y estado. Suite Qt con `QTest`. |
| RF-05, T02, T05 | Extremos con fecha civil explícita, salida `(+1 día)`, minutos de jornada partida, hora inválida sin pérdida del formulario y presencia que llega desde el día operativo anterior. |
| RF-08, RF-12, T07, T19 | Franco fijo, rotativo y ausencia como estados distintos. Disponibilidad de día civil probada con una regla tipada que rechaza la cola del turno anterior. El informe identifica persona, fecha, franja y regla. |
| RF-13, T17, T29 | Fijación exacta de bloque o de casilla, consulta ante reapertura, petición explícita para quitarla y control temporal en B06. |
| RF-18, RF-24, RF-25, T19, T35, T40 | Borrador y confirmado visibles, previsualización y autorización separadas, guardar, deshacer y rehacer, persistencia al reabrir, edición conservada ante fallo y rechazo de la generación obsoleta. |
| RNF-07, T39 | Rutas, identidades y revisiones separadas por modo. El perfil real desconocido guarda su borrador y bloquea publicación. |
| P10, puerta F2 | Ensayo temprano de arranque Qt nativo, zona IANA, guardado y reapertura. Evidencia por plataforma abajo. |

Ver [pruebas Qt](../tests/integracion/test_b07_qt.py),
[pruebas del adaptador](../tests/integracion/test_b07_agenda.py) y
[pruebas de presentación](../tests/unit/test_b07_semana.py).

## Capturas de Linux

Ventana real PySide6 sobre X11 (`xcb`), pantalla virtual de 1366 × 768, con una
base temporal descartable y personas sintéticas. [Semana confirmada](evidencia-b07/semana-confirmada.png)
· [Editor de jornada partida y nocturna](evidencia-b07/editor-jornada.png)
· [Revisión con un pendiente localizado](evidencia-b07/revision-pendiente.png).

## Ejecución

| Plataforma | Evidencia |
|---|---|
| Linux x86_64 | 140 aprobadas, 0 fallidas, 0 omitidas en Qt nativo `xcb` sobre X11 virtual. Repetición con 140 aprobadas en Qt `offscreen` en un espacio de red aislado, con solo loopback y sin ruta de salida. |
| Windows | 140 aprobadas, 0 fallidas, 0 omitidas en la [ejecución de Actions de 6e64a6c](https://github.com/IgnacioGomez30/HorariosHeladeria/actions/runs/49184595510), con Qt nativo en Windows Server 2025 AMD64, build 26100. |

Entorno Linux x86_64 con CPython 3.12.14, SQLite 3.53.1, tzdata IANA 2026b
y uv 0.13.9. Se fijan PySide6 Essentials 6.11.1 y su dependencia Shiboken6 6.11.1. Los widgets
y QTest están en Essentials. El dominio y la validación siguen sin depender de Qt.
La ejecución se comprueba con `uv run --offline --locked python -m pytest -q`
después de sincronizar la instalación. En Windows, el workflow usa el plugin
nativo `windows` y ejecuta el arranque, la confirmación y la reapertura en dos
procesos sobre una ruta sintética con espacios y tildes. El caso verifica 360 min
para un turno de 19:00 a 01:00 en Mendoza. El ejecutor Windows conservó su red
disponible. La ausencia de salida de red se probó por separado en Linux.

La auditoría de B07 agregó regresiones para el arranque de un editor desde una
revisión que cambió antes del guardado, el rollback de la primera edición fallida
y el regreso a la casilla operativa cuando el conflicto aparece en la madrugada
civil siguiente. El recorrido comprueba también Tab, flechas, Enter, Escape y
cancelación de un alcance ya validado antes de confirmar.

Los criterios técnicos de F2 están verificados. La integración de B07 queda
pendiente en el [PR #5](https://github.com/IgnacioGomez30/HorariosHeladeria/pull/5).

Narrador, escalado en la PC del encargado, instalador y prueba con el responsable
corresponden a verificaciones posteriores. El modo real queda pendiente de las
fuentes de configuración, el contexto y el régimen laboral del local registrados en
[cuestiones abiertas](14_OPEN_QUESTIONS.md).
