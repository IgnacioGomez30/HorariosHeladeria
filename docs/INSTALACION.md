# Instalar y recuperar HorariosHeladeria

## Instalar en Windows

Guardá el instalador `HorariosHeladeria-VERSIÓN-Windows-x64.exe` y su archivo
`.sha256` juntos. La publicación incluye la huella del ejecutable. El instalador
se ejecuta desde el Explorador de Windows con la cuenta que va a usar la
aplicación. Al terminar, abrila desde el menú Inicio. La instalación también
puede crear un acceso directo en el escritorio.

El instalador incluye Python, Qt, la base de zonas horarias IANA y OR-Tools.
El programa y el motor funcionan sin conexión, con los recursos incluidos.
La instalación propuesta es por usuario en Windows x64.

## Dónde están los datos

| Contenido | Carpeta de la cuenta de Windows |
|---|---|
| Programa y proceso del optimizador | `%LOCALAPPDATA%\Programs\HorariosHeladeria` por defecto |
| Datos reales | `%LOCALAPPDATA%\HorariosHeladeria\real` |
| Demostración | `%LOCALAPPDATA%\HorariosHeladeria\demo` |
| Copias previas a migraciones | `respaldos` dentro del espacio de datos correspondiente |
| Copias solicitadas | El destino local que elijas al guardar una copia |

En el Explorador podés pegar una ruta que empiece con `%LOCALAPPDATA%` en la
barra de direcciones. Mantené las bases activas en un disco local.

## Actualizar o desinstalar

Antes de actualizar, generá una copia completa desde **Configuración** y
cerrá la aplicación. Abrí el instalador nuevo con la misma cuenta. La aplicación
conserva las bases y, si necesita cambiar el esquema, guarda una copia previa en
el directorio de datos. Comprobá el horario vigente después del primer inicio.

Para quitar el programa, usá **Configuración de Windows → Aplicaciones
instaladas** o el desinstalador que aparece en el menú Inicio. Las bases de
la cuenta se conservan al quitar el programa. Guardá también una copia fuera
del equipo para poder recuperar su contenido si el disco se daña.

## Recuperar una copia

Desde **Configuración**, elegí la restauración de una copia completa, seleccioná
el archivo y revisá la identidad del conjunto, la fecha y la revisión mostradas.
Confirmá el destino y comprobá el vigente y los borradores después de volver a
abrir. Un cambio de equipo requiere el respaldo completo para conservar el
historial y las asignaciones. Si la aplicación no abre, preservá la carpeta
de datos y el respaldo antes de volver a instalar. Solicitá ayuda para verificar
y abrir la copia en una carpeta separada si el almacén dañado sigue impidiendo
el arranque.

## Compilar y comprobar el instalador

En Windows x64, con PowerShell 7, CPython 3.12.14 y uv 0.13.9:

```powershell
uv python install 3.12.14
uv sync --locked --managed-python --group distribucion
./distribucion/construir.ps1 -Salida dist
```

El script usa PyInstaller en modo directorio. La aplicación gráfica y el motor
tienen ejecutables y directorios de bibliotecas separados. Se eligió esa
estructura para usar cargadores independientes de Qt y OR-Tools y mantener
disponible el arranque manual cuando falte el motor. El compilador Inno Setup
6.7.4 se descarga de su publicación oficial y se coteja por SHA-256. Podés
pasar por `-Compilador` la ruta de ese compilador local para una compilación
sin descargas, con la instalación de paquetes ya sincronizada. Los wheels y
el empaquetador están fijados en `uv.lock`.

El [workflow de distribución](../.github/workflows/distribucion-windows.yml)
contiene el ensayo automatizado y publica instalador y huella si el proceso
termina bien. Puesto que el compilador toma la versión de los metadatos del
proyecto, una actualización de versión debe incrementar ese valor. Los avisos
se incluyen en `TERCEROS.md` dentro de la instalación y los archivos de
licencia quedan en `licencias`.

El instalador del workflow carece de firma distribuida por el proyecto.
La comprobación de un hash contra la publicación identifica los bytes
reportados por ese workflow.

## Primera semana de práctica

1. En el inicio elegí **Ver un ejemplo**. Confirmá que se muestra la franja de
   demostración antes de cargar el ejemplo sintético y elegí una semana futura.
2. Consultá **Personal**, **Solicitudes** y **Configuración** para identificar
   personas, demanda y restricciones de esa semana.
3. En **Horarios**, iniciá la generación. Compará los turnos y francos, elegí una
   propuesta y guardala como borrador. Con Enter podés editar una casilla.
4. Revisá las fechas que vas a confirmar y los conflictos. La publicación requiere
   una confirmación explícita. Compartí únicamente el horario confirmado.
5. Para un cambio, registrá la solicitud, verificá qué fechas autorizás a reparar,
   revisá las personas afectadas y repetí la validación y confirmación.
6. Hacé una copia y ensayá la recuperación en otro espacio de práctica. Para
   empezar la operación del local volvé al espacio real y configurá las condiciones
   acordadas, sin importar los datos de demostración.

## Alcance del ensayo automatizado

La compilación de prueba parte de una máquina hospedada de Windows Server 2025.
El ensayo usa carpetas locales con espacios y tildes, bloquea en el firewall los
ejecutables ensayados y retira Python del PATH de los procesos medidos.
La máquina de compilación conserva su propia conexión a GitHub y herramientas
de desarrollo. Falta repetir el recorrido con una cuenta estándar, en Windows
sin herramientas de desarrollo ni conexión física, y comprobar impresión,
accesibilidad y escalado en la PC del local. La repetibilidad se refiere a las
fuentes y dependencias fijadas. Las marcas de tiempo de los archivos ejecutables
pueden cambiar la huella entre compilaciones.
