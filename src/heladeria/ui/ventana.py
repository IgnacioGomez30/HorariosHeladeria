"""Semana editable, borradores y confirmación explícita con Qt Widgets."""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from uuid import uuid4

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateEdit, QDialog, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QListWidgetItem, QMainWindow, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from heladeria.aplicacion.agenda import AgendaSemanal, ErrorPersistencia
from heladeria.aplicacion.horarios import ConflictoRevision, ConfirmacionRechazada, SolicitudConfirmacion
from heladeria.dominio.tiempo import fecha_hora_local
from heladeria.validacion import Estado, Informe

from .editores import ETIQUETAS_ESTADO, EditorCasilla, EditorPersona, texto_bloque

_DIAS = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
_ERRORES = (ErrorPersistencia, ConflictoRevision, ValueError)
_ESTADO = {
    Estado.CUMPLE: "Comprobado",
    Estado.INCUMPLE: "Conflicto",
    Estado.FALTAN_DATOS: "Falta verificar",
}


def _fecha(dia: date) -> str:
    return dia.strftime("%d/%m/%Y")


def _fecha_guardado(valor: str) -> str:
    instante = datetime.fromisoformat(valor)
    minuto = int(instante.timestamp()) // 60
    return fecha_hora_local(minuto).strftime("%d/%m/%Y %H:%M")


def _boton(texto, nombre, accion):
    boton = QPushButton(texto)
    boton.setObjectName(nombre)
    boton.clicked.connect(accion)
    return boton


def _etiqueta(texto, nombre):
    etiqueta = QLabel(texto)
    etiqueta.setObjectName(nombre)
    etiqueta.setWordWrap(True)
    etiqueta.setTextFormat(Qt.TextFormat.PlainText)
    return etiqueta


def _texto_hallazgo(hallazgo, nombres) -> str:
    datos = [_ESTADO[hallazgo.estado]]
    if hallazgo.persona_id:
        datos.append(nombres.get(hallazgo.persona_id, "Persona sin ficha"))
    if hallazgo.fecha:
        datos.append(_fecha(hallazgo.fecha))
    if hallazgo.franja:
        inicio, fin = (fecha_hora_local(b) for b in (hallazgo.franja.inicio, hallazgo.franja.fin))
        datos.append(f"{inicio:%d/%m %H:%M}–{fin:%d/%m %H:%M}")
    if hallazgo.fecha_operativa and hallazgo.fecha_operativa != hallazgo.fecha:
        datos.append(f"Jornada del {_fecha(hallazgo.fecha_operativa)}")
    datos.append(hallazgo.detalle)
    datos.append(f"Regla {hallazgo.regla}")
    if hallazgo.esperado is not None and hallazgo.observado is not None:
        datos.append(f"Esperado {hallazgo.esperado} · Observado {hallazgo.observado}")
    return " · ".join(datos)


