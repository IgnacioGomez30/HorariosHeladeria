"""Composición local del circuito manual y la aplicación de escritorio."""

from argparse import ArgumentParser
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from heladeria.aplicacion.agenda import ErrorPersistencia
from heladeria.infraestructura.agenda import abrir_agenda
from heladeria.ui.ventana import VentanaHorarios


def _elegir_espacio() -> str | None:
    dialogo = QMessageBox()
    dialogo.setWindowTitle("Horarios de la heladería")
    dialogo.setText("Elegí el espacio de trabajo")
    dialogo.setInformativeText("La demostración usa una base separada con reglas sintéticas.")
    real = dialogo.addButton("Cargar mi local", QMessageBox.ButtonRole.AcceptRole)
    demo = dialogo.addButton("Ver un ejemplo", QMessageBox.ButtonRole.ActionRole)
    dialogo.addButton(QMessageBox.StandardButton.Cancel)
    dialogo.setDefaultButton(real)
    dialogo.exec()
    if dialogo.clickedButton() == real:
        return "REAL"
    if dialogo.clickedButton() == demo:
        return "DEMO"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description="Horarios de la heladería · escritorio local")
    modos = parser.add_mutually_exclusive_group()
    modos.add_argument("--demo", dest="modo", action="store_const", const="DEMO")
    modos.add_argument("--real", dest="modo", action="store_const", const="REAL")
    parser.add_argument("--datos", type=Path, help="Directorio local de datos de la instalación")
    opciones = parser.parse_args(argv)

    app = QApplication([])
    app.setApplicationName("HorariosHeladeria")
    app.setApplicationDisplayName("Horarios de la heladería")
    directorio = opciones.datos or QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation,
    )
    if not directorio:
        QMessageBox.critical(None, "Carpeta de datos no disponible",
                             "Elegí una carpeta local de datos con la opción --datos.")
        return 1
    raiz = Path(directorio)
    modo = opciones.modo or _elegir_espacio()
    while modo is not None:
        destino = None

        def cambiar_modo(nuevo):
            nonlocal destino
            destino = nuevo
            ventana.close()

        try:
            with abrir_agenda(raiz, modo) as agenda:
                ventana = VentanaHorarios(agenda, cambiar_modo)
                ventana.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                ventana.show()
                estado = app.exec()
        except ErrorPersistencia as error:
            QMessageBox.critical(None, "No se pudo abrir el almacén local", str(error))
            return 1
        modo = destino
        if estado:
            return estado
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
