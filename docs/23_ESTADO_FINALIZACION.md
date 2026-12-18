# Continuidad de la integración V1.0

## Punto de partida y cierre técnico de F2

Base estable `1e38ec955ac36a4ea3569400ff509e6a3171e7c3` de main, PR #5. PR #4 de B06 y #5 de B07 ya integrados. Rama de trabajo `b08-contrato-optimizador` para el conjunto B08–B18. No fusionar esta rama sin revisión y autorización. No hay datos del local incorporados.

- Linux, clon limpio, suite completa sin red en el padre de la integración de B07 y luego en el commit integrado, 140 aprobadas en cada ejecución. Repetición sobre la base mediante `uv run --locked python -m pytest -q`, 140 aprobadas.
- [Windows Server 2025, ejecución de B07](https://github.com/IgnacioGomez30/HorariosHeladeria/actions/runs/49184772669/job/151305736045), cabeza `4fc7e77`, 140 aprobadas. Python 3.12.14, uv 0.13.9, SQLite 3.53.1, tzdata 2026b, Qt/PySide6 6.11.1 con plataforma windows.
- B01–B07 cubren los fundamentos y el recorrido manual documentado en los informes de F1, B04–B07. El ensayo automatizado de B07 satisface la puerta técnica temprana de F2. No acredita Narrador, escala física, aceptación del encargado ni condiciones de trabajo reales.

## Incremento de dependencias

Para B08 se agrega jsonschema 4.26.0 (MIT) para Draft 2020-12 local. B09 usa OR-Tools 9.15.6755 (Apache 2.0) en el motor. Para B17 se separa PyInstaller 6.22.3 (GPL con excepción de distribución) en el grupo distribucion. Se conservan Python 3.12, tzdata y PySide6. La versión técnica del paquete 1.0.0 identifica la compilación candidata, sin implicar aprobación operativa. Entorno resuelto con uv lock y sincronizado con uv sync --locked.

Pendientes al abrir la rama, B08–B18. Próximo control, ejecutar los vectores de contrato 1.0, rechazo de entradas y salidas inválidas y verificación independiente antes de aceptar resultados. P01–P12 y el piloto real requieren evidencia del local.

## B08 · frontera del motor

`uv run --locked python -m pytest -q tests/unit/test_b08*` dio 44 aprobadas (solicitud y respuesta). El digest cubre los bytes originales, incluidos los ejemplos formateados. Se revisan correlación, capacidades, combinaciones de estado, niveles, referencias, métricas y diferencias materiales. La política de 08 se calcula sobre selecciones sin importar el solver. La proyección de reglas, el proceso y la aplicación transaccional aún requieren integración. Tras reanudación de Cloud se verificaron el directorio, Git y la suite focalizada, sin pérdida del árbol.
