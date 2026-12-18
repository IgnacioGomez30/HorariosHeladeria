# Dependencias de la distribución Windows

PySide6 Essentials y Shiboken6 incluyen Qt Widgets y sus bibliotecas dinámicas.
Se distribuyen conforme a los términos aplicables a los componentes incluidos,
con las licencias y avisos de los paquetes en `licencias/`. El directorio
`_internal` contiene las DLL que se cargan en tiempo de ejecución y pueden
reemplazarse por versiones compatibles. [Código fuente de Qt](https://download.qt.io/official_releases/qt/)
· [Código fuente de Qt para Python](https://download.qt.io/official_releases/QtForPython/).

El proceso auxiliar incorpora OR-Tools y sus dependencias, con los avisos
proporcionados por sus wheels. [Código y licencia de OR-Tools](https://github.com/google/or-tools).

La aplicación incorpora CPython y SQLite. [Licencia y código de CPython](https://www.python.org/downloads/source/)
· [Licencia de SQLite](https://www.sqlite.org/copyright.html).

La zona IANA procede del paquete fijado `tzdata`. Se adjuntan sus licencias.
[Publicación de tzdata](https://pypi.org/project/tzdata/).

El ejecutable se genera con PyInstaller, cuya licencia incluye una excepción
para distribuir programas empaquetados. El instalador se compila con Inno Setup.
[Licencia de PyInstaller](https://pyinstaller.org/en/stable/license.html)
· [Licencia de Inno Setup 6.7.4](https://github.com/jrsoftware/issrc/blob/is-6_7_4/license.txt).