class RevisionSemanal(QDialog):
    def __init__(self, agenda, semana, parent):
        super().__init__(parent)
        self.agenda = agenda
        self.semana = semana
        self.solicitud = None
        self.informe = None
        self.publicada = None
        self.obsoleta = False
        self.destino = None
        self.setObjectName("revisionSemanal")
        self.setWindowTitle("Revisar y confirmar horario")
        self.resize(700, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(_etiqueta(
            "Elegí las fechas operativas que autorizás. Las demás ediciones siguen en borrador.",
            "detalleAlcance",
        ))
        fechas = QHBoxLayout()
        self.desde = self._selector(fechas, "&Desde", "desdeConfirmacion", semana.fechas[0])
        self.hasta = self._selector(fechas, "&Hasta inclusive", "hastaConfirmacion", semana.fechas[-1])
        layout.addLayout(fechas)
        self.estado = _etiqueta("Validá el rango para continuar.", "estadoRevision")
        layout.addWidget(self.estado)
        self.hallazgos = QListWidget()
        self.hallazgos.setObjectName("hallazgos")
        self.hallazgos.setAccessibleName("Resultado de validación")
        self.hallazgos.setWordWrap(True)
        self.hallazgos.itemActivated.connect(lambda _: self._ubicar())
        layout.addWidget(self.hallazgos)
        acciones = QHBoxLayout()
        self.validar = _boton("&Validar rango", "validarAlcance", self._validar)
        self.confirmar = _boton("&Confirmar rango", "confirmarAlcance", self._confirmar)
        self.confirmar.setEnabled(False)
        self.ubicar = _boton("&Ir a la casilla", "irHallazgo", self._ubicar)
        self.ubicar.setEnabled(False)
        self.hallazgos.currentItemChanged.connect(lambda actual, _: self.ubicar.setEnabled(
            actual is not None and actual.data(Qt.ItemDataRole.UserRole) is not None
        ))
        cancelar = _boton("Cerrar", "cerrarRevision", self.reject)
        for boton in (self.validar, self.confirmar, self.ubicar, cancelar):
            boton.setAutoDefault(False)
            acciones.addWidget(boton)
        layout.addLayout(acciones)
        self.desde.setFocus()

    def _selector(self, layout, titulo, nombre, valor):
        etiqueta = QLabel(titulo)
        selector = QDateEdit(QDate(valor.year, valor.month, valor.day))
        selector.setObjectName(nombre)
        selector.setAccessibleName(titulo.replace("&", ""))
        selector.setDisplayFormat("dd/MM/yyyy")
        selector.setCalendarPopup(True)
        selector.setDateRange(
            QDate.fromString(self.semana.fechas[0].isoformat(), Qt.DateFormat.ISODate),
            QDate.fromString(self.semana.fechas[-1].isoformat(), Qt.DateFormat.ISODate),
        )
        selector.dateChanged.connect(self._cambio_fechas)
        etiqueta.setBuddy(selector)
        layout.addWidget(etiqueta)
        layout.addWidget(selector)
        return selector

    def _cambio_fechas(self):
        self.solicitud = None
        self.informe = None
        self.estado.setText("Cambió el alcance. Volvé a validarlo.")
        self.hallazgos.clear()
        self.confirmar.setEnabled(False)

    def _mostrar(self, informe: Informe):
        self.informe = informe
        self.hallazgos.clear()
        self.estado.setText({
            Estado.CUMPLE: "Rango comprobado. Podés confirmar las fechas elegidas.",
            Estado.FALTAN_DATOS: "Falta verificar. Revisá los pendientes para poder confirmar.",
            Estado.INCUMPLE: "El horario tiene conflictos. Corregilos en el borrador.",
        }[informe.estado])
        self.confirmar.setEnabled(informe.estado is Estado.CUMPLE)
        nombres = {fila.persona_id: fila.etiqueta for fila in self.semana.filas}
        for hallazgo in informe.hallazgos:
            item = QListWidgetItem(_texto_hallazgo(hallazgo, nombres))
            fecha_casilla = hallazgo.fecha_operativa or hallazgo.fecha
            if hallazgo.persona_id and fecha_casilla:
                item.setData(Qt.ItemDataRole.UserRole, (hallazgo.persona_id, fecha_casilla))
            self.hallazgos.addItem(item)
        if self.semana.pendientes_configuracion:
            for pendiente in self.semana.pendientes_configuracion:
                self.hallazgos.addItem("Falta verificar · " + pendiente)
        if informe.estado is Estado.CUMPLE:
            self.confirmar.setFocus()
        elif self.hallazgos.count():
            self.hallazgos.setCurrentRow(0)
            self.hallazgos.setFocus()

    def _error(self, error):
        self.obsoleta = isinstance(error, ConflictoRevision)
        self.estado.setText(str(error))
        self.estado.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.estado.setFocus()

    def _validar(self):
        self.solicitud = None
        self.informe = None
        self.confirmar.setEnabled(False)
        self.hallazgos.clear()
        try:
            b = self.semana.borrador
            solicitud = SolicitudConfirmacion(
                str(uuid4()), b.id, b.generacion, self.desde.date().toPython(),
                self.hasta.date().toPython() + timedelta(days=1),
            )
            informe = self.agenda.previsualizar(solicitud)
        except _ERRORES as error:
            self._error(error)
            return
        self.solicitud = solicitud
        self._mostrar(informe)

    def _confirmar(self):
        if self.solicitud is None or not self.confirmar.isEnabled():
            return
        self.confirmar.setEnabled(False)
        try:
            self.publicada = self.agenda.confirmar(self.solicitud)
        except ConfirmacionRechazada as error:
            self._mostrar(error.informe)
        except ErrorPersistencia as error:
            self._error(error)
            # Conservar el mismo identificador para repetir la solicitud exacta.
            self.confirmar.setEnabled(True)
        except (ConflictoRevision, ValueError) as error:
            self.solicitud = None
            self._error(error)
        else:
            self.accept()

    def _ubicar(self):
        item = self.hallazgos.currentItem()
        if item is not None:
            self.destino = item.data(Qt.ItemDataRole.UserRole)
            if self.destino is not None:
                self.reject()


class VentanaHorarios(QMainWindow):
    def __init__(self, agenda: AgendaSemanal, cambiar_modo: Callable[[str], None] | None = None):
        super().__init__()
        self.agenda = agenda
        self.fecha = agenda.hoy()
        self.borrador_id = None
        self.semana = None
        self.lectura_vigente = False
        self.setWindowTitle("Horarios de la heladería")
        self.resize(1210, 680)
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setContentsMargins(22, 18, 22, 18)
        main.setSpacing(12)

        encabezado = QHBoxLayout()
        titulo = _etiqueta("Horarios", "tituloHorario")
        fuente = titulo.font()
        fuente.setPointSizeF(fuente.pointSizeF() + 10)
        fuente.setBold(True)
        titulo.setFont(fuente)
        encabezado.addWidget(titulo)
        encabezado.addStretch()
        demo = agenda.modo == "DEMO"
        etiqueta_modo = _etiqueta("Demostración · datos sintéticos" if demo else "Datos del local", "modoHorario")
        fuente_modo = etiqueta_modo.font()
        fuente_modo.setBold(True)
        etiqueta_modo.setFont(fuente_modo)
        encabezado.addWidget(etiqueta_modo)
        if cambiar_modo:
            encabezado.addWidget(_boton(
                "Volver a mis datos" if demo else "Ver demostración", "cambiarModo",
                lambda: cambiar_modo("REAL" if demo else "DEMO"),
            ))
        main.addLayout(encabezado)

        navegacion = QHBoxLayout()
        self.anterior = _boton("‹ &Anterior", "semanaAnterior", lambda: self._navegar(-7))
        self.hoy = _boton("&Hoy", "semanaHoy", self._ir_hoy)
        self.siguiente = _boton("&Siguiente ›", "semanaSiguiente", lambda: self._navegar(7))
        for boton in (self.anterior, self.hoy, self.siguiente):
            navegacion.addWidget(boton)
        self.periodo = _etiqueta("", "periodoHorario")
        navegacion.addWidget(self.periodo, 1)
        self.alta = _boton("&Agregar persona", "agregarPersona", self._alta)
        navegacion.addWidget(self.alta)
        main.addLayout(navegacion)

        vistas = QHBoxLayout()
        label_vista = QLabel("&Vista")
        self.vista = QComboBox()
        self.vista.setObjectName("vistaBorrador")
        self.vista.setAccessibleName("Vista de horario o borrador")
        self.vista.setMinimumContentsLength(22)
        label_vista.setBuddy(self.vista)
        self.vista.currentIndexChanged.connect(self._cambiar_vista)
        vistas.addWidget(label_vista)
        vistas.addWidget(self.vista)
        self.nuevo = _boton("&Nuevo borrador", "nuevoBorrador", self._nuevo)
        vistas.addWidget(self.nuevo)
        self.estado = _etiqueta("", "estadoHorario")
        vistas.addWidget(self.estado, 1)
        main.addLayout(vistas)

        self.pendientes = _etiqueta("", "pendientesHorario")
        main.addWidget(self.pendientes)
        self.grilla = QTableWidget(0, 8)
        self.grilla.setObjectName("grillaSemanal")
        self.grilla.setAccessibleName("Cuadrícula semanal de personas y fechas operativas")
        self.grilla.setAccessibleDescription("Flechas para mover la selección. Enter para editar.")
        self.grilla.verticalHeader().hide()
        self.grilla.setWordWrap(True)
        self.grilla.setAlternatingRowColors(True)
        self.grilla.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grilla.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grilla.setTabKeyNavigation(False)
        self.grilla.horizontalHeader().setMinimumSectionSize(120)
        self.grilla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grilla.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.grilla.setColumnWidth(0, 180)
        self.grilla.cellActivated.connect(lambda *_: self._editar())
        self.grilla.currentCellChanged.connect(lambda *_: self._acciones())
        main.addWidget(self.grilla, 1)

        acciones = QHBoxLayout()
        self.editar = _boton("&Editar casilla", "editarCasilla", self._editar)
        self.deshacer = _boton("&Deshacer", "deshacer", lambda: self._mover(False))
        self.rehacer = _boton("Reha&cer", "rehacer", lambda: self._mover(True))
        self.revisar_config = _boton("Revisar configuración act&ual", "actualizarConfiguracion", self._actualizar)
        self.revisar = _boton("&Revisar y confirmar…", "revisarSemana", self._revisar)
        for boton in (self.editar, self.deshacer, self.rehacer, self.revisar_config):
            acciones.addWidget(boton)
        acciones.addStretch()
        acciones.addWidget(self.revisar)
        main.addLayout(acciones)
        self.mensaje = _etiqueta("", "mensajeHorario")
        self.mensaje.setAccessibleName("Información de la última acción")
        main.addWidget(self.mensaje)

        for tecla, boton in ((QKeySequence.StandardKey.Undo, self.deshacer),
                               (QKeySequence.StandardKey.Redo, self.rehacer)):
            atajo = QShortcut(QKeySequence(tecla), self)
            atajo.activated.connect(boton.click)

        self._recargar()
        self.grilla.setFocus()

    def _seleccion(self):
        fila, col = self.grilla.currentRow(), self.grilla.currentColumn()
        if self.semana is not None and 0 <= fila < len(self.semana.filas) and 1 <= col <= 7:
            return self.semana.filas[fila], self.semana.filas[fila].celdas[col - 1]
        return None

    def _recargar(self, mensaje="", persona_id=None, fecha=None):
        previa = self._seleccion()
        if persona_id is None and previa:
            persona_id = previa[0].persona_id
        if fecha is None:
            fecha = self.fecha
        try:
            borradores = self.agenda.borradores()
            if not any(b.id == self.borrador_id for b in borradores):
                self.borrador_id = None
            semana = self.agenda.cargar_semana(self.fecha, self.borrador_id)
        except _ERRORES as error:
            self.lectura_vigente = False
            self.estado.setText("Última lectura disponible · actualizá la vista")
            self.mensaje.setText(str(error) + " Volvé a elegir una vista o una semana.")
            self._acciones()
            return
        self.semana = semana
        self.lectura_vigente = True
        with QSignalBlocker(self.vista):
            self.vista.clear()
            self.vista.addItem("Horario vigente", None)
            for b in borradores:
                self.vista.addItem(f"Borrador {b.id[:8]} · {_fecha_guardado(b.guardado)}", b.id)
            self.vista.setCurrentIndex(max(self.vista.findData(self.borrador_id), 0))
        self.periodo.setText(f"Semana del {_fecha(semana.fechas[0])} al {_fecha(semana.fechas[-1])}")
        self._estado()
        self._cargar_grilla(persona_id, fecha)
        if not mensaje and self.borrador_id is None and borradores:
            mensaje = "Hay borradores guardados. Elegí cuál retomar en Vista."
        if not mensaje and not semana.filas:
            mensaje = "Agregá una persona para empezar."
        self.mensaje.setText(mensaje)
        self._acciones()

    def _cargar_grilla(self, persona_id, fecha):
        semana = self.semana
        self.grilla.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(self.grilla):
                self.grilla.clearContents()
                self.grilla.setRowCount(len(semana.filas))
                self.grilla.setHorizontalHeaderLabels(["Persona", *(
                    f"{dia}\n{f:%d/%m}" for dia, f in zip(_DIAS, semana.fechas, strict=True)
                )])
                for fila, datos in enumerate(semana.filas):
                    nombre = QTableWidgetItem(datos.etiqueta)
                    nombre.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    nombre.setToolTip(datos.etiqueta)
                    self.grilla.setItem(fila, 0, nombre)
                    for col, celda in enumerate(datos.celdas, 1):
                        texto = self._texto_celda(celda)
                        item = QTableWidgetItem(texto)
                        item.setToolTip(f"{celda.etiqueta} · {_fecha(celda.fecha)}\n{texto}")
                        item.setData(Qt.ItemDataRole.AccessibleTextRole,
                                     f"{celda.etiqueta}, {_DIAS[col - 1]} {_fecha(celda.fecha)}. {texto}")
                        self.grilla.setItem(fila, col, item)
                self.grilla.resizeRowsToContents()
                if semana.filas:
                    fila = next((i for i, f in enumerate(semana.filas) if f.persona_id == persona_id), 0)
                    col = fecha.weekday() + 1
                    self.grilla.setCurrentCell(fila, col)
        finally:
            self.grilla.setUpdatesEnabled(True)

    @staticmethod
    def _texto_celda(celda):
        casilla = celda.casilla
        lineas = []
        if casilla is None:
            lineas.append("Sin asignar" if celda.activa else "Fuera de actividad")
        elif casilla.jornada:
            for indice, bloque in enumerate(casilla.jornada.bloques):
                desfases = celda.desfases[indice] if celda.desfases is not None else None
                texto = texto_bloque(bloque, celda.fecha, desfases=desfases)
                if any(f.bloque == bloque for f in celda.fijaciones):
                    texto += " · Fijado"
                lineas.append(texto)
            horas, minutos = divmod(casilla.jornada.minutos, 60)
            lineas.append(f"{horas} h {minutos:02d} min")
        else:
            lineas.append(ETIQUETAS_ESTADO[casilla.estado])
        if any(f.bloque is None for f in celda.fijaciones):
            lineas.append("Casilla fijada")
        for entrada in celda.entrantes:
            texto = texto_bloque(entrada.franja, celda.fecha, desfases=entrada.desfases)
            lineas.append(f"Presencia del {entrada.fecha_operativa:%d/%m} · {texto}")
        return "\n".join(lineas)

    def _estado(self):
        semana = self.semana
        b = semana.borrador
        vigente = semana.estado.vigente
        if b:
            texto = f"Borrador guardado · {_fecha_guardado(b.guardado)}"
            if b.base != vigente:
                texto = "Borrador sobre revisión anterior · compará con el horario vigente"
            elif (b.configuracion, b.epoca) != (semana.estado.configuracion, semana.estado.epoca):
                texto = "Borrador con insumos desactualizados · revisá la configuración"
        else:
            hay_celdas = any(c.origen is not None for fila in semana.filas for c in fila.celdas)
            if vigente is None or not hay_celdas:
                texto = "Semana sin publicar"
            else:
                texto = f"Confirmado · revisión {vigente[:8]}"
        self.estado.setText(texto)
        self.pendientes.setVisible(bool(semana.pendientes_configuracion))
        if semana.pendientes_configuracion:
            self.pendientes.setText(
                "Falta verificar la configuración del local. Podés editar y guardar el borrador."
            )
            self.pendientes.setToolTip("\n".join(semana.pendientes_configuracion))

    def _acciones(self):
        self.nuevo.setEnabled(self.lectura_vigente)
        self.alta.setEnabled(self.lectura_vigente)
        if not self.lectura_vigente:
            for boton in (self.editar, self.deshacer, self.rehacer, self.revisar_config, self.revisar):
                boton.setEnabled(False)
            return
        b = self.semana.borrador
        estado = self.semana.estado
        seleccion = self._seleccion()
        self.editar.setEnabled(seleccion is not None and seleccion[1].activa)
        self.deshacer.setEnabled(b is not None and b.cursor > 0)
        self.rehacer.setEnabled(b is not None and self.semana.puede_rehacer)
        actualizable = b is not None and b.base == estado.vigente and (
            b.configuracion, b.epoca
        ) != (estado.configuracion, estado.epoca)
        self.revisar_config.setVisible(actualizable)
        self.revisar_config.setEnabled(actualizable)
        self.revisar.setEnabled(b is not None and not actualizable and b.base == estado.vigente)

    def _navegar(self, dias):
        seleccion = self._seleccion()
        desde = seleccion[1].fecha if seleccion else self.fecha
        try:
            nueva_fecha = desde + timedelta(days=dias)
        except OverflowError:
            self.mensaje.setText("La semana solicitada excede el calendario disponible.")
            return
        self.fecha = nueva_fecha
        self._recargar()

    def _ir_hoy(self):
        self.fecha = self.agenda.hoy()
        self._recargar()

    def _cambiar_vista(self, _indice):
        self.borrador_id = self.vista.currentData()
        seleccion = self._seleccion()
        self._recargar(fecha=seleccion[1].fecha if seleccion else self.fecha)

    def _nuevo(self):
        try:
            b = self.agenda.abrir_borrador()
        except _ERRORES as error:
            self.mensaje.setText(str(error))
            return
        self.borrador_id = b.id
        seleccion = self._seleccion()
        self._recargar("Borrador creado. Los cambios se guardan al aplicar cada edición.",
                       fecha=seleccion[1].fecha if seleccion else self.fecha)
        self.grilla.setFocus()

    def _alta(self):
        creado = None

        def guardar(persona):
            nonlocal creado
            self.agenda.alta(persona)
            creado = persona

        editor = EditorPersona(self.fecha, guardar, self)
        resultado = editor.exec()
        editor.deleteLater()
        self.activateWindow()
        if resultado == QDialog.DialogCode.Accepted:
            self.fecha = creado.desde
            self._recargar("Persona guardada.", persona_id=creado.id)
            self.grilla.setFocus()
        else:
            self.alta.setFocus()

    def _editar(self):
        seleccion = self._seleccion()
        if not self.lectura_vigente or seleccion is None or not seleccion[1].activa:
            return
        fila, celda = seleccion
        b = self.semana.borrador
        if b is not None and b.publicado:
            return
        # La ficha completa vive en la capa de aplicación.
        persona = fila.persona
        estado_visible = self.semana.estado
        guardado = False
        obsoleto = False

        def guardar(ediciones):
            nonlocal b, guardado, obsoleto
            try:
                if b is None:
                    b = self.agenda.autosalvar_en_nuevo(estado_visible, *ediciones)
                else:
                    b = self.agenda.autosalvar(b.id, b.generacion, *ediciones)
            except ConflictoRevision:
                obsoleto = True
                raise
            self.borrador_id = b.id
            guardado = True

        editor = EditorCasilla(persona, celda.fecha, celda.casilla, celda.fijaciones, guardar, self)
        resultado = editor.exec()
        editor.deleteLater()
        self.activateWindow()
        if resultado == QDialog.DialogCode.Accepted and guardado:
            self._recargar("Edición guardada en el borrador.", fila.persona_id, celda.fecha)
        elif obsoleto:
            self._recargar("Vista actualizada después de un conflicto de revisión.", fila.persona_id, celda.fecha)
        self.grilla.setFocus()

    def _mover(self, adelante):
        b = self.semana.borrador
        if b is None:
            return
        operacion = self.agenda.rehacer if adelante else self.agenda.deshacer
        seleccion = self._seleccion()
        try:
            operacion(b.id, b.generacion)
        except _ERRORES as error:
            self.mensaje.setText(str(error))
            return
        self._recargar("Edición rehecha." if adelante else "Edición deshecha.",
                       fecha=seleccion[1].fecha if seleccion else self.fecha)
        self.grilla.setFocus()

    def _actualizar(self):
        b = self.semana.borrador
        try:
            self.agenda.revisar_configuracion(b.id, b.generacion)
        except _ERRORES as error:
            self.mensaje.setText(str(error))
            return
        self._recargar("Configuración actualizada. Validá el borrador antes de confirmar.")
        self.revisar.setFocus()

    def _revisar(self):
        if self.semana is None or self.semana.borrador is None:
            return
        dialogo = RevisionSemanal(self.agenda, self.semana, self)
        resultado = dialogo.exec()
        dialogo.deleteLater()
        self.activateWindow()
        if resultado == QDialog.DialogCode.Accepted:
            self.borrador_id = None
            self._recargar(f"Horario confirmado · revisión {dialogo.publicada[:8]}.")
        elif dialogo.destino:
            persona, self.fecha = dialogo.destino
            self._recargar("Revisá la casilla indicada en el informe.", persona, self.fecha)
            self.grilla.setFocus()
            return
        if dialogo.obsoleta:
            self._recargar("Vista actualizada después de un conflicto de revisión.")
        elif dialogo.informe is not None and dialogo.informe.estado is not Estado.CUMPLE:
            self.estado.setText("Borrador con pendientes en el rango revisado")
        if self.revisar.isEnabled():
            self.revisar.setFocus()
        else:
            self.grilla.setFocus()
