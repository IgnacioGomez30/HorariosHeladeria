"""B07. Acciones Qt sobre almacenes temporales con fechas y perfiles sintéticos."""

import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from textwrap import dedent

import pytest
from PySide6.QtCore import QCoreApplication, QDate, QEvent, Qt, QTime, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QLabel, QLineEdit, QListWidget,
    QPushButton, QTableWidget, QTimeEdit,
)

from heladeria.aplicacion.agenda import ErrorPersistencia
from heladeria.aplicacion.horarios import ContextoManual, Edicion, SolicitudConfirmacion
from heladeria.dominio.disponibilidad import Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.infraestructura.agenda import abrir_agenda
from heladeria.ui.ventana import VentanaHorarios
from heladeria.validacion import ReglasValidacion
from heladeria.validacion.autorizaciones import Autorizaciones, ReglaFisica


LUNES = date(2030, 4, 1)
MARTES = LUNES + timedelta(days=1)
RELOJ = datetime(2030, 4, 1, 4, tzinfo=UTC)


@pytest.fixture(scope="module")
def aplicacion_qt():
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture
def qt(aplicacion_qt):
    yield aplicacion_qt
    for ventana in aplicacion_qt.topLevelWidgets():
        if isinstance(ventana, (VentanaHorarios, QDialog)):
            ventana.hide()
            ventana.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    aplicacion_qt.processEvents()


def control(padre, clase, nombre):
    widget = padre.findChild(clase, nombre)
    assert widget is not None, nombre
    return widget


def clic(padre, nombre):
    boton = control(padre, QPushButton, nombre)
    assert boton.isEnabled(), nombre
    QTest.mouseClick(boton, Qt.MouseButton.LeftButton)
    return boton


def dialogo(abrir, completar):
    """Ejecuta un paso en el diálogo modal y devuelve las aserciones al test."""
    errores = []

    def actuar():
        ventana = QApplication.activeModalWidget()
        if not isinstance(ventana, QDialog):
            errores.append(AssertionError("No se abrió el diálogo esperado"))
            return
        try:
            completar(ventana)
            assert not ventana.isVisible(), "El diálogo quedó abierto"
        except BaseException as exc:
            errores.append(exc)
            ventana.reject()

    reloj = QTimer()
    reloj.setSingleShot(True)
    reloj.timeout.connect(actuar)
    reloj.start(0)
    try:
        abrir()
        QApplication.processEvents()
    finally:
        reloj.stop()
    if errores:
        raise errores[0]


def alta(ventana, nombre="Demo Alba"):
    def completar(editor):
        campo = control(editor, QLineEdit, "persona_nombre")
        campo.setFocus()
        QTest.keyClicks(campo, nombre)
        control(editor, QDateEdit, "persona_desde").setDate(QDate(LUNES.year, LUNES.month, LUNES.day))
        clic(editor, "guardar_persona")

    dialogo(lambda: clic(ventana, "agregarPersona"), completar)


def elegir_estado(editor, estado):
    combo = control(editor, QComboBox, "casilla_estado")
    indice = combo.findData(estado.value)
    assert indice >= 0
    combo.setCurrentIndex(indice)


def hora(editor, nombre, valor):
    control(editor, QTimeEdit, nombre).setTime(QTime(*valor))


def jornada_partida(editor):
    elegir_estado(editor, EstadoCasilla.TRABAJO)
    hora(editor, "bloque_1_inicio_hora", (12, 0))
    hora(editor, "bloque_1_fin_hora", (16, 0))
    clic(editor, "agregar_bloque")
    hora(editor, "bloque_2_inicio_hora", (20, 0))
    control(editor, QDateEdit, "bloque_2_fin_fecha").setDate(QDate(MARTES.year, MARTES.month, MARTES.day))
    hora(editor, "bloque_2_fin_hora", (1, 0))
    clic(editor, "guardar_casilla")


def validar(ventana, desde=LUNES, hasta=LUNES, *, confirma):
    def completar(revision):
        for nombre, fecha in (("desdeConfirmacion", desde), ("hastaConfirmacion", hasta)):
            control(revision, QDateEdit, nombre).setDate(QDate(fecha.year, fecha.month, fecha.day))
        clic(revision, "validarAlcance")
        boton = control(revision, QPushButton, "confirmarAlcance")
        assert boton.isEnabled() == confirma
        if confirma:
            clic(revision, "confirmarAlcance")
        else:
            lista = control(revision, QListWidget, "hallazgos")
            assert lista.count()
            detalle = "\n".join(lista.item(i).text() for i in range(lista.count()))
            revision.reject()
            return detalle

    hallazgos = []

    def guardar_hallazgos(revision):
        hallazgos.append(completar(revision))

    dialogo(lambda: clic(ventana, "revisarSemana"), guardar_hallazgos)
    return hallazgos[0]


