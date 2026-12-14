"""Formularios Qt del circuito manual."""

from collections.abc import Callable, Collection
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from uuid import uuid4

from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QScrollArea, QTimeEdit, QVBoxLayout, QWidget,
)

from heladeria.aplicacion.agenda import ErrorPersistencia
from heladeria.aplicacion.horarios import CambioProtegido, ConflictoRevision, Edicion, Fijacion
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, fecha_hora_local, minuto_local


ETIQUETAS_ESTADO = {
    EstadoCasilla.SIN_ASIGNAR: "Sin asignar",
    EstadoCasilla.TRABAJO: "Trabajo",
    EstadoCasilla.FRANCO_FIJO: "Franco fijo",
    EstadoCasilla.FRANCO_ROTATIVO: "Franco rotativo",
    EstadoCasilla.AUSENCIA: "Ausencia o licencia",
}


def _hora_repetida(fecha: date, hora: time) -> bool:
    try:
        minuto_local(fecha, hora)
    except ValueError:
        try:
            minuto_local(fecha, hora, ocurrencia=0)
            minuto_local(fecha, hora, ocurrencia=1)
        except ValueError:
            return False
        return True
    return False


def _texto_desfase(desfase: int) -> str:
    horas, minutos = divmod(abs(desfase), 60)
    signo = "+" if desfase >= 0 else "−"
    return f" UTC{signo}{horas:02d}:{minutos:02d}"


def texto_bloque(
    bloque: Intervalo, fecha_operativa: date, *, desfases: tuple[int, int] | None = None,
) -> str:
    if desfases is None:
        inicio, fin = fecha_hora_local(bloque.inicio), fecha_hora_local(bloque.fin)
        desfases = (int(inicio.utcoffset().total_seconds() // 60),
                    int(fin.utcoffset().total_seconds() // 60))
    else:
        origen = datetime(1970, 1, 1, tzinfo=UTC)
        inicio = origen + timedelta(minutes=bloque.inicio + desfases[0])
        fin = origen + timedelta(minutes=bloque.fin + desfases[1])
    mostrar_desfase = desfases[0] != desfases[1] or any(
        _hora_repetida(extremo.date(), extremo.time()) for extremo in (inicio, fin)
    )
    zonas = tuple(_texto_desfase(d) for d in desfases) if mostrar_desfase else ("", "")
    if inicio.date() == fecha_operativa == fin.date():
        return f"{inicio:%H:%M}{zonas[0]}–{fin:%H:%M}{zonas[1]}"
    formato = "%d/%m %H:%M" if inicio.year == fin.year == fecha_operativa.year else "%d/%m/%Y %H:%M"
    dias = (fin.date() - fecha_operativa).days
    marca = f" ({dias:+d} {'día' if abs(dias) == 1 else 'días'})" if dias else ""
    return f"{inicio:{formato}}{zonas[0]}–{fin:{formato}}{zonas[1]}{marca}"


def _campo_fecha(fecha: date, nombre: str, etiqueta: str) -> QDateEdit:
    campo = QDateEdit(QDate(fecha.year, fecha.month, fecha.day))
    campo.setDisplayFormat("dd/MM/yyyy")
    campo.setCalendarPopup(True)
    campo.setObjectName(nombre)
    campo.setAccessibleName(etiqueta)
    return campo


class _EntradaInvalida(ValueError):
    def __init__(self, detalle: str, campo: QWidget):
        super().__init__(detalle)
        self.campo = campo


class _Editor(QDialog):
    def __init__(self, titulo: str, accion: str, parent: QWidget | None):
        super().__init__(parent)
        self.setWindowTitle(titulo)
        self.contenido = QVBoxLayout(self)
        self.error = QLabel()
        self.error.setObjectName("error_editor")
        self.error.setAccessibleName("Problema al guardar")
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.botones = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.boton_guardar = self.botones.button(QDialogButtonBox.StandardButton.Save)
        self.boton_guardar.setObjectName(accion)
        self.boton_guardar.setText("Guardar")
        self.botones.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        self.botones.accepted.connect(self._intentar_guardar)
        self.botones.rejected.connect(self.reject)
        self._guardando = False
        self._guardado_fallido = False
        self._campo_con_error: QWidget | None = None

    def _finalizar_formulario(self) -> None:
        self.contenido.addWidget(self.error)
        self.error.hide()
        self.contenido.addWidget(self.botones)

    def _intentar_guardar(self) -> None:
        if self._guardando:
            return
        self._guardando = True
        if self._campo_con_error is not None:
            self._campo_con_error.setAccessibleDescription("")
            self._campo_con_error = None
        self.error.hide()
        try:
            if self._guardar():
                self._guardado_fallido = False
                self.accept()
        except (ValueError, ConflictoRevision, ErrorPersistencia) as exc:
            if isinstance(exc, (ConflictoRevision, ErrorPersistencia)):
                self._guardado_fallido = True
            detalle = self._detalle_error(exc)
            self.error.setText(detalle)
            self.error.setAccessibleDescription(detalle)
            self.error.show()
            if isinstance(exc, _EntradaInvalida):
                self._campo_con_error = exc.campo
                exc.campo.setAccessibleDescription(detalle)
            destino = self._campo_con_error or self.error
            destino.setFocus()
        finally:
            self._guardando = False

    def reject(self) -> None:
        if self._guardado_fallido:
            pregunta = QMessageBox(self)
            pregunta.setObjectName("confirmar_descartar_entrada")
            pregunta.setWindowTitle("Cambios sin guardar")
            pregunta.setText("El último cambio sigue abierto en este editor.")
            pregunta.setInformativeText("El borrador conserva su último guardado. ¿Descartar lo que escribiste?")
            descartar = pregunta.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
            descartar.setObjectName("descartar_entrada_boton")
            continuar = pregunta.addButton("Seguir editando", QMessageBox.ButtonRole.RejectRole)
            pregunta.setDefaultButton(continuar)
            pregunta.exec()
            if pregunta.clickedButton() is not descartar:
                return
            self._guardado_fallido = False
        super().reject()

    def _detalle_error(self, exc: Exception) -> str:
        return str(exc)

    def _guardar(self) -> bool:
        raise NotImplementedError


class EditorPersona(_Editor):
    def __init__(
        self, fecha: date, guardar: Callable[[Persona], None], parent: QWidget | None = None,
    ):
        super().__init__("Agregar persona", "guardar_persona", parent)
        self.guardar = guardar
        self.identidad = str(uuid4())
        campos = QFormLayout()
        self.nombre = QLineEdit()
        self.nombre.setObjectName("persona_nombre")
        self.nombre.setAccessibleName("Nombre visible")
        self.rol = QComboBox()
        self.rol.setObjectName("persona_rol")
        self.rol.setAccessibleName("Rol")
        self.rol.addItem("Empleado", Rol.EMPLEADO.value)
        self.rol.addItem("Propietario", Rol.PROPIETARIO.value)
        self.desde = _campo_fecha(fecha, "persona_desde", "Inicio de actividad")
        self.etiqueta = QLineEdit()
        self.etiqueta.setObjectName("persona_etiqueta")
        self.etiqueta.setAccessibleName("Etiqueta para distinguir homónimos")
        campos.addRow("&Nombre visible", self.nombre)
        campos.addRow("&Rol", self.rol)
        campos.addRow("Inicio de &actividad", self.desde)
        campos.addRow("&Etiqueta (opcional)", self.etiqueta)
        self.contenido.addLayout(campos)
        self._finalizar_formulario()
        self.nombre.setFocus()

    def _guardar(self) -> bool:
        nombre = self.nombre.text().strip()
        if not nombre:
            raise _EntradaInvalida("Escribí un nombre visible.", self.nombre)
        etiqueta = self.etiqueta.text().strip() or self.identidad[:8]
        persona = Persona(nombre, Rol(self.rol.currentData()), self.desde.date().toPython(),
                          etiqueta=etiqueta, id=self.identidad)
        self.guardar(persona)
        return True


class _Extremo(QWidget):
    def __init__(self, fecha: date, nombre: str, etiqueta: str, minuto: int | None):
        super().__init__()
        self.etiqueta = etiqueta
        valor = fecha_hora_local(minuto) if minuto is not None else None
        self.fecha = _campo_fecha(valor.date() if valor else fecha, nombre + "_fecha", f"Fecha del {etiqueta}")
        self.hora = QTimeEdit(QTime(valor.hour, valor.minute) if valor else QTime(0, 0))
        self.hora.setDisplayFormat("HH:mm")
        self.hora.setObjectName(nombre + "_hora")
        self.hora.setAccessibleName(f"Hora del {etiqueta}")
        self.ocurrencia = QComboBox()
        self.ocurrencia.setObjectName(nombre + "_ocurrencia")
        self.ocurrencia.setAccessibleName(f"Ocurrencia de la hora del {etiqueta}")
        self.ocurrencia.addItem("Elegí ocurrencia", None)
        self.ocurrencia.addItem("Primera ocurrencia", 0)
        self.ocurrencia.addItem("Segunda ocurrencia", 1)
        self.fecha.dateChanged.connect(self._actualizar_ocurrencia)
        self.hora.timeChanged.connect(self._actualizar_ocurrencia)

        fila = QHBoxLayout(self)
        fila.setContentsMargins(0, 0, 0, 0)
        fila.addWidget(self.fecha)
        fila.addWidget(self.hora)
        fila.addWidget(self.ocurrencia)
        fila.addStretch()
        self._actualizar_ocurrencia()
        if valor and not self.ocurrencia.isHidden():
            self.ocurrencia.setCurrentIndex(valor.fold + 1)

    def _civil(self) -> tuple[date, time]:
        return self.fecha.date().toPython(), self.hora.time().toPython()

    def _actualizar_ocurrencia(self) -> None:
        self.ocurrencia.setVisible(_hora_repetida(*self._civil()))
        self.ocurrencia.setCurrentIndex(0)

    def minuto(self) -> int:
        if not self.fecha.hasAcceptableInput():
            raise _EntradaInvalida(f"Revisá la fecha del {self.etiqueta}.", self.fecha)
        if not self.hora.hasAcceptableInput():
            raise _EntradaInvalida(f"Revisá la hora del {self.etiqueta}.", self.hora)
        if not self.ocurrencia.isHidden() and self.ocurrencia.currentData() is None:
            raise _EntradaInvalida(f"Esta hora del {self.etiqueta} tiene dos ocurrencias.",
                                  self.ocurrencia)
        try:
            return minuto_local(*self._civil(), ocurrencia=self.ocurrencia.currentData())
        except ValueError as exc:
            raise _EntradaInvalida(f"{exc} Revisá el {self.etiqueta}.", self.hora) from exc


class _Bloque(QGroupBox):
    def __init__(self, fecha: date, numero: int, bloque: Intervalo | None, fijado: bool):
        super().__init__(f"Bloque {numero}")
        prefijo = f"bloque_{numero}"
        self.inicio = _Extremo(fecha, prefijo + "_inicio", f"inicio del bloque {numero}",
                              bloque.inicio if bloque else None)
        self.fin = _Extremo(fecha, prefijo + "_fin", f"fin del bloque {numero}",
                           bloque.fin if bloque else None)
        self.fijado = QCheckBox("Fijar este bloque")
        self.fijado.setObjectName(prefijo + "_fijado")
        self.fijado.setAccessibleName(f"Fijar bloque {numero}")
        self.fijado.setChecked(fijado)
        self.quitar = QPushButton("Quitar bloque")
        self.quitar.setObjectName(prefijo + "_quitar")
        self.quitar.setAccessibleName(f"Quitar bloque {numero}")
        self.valor_fijado = texto_bloque(bloque, fecha) if fijado and bloque is not None else None
        self.fijado.toggled.connect(self._mostrar_proteccion)
        campos = QFormLayout(self)
        campos.addRow("Inicio", self.inicio)
        campos.addRow("Fin", self.fin)
        acciones = QHBoxLayout()
        acciones.addWidget(self.fijado)
        acciones.addWidget(self.quitar)
        acciones.addStretch()
        campos.addRow(acciones)
        self._mostrar_proteccion(fijado)

    def _mostrar_proteccion(self, fijado: bool) -> None:
        protegido = self.valor_fijado is not None and fijado
        edicion_permitida = not protegido
        self.inicio.setEnabled(edicion_permitida)
        self.fin.setEnabled(edicion_permitida)
        self.quitar.setEnabled(edicion_permitida)
        texto = f"Bloque fijado · {self.valor_fijado}" if protegido else "Fijar este bloque"
        self.fijado.setText(texto)
        self.fijado.setAccessibleName(f"{self.title()}. {texto}")

    def intervalo(self) -> Intervalo:
        inicio, fin = self.inicio.minuto(), self.fin.minuto()
        try:
            return Intervalo(inicio, fin)
        except ValueError as exc:
            raise _EntradaInvalida(
                f"El fin del {self.title().lower()} debe ser posterior al inicio. "
                "Si termina después de medianoche, elegí la fecha siguiente.",
                self.fin.fecha,
            ) from exc


class EditorCasilla(_Editor):
    def __init__(
        self, persona: Persona, fecha: date, casilla: Casilla | None,
        fijaciones: Collection[Fijacion], guardar: Callable[[tuple[Edicion, ...]], None],
        parent: QWidget | None = None,
    ):
        super().__init__("Editar casilla", "guardar_casilla", parent)
        self.persona = persona
        self.fecha = fecha
        self.clave = persona.id, fecha
        self.casilla_inicial = casilla
        self.fijaciones = frozenset(f for f in fijaciones if f.clave == self.clave)
        self.guardar = guardar
        self.bloques: list[_Bloque] = []
        self.numero_bloque = 0

        encabezado = QLabel(f"{persona.distintivo}\nFecha operativa {fecha:%d/%m/%Y}")
        encabezado.setTextFormat(Qt.TextFormat.PlainText)
        encabezado.setWordWrap(True)
        self.contenido.addWidget(encabezado)
        self.estado = QComboBox()
        self.estado.setObjectName("casilla_estado")
        self.estado.setAccessibleName("Estado de la casilla")
        for estado, etiqueta in ETIQUETAS_ESTADO.items():
            self.estado.addItem(etiqueta, estado.value)
        if casilla:
            self.estado.setCurrentIndex(self.estado.findData(casilla.estado.value))
        self.fijada = QCheckBox("Fijar toda la casilla")
        self.fijada.setObjectName("casilla_fijada")
        self.fijada.setChecked(Fijacion(self.clave) in self.fijaciones)
        campos = QFormLayout()
        campos.addRow("&Estado", self.estado)
        campos.addRow(self.fijada)
        self.contenido.addLayout(campos)

        self.horarios = QScrollArea()
        self.horarios.setWidgetResizable(True)
        self.horarios.setAccessibleName("Bloques de la jornada")
        panel = QWidget()
        self.filas = QVBoxLayout(panel)
        self.filas.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.horarios.setWidget(panel)
        self.contenido.addWidget(self.horarios)
        self.agregar = QPushButton("&Agregar bloque")
        self.agregar.setObjectName("agregar_bloque")
        self.agregar.clicked.connect(self._agregar_y_enfocar)
        self.contenido.addWidget(self.agregar)
        if casilla and casilla.jornada:
            for bloque in casilla.jornada.bloques:
                self._agregar_bloque(bloque)
        self.estado.currentIndexChanged.connect(self._actualizar_campos)
        self.fijada.toggled.connect(self._actualizar_campos)
        self._actualizar_campos()
        self._finalizar_formulario()
        self.resize(570, 420 if self._es_trabajo() else 230)
        (self.estado if self.estado.isEnabled() else self.fijada).setFocus()

    def _es_trabajo(self) -> bool:
        return self.estado.currentData() == EstadoCasilla.TRABAJO.value

    def _actualizar_campos(self) -> None:
        es_trabajo = self._es_trabajo()
        if es_trabajo and not self.bloques:
            self._agregar_bloque()
        self.horarios.setVisible(es_trabajo)
        self.agregar.setVisible(es_trabajo)
        fija = Fijacion(self.clave) in self.fijaciones and self.fijada.isChecked()
        self.estado.setEnabled(not fija)
        self.horarios.setEnabled(not fija)
        self.agregar.setEnabled(not fija)
        self.fijada.setText("Toda la casilla está fijada" if fija else "Fijar toda la casilla")

    def _agregar_bloque(self, valor: Intervalo | None = None) -> _Bloque:
        self.numero_bloque += 1
        fijado = valor is not None and Fijacion(self.clave, valor) in self.fijaciones
        fila = _Bloque(self.fecha, self.numero_bloque, valor, fijado)
        fila.quitar.clicked.connect(lambda: self._quitar_bloque(fila))
        self.bloques.append(fila)
        self.filas.addWidget(fila)
        return fila

    def _agregar_y_enfocar(self) -> None:
        fila = self._agregar_bloque()
        self.horarios.ensureWidgetVisible(fila)
        fila.inicio.fecha.setFocus()

    def _quitar_bloque(self, fila: _Bloque) -> None:
        self.bloques.remove(fila)
        self.filas.removeWidget(fila)
        if self._campo_con_error is not None and fila.isAncestorOf(self._campo_con_error):
            self._campo_con_error = None
        fila.hide()
        fila.deleteLater()
        self.agregar.setFocus()

    def _armar_casilla(self) -> tuple[Casilla, set[Fijacion]]:
        estado = EstadoCasilla(self.estado.currentData())
        valores: list[Intervalo] = []
        fijaciones = {Fijacion(self.clave)} if self.fijada.isChecked() else set()
        if estado is EstadoCasilla.TRABAJO:
            if not self.bloques:
                raise _EntradaInvalida("Agregá al menos un bloque de trabajo.", self.agregar)
            for fila in self.bloques:
                bloque = fila.intervalo()
                valores.append(bloque)
                if fila.fijado.isChecked():
                    fijaciones.add(Fijacion(self.clave, bloque))
            if not self.persona.activa(self.fecha):
                raise _EntradaInvalida("La persona está fuera de actividad en esta fecha.", self.estado)
            try:
                jornada = self.persona.jornada(self.fecha, tuple(valores))
            except ValueError as exc:
                ordenados = sorted(zip(valores, self.bloques), key=lambda par: par[0])
                for (primero, fila_a), (segundo, fila_b) in pairwise(ordenados):
                    if primero.interseccion(segundo):
                        raise _EntradaInvalida(
                            f"{fila_a.title()} y {fila_b.title().lower()} se superponen. "
                            "Revisá sus horas de inicio y fin.", fila_b.inicio.hora,
                        ) from exc
                raise
        else:
            jornada = None
        return Casilla(*self.clave, estado, jornada), fijaciones

    def _confirmar_desfijar(self, fijaciones: list[Fijacion]) -> bool:
        detalle = "\n".join(texto_bloque(f.bloque, self.fecha) if f.bloque else "Toda la casilla"
                            for f in fijaciones)
        mensaje = QMessageBox(self)
        mensaje.setObjectName("confirmar_desfijar")
        mensaje.setWindowTitle("Desfijar horario")
        mensaje.setTextFormat(Qt.TextFormat.PlainText)
        mensaje.setText(f"¿Desfijar estos valores de {self.persona.distintivo} el {self.fecha:%d/%m/%Y}?")
        mensaje.setInformativeText(detalle)
        confirmar = mensaje.addButton("Desfijar", QMessageBox.ButtonRole.AcceptRole)
        confirmar.setObjectName("confirmar_desfijar_boton")
        cancelar = mensaje.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        mensaje.setDefaultButton(cancelar)
        mensaje.exec()
        return mensaje.clickedButton() is confirmar

    def _guardar(self) -> bool:
        casilla, nuevas = self._armar_casilla()
        if casilla.estado is EstadoCasilla.SIN_ASIGNAR:
            if nuevas:
                raise _EntradaInvalida("Elegí un valor asignado antes de fijar la casilla.", self.estado)
            if self.casilla_inicial is None:
                return True
        quitar = sorted(self.fijaciones - nuevas, key=lambda f: f.alcance)
        if quitar and not self._confirmar_desfijar(quitar):
            return False
        ediciones = [Edicion(self.clave, f, quitar=True) for f in quitar]
        if self.casilla_inicial != casilla:
            ediciones.append(Edicion.casilla(casilla))
        ediciones.extend(Edicion(self.clave, f)
                         for f in sorted(nuevas - self.fijaciones, key=lambda f: f.alcance))
        if ediciones:
            self.guardar(tuple(ediciones))
        return True

    def _detalle_error(self, exc: Exception) -> str:
        if isinstance(exc, CambioProtegido):
            return str(exc).replace(str(self.clave), f"la casilla del {self.fecha:%d/%m/%Y}")
        return super()._detalle_error(exc)