def nueva_ventana(agenda):
    ventana = VentanaHorarios(agenda)
    ventana.show()
    QApplication.processEvents()
    return ventana


def grilla(ventana):
    return control(ventana, QTableWidget, "grillaSemanal")


def test_T05_T19_recorrido_qt_por_teclado_guarda_reabre_y_confirma(qt, tmp_path):
    ruta = tmp_path / "Práctica Qt"
    with abrir_agenda(ruta, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        tabla = grilla(ventana)
        assert tabla.rowCount() == 1
        tabla.setCurrentCell(0, 1)
        tabla.setFocus()
        boton_editar = control(ventana, QPushButton, "editarCasilla")
        QTest.keyClick(tabla, Qt.Key.Key_Tab)
        assert boton_editar.hasFocus()
        QTest.keyClick(boton_editar, Qt.Key.Key_Backtab)
        assert tabla.hasFocus()
        QTest.keyClick(tabla, Qt.Key.Key_Right)
        assert tabla.currentColumn() == 2
        QTest.keyClick(tabla, Qt.Key.Key_Left)
        assert tabla.currentColumn() == 1
        dialogo(lambda: QTest.keyClick(tabla, Qt.Key.Key_Return), jornada_partida)
        contenido = tabla.item(0, 1).text()
        assert "12:00" in contenido and "16:00" in contenido
        assert "20:00" in contenido and "01:00" in contenido
        assert "+1" in contenido
        assert tabla.hasFocus()
        assert (tabla.currentRow(), tabla.currentColumn()) == (0, 1)
        accesible = tabla.item(0, 1).data(Qt.ItemDataRole.AccessibleTextRole)
        assert "Demo Alba" in accesible and "Lunes" in accesible and "01:00" in accesible
        assert agenda.vigente()[0] is None
        [borrador] = agenda.borradores()
        clic(ventana, "deshacer")
        assert "01:00" not in tabla.item(0, 1).text()
        clic(ventana, "rehacer")
        assert tabla.item(0, 1).text() == contenido
        ventana.close()

    with abrir_agenda(ruta, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        tabla = grilla(ventana)
        selector = control(ventana, QComboBox, "vistaBorrador")
        selector.setCurrentIndex(selector.findData(borrador.id))
        assert tabla.item(0, 1).text() == contenido
        vigente_previo = agenda.vigente()[0]

        def cancelar_revision(revision):
            control(revision, QDateEdit, "hastaConfirmacion").setDate(QDate(2030, 4, 1))
            clic(revision, "validarAlcance")
            assert control(revision, QPushButton, "confirmarAlcance").isEnabled()
            QTest.keyClick(revision, Qt.Key.Key_Escape)

        dialogo(lambda: clic(ventana, "revisarSemana"), cancelar_revision)
        assert agenda.vigente()[0] == vigente_previo
        assert agenda.recuperar(borrador.id)[0].publicado is None
        validar(ventana, confirma=True)
        cabeza, calendario = agenda.vigente()
        assert cabeza and cabeza != vigente_previo
        [casilla] = calendario.casillas.values()
        assert casilla.fecha_operativa == LUNES
        assert casilla.jornada.minutos == 540
        assert "Confirmado" in control(ventana, QLabel, "estadoHorario").text()
        clic(ventana, "semanaSiguiente")
        assert "01:00" not in tabla.item(0, 1).text()
        clic(ventana, "semanaAnterior")
        assert tabla.item(0, 1).text() == contenido
        ventana.close()

    with abrir_agenda(ruta, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        assert agenda.vigente()[0] == cabeza
        assert grilla(ventana).item(0, 1).text() == contenido
        ventana.close()


def test_T07_disponibilidad_qt_localiza_conflicto_con_fecha_y_hora(qt, tmp_path):
    def resolver(_estado, _desde, _hasta, calendario):
        [persona] = {identidad for identidad, _ in calendario.casillas}
        permiso = Indisponibilidad.dia_completo(persona, MARTES)
        autorizaciones = Autorizaciones(fisicas=(ReglaFisica.indisponible("ausencia-demo", permiso),))
        return ContextoManual(ReglasValidacion(autorizaciones=autorizaciones), True)

    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ, resolver_demo=resolver) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        grilla(ventana).setCurrentCell(0, 1)
        dialogo(lambda: clic(ventana, "editarCasilla"), jornada_partida)
        detalle = validar(ventana, confirma=False)
        assert "Demo Alba" in detalle
        assert "00:00" in detalle and "01:00" in detalle
        assert "ausencia-demo" in detalle
        assert "Jornada del 01/04/2030" in detalle

        def localizar(revision):
            control(revision, QDateEdit, "hastaConfirmacion").setDate(QDate(2030, 4, 1))
            clic(revision, "validarAlcance")
            lista = control(revision, QListWidget, "hallazgos")
            assert "ausencia-demo" in lista.currentItem().text()
            clic(revision, "irHallazgo")

        grilla(ventana).setCurrentCell(0, 2)
        dialogo(lambda: clic(ventana, "revisarSemana"), localizar)
        assert grilla(ventana).currentColumn() == 1
        assert agenda.vigente()[0] is None
        assert len(agenda.borradores()) == 1
        ventana.close()


def test_T39_modo_real_separado_edita_pero_las_reglas_pendientes_bloquean_publicacion(qt, tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana, "Demo Alba")
        ventana.close()

    with abrir_agenda(tmp_path, "REAL", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        assert grilla(ventana).rowCount() == 0
        alta(ventana, "Ficha Sintetica")

        def dejar_franco(editor):
            elegir_estado(editor, EstadoCasilla.FRANCO_ROTATIVO)
            clic(editor, "guardar_casilla")

        grilla(ventana).setCurrentCell(0, 1)
        dialogo(lambda: clic(ventana, "editarCasilla"), dejar_franco)
        detalle = validar(ventana, confirma=False)
        assert "reglas" in detalle.casefold() or "perfil" in detalle.casefold()
        assert "rotativo" in grilla(ventana).item(0, 1).text().casefold()
        assert agenda.vigente()[0] is None
        ventana.close()

    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        assert grilla(ventana).rowCount() == 1
        assert "Demo Alba" in grilla(ventana).item(0, 0).text()
        ventana.close()


def test_T35_editor_conserva_campos_tras_fallo_de_autoguardado(qt, tmp_path, monkeypatch):
    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        grilla(ventana).setCurrentCell(0, 1)
        autocopia = agenda.autosalvar_en_nuevo
        fallos = []

        def falla_una_vez(*args, **kwargs):
            if not fallos:
                fallos.append(True)
                raise ErrorPersistencia("Fallo sintético") from OSError("Fallo de disco")
            return autocopia(*args, **kwargs)

        monkeypatch.setattr(agenda, "autosalvar_en_nuevo", falla_una_vez)

        def editar(editor):
            elegir_estado(editor, EstadoCasilla.FRANCO_FIJO)
            clic(editor, "guardar_casilla")
            assert editor.isVisible()
            assert control(editor, QComboBox, "casilla_estado").currentData() == EstadoCasilla.FRANCO_FIJO.value
            assert control(editor, QLabel, "error_editor").text()
            assert agenda.vigente()[0] is None
            assert agenda.borradores() == ()

            def conservar(mensaje):
                assert mensaje.objectName() == "confirmar_descartar_entrada"
                mensaje.reject()

            dialogo(lambda: QTest.keyClick(editor, Qt.Key.Key_Escape), conservar)
            assert editor.isVisible()
            assert control(editor, QComboBox, "casilla_estado").currentData() == EstadoCasilla.FRANCO_FIJO.value
            clic(editor, "guardar_casilla")

        dialogo(lambda: clic(ventana, "editarCasilla"), editar)
        assert "fijo" in grilla(ventana).item(0, 1).text().casefold()
        [borrador] = agenda.borradores()
        assert borrador.generacion == 1
        ventana.close()


def test_T40_qt_preserva_vigente_ante_generacion_obsoleta(qt, tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        grilla(ventana).setCurrentCell(0, 1)
        dialogo(lambda: clic(ventana, "editarCasilla"), jornada_partida)
        [borrador] = agenda.borradores()
        _, calendario = agenda.recuperar(borrador.id)
        [casilla] = calendario.casillas.values()
        nuevo = Casilla(casilla.persona_id, LUNES, EstadoCasilla.FRANCO_FIJO)
        actualizado = agenda.autosalvar(borrador.id, borrador.generacion, Edicion.casilla(nuevo))

        def revisar(editor):
            clic(editor, "validarAlcance")
            assert not control(editor, QPushButton, "confirmarAlcance").isEnabled()
            editor.reject()

        dialogo(lambda: clic(ventana, "revisarSemana"), revisar)
        assert agenda.vigente()[0] is None
        guardado, calendario = agenda.recuperar(borrador.id)
        assert guardado == actualizado
        assert calendario.casillas[(casilla.persona_id, LUNES)] == nuevo
        ventana.close()


def test_T05_arranque_qt_y_reapertura_de_revision_en_procesos_distintos(qt, tmp_path):
    ruta = tmp_path / "Instalación sintética"
    codigo = dedent("""
        import sys
        import traceback
        from datetime import UTC, date, datetime, time, timedelta

        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QTableWidget

        from heladeria import __main__ as aplicacion
        from heladeria.aplicacion.horarios import Edicion, SolicitudConfirmacion
        from heladeria.dominio.francos import Casilla, EstadoCasilla
        from heladeria.dominio.personas import Persona, Rol
        from heladeria.dominio.tiempo import Intervalo, minuto_local
        from heladeria.ui.ventana import VentanaHorarios

        fecha = date(2030, 4, 1)
        manana = fecha + timedelta(days=1)
        reloj = lambda: datetime(2030, 4, 1, 4, tzinfo=UTC)
        abrir_agenda = aplicacion.abrir_agenda
        aplicacion.abrir_agenda = lambda ruta, modo: abrir_agenda(ruta, modo, reloj=reloj)
        mostrar = VentanaHorarios.show

        def probar(ventana):
            try:
                agenda = ventana.agenda
                if sys.argv[2] == "guardar":
                    persona = Persona("Demo Medianoche", Rol.EMPLEADO, fecha)
                    agenda.alta(persona)
                    borrador = agenda.abrir_borrador()
                    bloque = Intervalo(minuto_local(fecha, time(19)), minuto_local(manana, time(1)))
                    turno = Casilla(persona.id, fecha, EstadoCasilla.TRABAJO, persona.jornada(fecha, (bloque,)))
                    borrador = agenda.autosalvar(borrador.id, borrador.generacion, Edicion.casilla(turno))
                    revision = agenda.confirmar(SolicitudConfirmacion(
                        "prueba-qt", borrador.id, borrador.generacion, fecha, manana,
                    ))
                else:
                    revision, calendario = agenda.vigente()
                    [casilla] = calendario.casillas.values()
                    assert casilla.fecha_operativa == fecha
                    assert casilla.jornada.minutos == 360
                    tabla = ventana.findChild(QTableWidget, "grillaSemanal")
                    assert tabla.rowCount() == 1
                    assert "01:00 (+1" in tabla.item(0, 1).text()
                    assert "+1" not in tabla.item(0, 2).text()
                print(revision, flush=True)
            except Exception:
                traceback.print_exc()
                QApplication.exit(17)
            else:
                ventana.close()

        def mostrar_y_probar(ventana):
            mostrar(ventana)
            QTimer.singleShot(0, lambda: probar(ventana))

        VentanaHorarios.show = mostrar_y_probar
        sys.exit(aplicacion.main(["--demo", "--datos", sys.argv[1]]))
    """)
    cabezas = []
    for etapa in ("guardar", "recuperar"):
        resultado = subprocess.run(
            [sys.executable, "-I", "-c", codigo, str(ruta), etapa], capture_output=True,
            text=True, timeout=30,
        )
        assert resultado.returncode == 0, resultado.stderr
        cabezas.append(resultado.stdout.strip())
    assert cabezas[0] and cabezas[0] == cabezas[1]
    assert (ruta / "demo" / "schedule.sqlite").is_file()


def test_T17_bloque_fijado_reabre_protegido_y_cancelar_retorna_a_celda(qt, tmp_path):
    def fijar_bloque(editor):
        elegir_estado(editor, EstadoCasilla.TRABAJO)
        hora(editor, "bloque_1_inicio_hora", (12, 0))
        hora(editor, "bloque_1_fin_hora", (16, 0))
        control(editor, QCheckBox, "bloque_1_fijado").setChecked(True)
        clic(editor, "guardar_casilla")

    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        tabla = grilla(ventana)
        tabla.setCurrentCell(0, 1)
        dialogo(lambda: clic(ventana, "editarCasilla"), fijar_bloque)
        [borrador] = agenda.borradores()
        _, calendario = agenda.recuperar(borrador.id)
        assert len(calendario.fijaciones) == 1
        ventana.close()

    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        selector = control(ventana, QComboBox, "vistaBorrador")
        selector.setCurrentIndex(selector.findData(borrador.id))
        tabla = grilla(ventana)
        tabla.setCurrentCell(0, 1)
        tabla.setFocus()

        def revisar(editor):
            assert control(editor, QCheckBox, "bloque_1_fijado").isChecked()
            assert not control(editor, QTimeEdit, "bloque_1_fin_hora").isEnabled()
            QTest.keyClick(editor, Qt.Key.Key_Escape)

        dialogo(lambda: QTest.keyClick(tabla, Qt.Key.Key_Return), revisar)
        assert tabla.hasFocus()
        assert agenda.recuperar(borrador.id)[0] == borrador
        ventana.close()


def test_T02_editor_rechaza_medianoche_cero_sin_perder_entrada(qt, tmp_path):
    def corregir(editor):
        elegir_estado(editor, EstadoCasilla.TRABAJO)
        hora(editor, "bloque_1_inicio_hora", (20, 0))
        hora(editor, "bloque_1_fin_hora", (20, 0))
        clic(editor, "guardar_casilla")
        assert "posterior" in control(editor, QLabel, "error_editor").text()
        assert control(editor, QTimeEdit, "bloque_1_inicio_hora").time() == QTime(20, 0)
        control(editor, QDateEdit, "bloque_1_fin_fecha").setDate(QDate(MARTES.year, MARTES.month, MARTES.day))
        hora(editor, "bloque_1_fin_hora", (0, 0))
        clic(editor, "guardar_casilla")

    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        tabla = grilla(ventana)
        tabla.setCurrentCell(0, 1)
        dialogo(lambda: clic(ventana, "editarCasilla"), corregir)
        texto = tabla.item(0, 1).text()
        assert "00:00" in texto and "+1" in texto
        ventana.close()


def test_T40_editor_desde_vigente_no_aplica_sobre_una_cabeza_que_cambio(qt, tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: RELOJ) as agenda:
        ventana = nueva_ventana(agenda)
        alta(ventana)
        persona = agenda.cargar_semana(LUNES).filas[0].persona
        revision = None

        def editar(editor):
            nonlocal revision
            otro = agenda.abrir_borrador()
            otro = agenda.autosalvar(otro.id, otro.generacion, Edicion.casilla(
                Casilla(persona.id, LUNES, EstadoCasilla.FRANCO_FIJO),
            ))
            revision = agenda.confirmar(SolicitudConfirmacion(
                "otra-edicion", otro.id, otro.generacion, LUNES, MARTES,
            ))
            elegir_estado(editor, EstadoCasilla.FRANCO_ROTATIVO)
            clic(editor, "guardar_casilla")
            assert editor.isVisible()
            assert "Cambió el horario" in control(editor, QLabel, "error_editor").text()
            assert control(editor, QComboBox, "casilla_estado").currentData() == EstadoCasilla.FRANCO_ROTATIVO.value

            def descartar(mensaje):
                assert mensaje.objectName() == "confirmar_descartar_entrada"
                for boton in mensaje.buttons():
                    if "Descartar" in boton.text():
                        QTest.mouseClick(boton, Qt.MouseButton.LeftButton)
                        return
                pytest.fail("Falta la acción explícita de descartar")

            dialogo(lambda: QTest.keyClick(editor, Qt.Key.Key_Escape), descartar)

        grilla(ventana).setCurrentCell(0, 1)
        dialogo(lambda: clic(ventana, "editarCasilla"), editar)
        assert agenda.borradores() == ()
        cabeza, calendario = agenda.vigente()
        assert cabeza == revision
        assert calendario.casillas[persona.id, LUNES].estado is EstadoCasilla.FRANCO_FIJO
        assert grilla(ventana).item(0, 1).text() == "Franco fijo"
        ventana.close()
