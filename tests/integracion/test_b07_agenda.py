"""Recorrido semanal y composición offline, independientes de Qt."""

from dataclasses import replace
from datetime import UTC, date, datetime, time

import pytest

from heladeria.aplicacion.agenda import ErrorPersistencia, PresenciaEntrante
from heladeria.aplicacion.horarios import ConfirmacionRechazada, ContextoManual, Edicion, SolicitudConfirmacion
from heladeria.dominio.disponibilidad import Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.reglas import ClaseRegla, MetaMinutos, Regla, Vigencia
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.infraestructura.agenda import abrir_agenda
from heladeria.infraestructura.base import Modo, abrir_base
from heladeria.infraestructura.repositorios import guardar_persona, guardar_reglas
from heladeria.validacion import Estado, ReglasValidacion
from heladeria.validacion.autorizaciones import Autorizaciones, ReglaFisica


DOMINGO = date(2027, 1, 31)
LUNES = date(2027, 2, 1)
MARTES = date(2027, 2, 2)
A = Persona("Demo Alba", Rol.EMPLEADO, DOMINGO, id="A")


def reloj():
    return datetime(2027, 1, 30, 2, 30, tzinfo=UTC)


def tramo(inicio, entrada, fin, salida):
    return Intervalo(minuto_local(inicio, entrada), minuto_local(fin, salida))


def franco(fecha=LUNES):
    return Casilla(A.id, fecha, EstadoCasilla.FRANCO_ROTATIVO)


def solicitud(b, desde=LUNES, hasta=MARTES):
    return SolicitudConfirmacion("intento-demo", b.id, b.generacion, desde, hasta)


def editar(agenda, *casillas):
    b = agenda.abrir_borrador()
    return agenda.autosalvar(b.id, b.generacion, *(Edicion.casilla(c) for c in casillas))


def test_T05_T21_semana_nueva_muestra_cola_nocturna_y_nombre_congelado(tmp_path):
    noche = tramo(DOMINGO, time(19), LUNES, time(1))
    cierre = Casilla(A.id, DOMINGO, EstadoCasilla.TRABAJO, A.jornada(DOMINGO, (noche,)))
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as agenda:
        assert agenda.hoy() == date(2027, 1, 29)
        configuracion = agenda.alta(A)
        assert agenda.alta(A) == configuracion
        with pytest.raises(ValueError, match="ID"):
            agenda.alta(replace(A, nombre="Demo Improcedente"))
        b = editar(agenda, cierre)
        revision = agenda.confirmar(solicitud(b, DOMINGO, LUNES))
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, replace(A, nombre="Demo Renombrada"))
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as agenda:
        semana_anterior = agenda.cargar_semana(DOMINGO)
        [fila] = semana_anterior.filas
        domingo = fila.celdas[-1]
        assert fila.persona_id == A.id
        assert domingo.etiqueta == fila.etiqueta == A.distintivo
        assert domingo.desfases == ((-180, -180),)
        assert domingo.origen == revision
        assert domingo.casilla.jornada.minutos == 360
        [fila_siguiente] = agenda.cargar_semana(LUNES).filas
        lunes = fila_siguiente.celdas[0]
        assert fila_siguiente.persona_id == A.id
        assert lunes.casilla is None
        assert lunes.entrantes == (
            PresenciaEntrante(DOMINGO, tramo(LUNES, time(0), LUNES, time(1)), (-180, -180)),
        )


def test_T07_regla_tipificada_de_indisponibilidad_rechaza_la_cola_en_un_franco(tmp_path):
    permiso = ReglaFisica.indisponible("permiso-demo", Indisponibilidad.dia_completo(A.id, LUNES))

    def resolver_demo(_estado, desde, _hasta, _calendario):
        autorizaciones = Autorizaciones(fisicas=(permiso,)) if desde == LUNES else Autorizaciones()
        return ContextoManual(ReglasValidacion(autorizaciones=autorizaciones), True)

    noche = tramo(DOMINGO, time(19), LUNES, time(1))
    cierre = Casilla(A.id, DOMINGO, EstadoCasilla.TRABAJO, A.jornada(DOMINGO, (noche,)))
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj, resolver_demo=resolver_demo) as agenda:
        agenda.alta(A)
        domingo = editar(agenda, cierre)
        revision = agenda.confirmar(replace(solicitud(domingo, DOMINGO, LUNES), intento="vecino"))
        lunes = editar(agenda, franco())
        vista = agenda.cargar_semana(LUNES, lunes.id)
        assert vista.filas[0].celdas[0].casilla == franco()
        assert vista.borrador == lunes
        peticion = solicitud(lunes)
        informe = agenda.previsualizar(peticion)
        assert informe.estado is Estado.INCUMPLE
        [hallazgo] = informe.hallazgos
        assert hallazgo.persona_id == A.id
        assert hallazgo.fecha == LUNES
        assert hallazgo.franja == tramo(LUNES, time(0), LUNES, time(1))
        with pytest.raises(ConfirmacionRechazada):
            agenda.confirmar(peticion)
        assert agenda.cargar_semana(LUNES).estado.vigente == revision


def test_T39_reglas_sinteticas_se_limitaron_al_almacen_demo(tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as agenda:
        agenda.alta(A)
        b = editar(agenda, franco())
        assert agenda.confirmar(solicitud(b))
        demo = agenda.cargar_semana(LUNES)
        assert not demo.pendientes_configuracion
    with abrir_agenda(tmp_path, "REAL", reloj=reloj) as agenda:
        real = agenda.cargar_semana(LUNES)
        assert not real.filas
        assert real.pendientes_configuracion
        assert real.estado.conjunto != demo.estado.conjunto
        persona_real_de_prueba = replace(A, id="otra-identidad")
        agenda.alta(persona_real_de_prueba)
        b = editar(agenda, replace(franco(), persona_id=persona_real_de_prueba.id))
        with pytest.raises(ConfirmacionRechazada) as error:
            agenda.confirmar(solicitud(b))
        assert error.value.informe.estado is Estado.FALTAN_DATOS
        assert agenda.cargar_semana(LUNES, b.id).borrador == b
        assert agenda.cargar_semana(LUNES).estado.vigente is None
    with pytest.raises(ValueError, match="sintético"):
        with abrir_agenda(tmp_path, "REAL", reloj=reloj, resolver_demo=lambda *_: None):
            pytest.fail("Se habilitó un resolvedor sintético para el almacén real.")


def test_perfil_demo_libre_no_omite_una_regla_persistida_desconocida(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        guardar_reglas(con, A.id, (
            Regla("meta", 1, Vigencia(DOMINGO), MetaMinutos(60, ClaseRegla.OBLIGATORIA)),
        ))
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as agenda:
        b = editar(agenda, franco())
        informe = agenda.previsualizar(solicitud(b))
        assert informe.estado is Estado.FALTAN_DATOS
        assert {h.regla for h in informe.hallazgos} == {"reglas"}


def test_T35_error_de_guardado_tiene_resultado_explicito_y_preserva_el_borrador(tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as agenda:
        agenda.alta(A)
        guardado = editar(agenda, franco())
    with abrir_base(tmp_path, Modo.DEMO) as con:
        con.execute("""
            CREATE TRIGGER fallo BEFORE INSERT ON draft_change
            BEGIN SELECT RAISE(ABORT, 'simulación SQLite'); END
        """)
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as agenda:
        edicion = Edicion.casilla(replace(franco(), estado=EstadoCasilla.FRANCO_FIJO))
        with pytest.raises(ErrorPersistencia, match="Reintentá"):
            agenda.autosalvar(guardado.id, guardado.generacion, edicion)
        estado_visible = agenda.cargar_semana(LUNES).estado
        with pytest.raises(ErrorPersistencia, match="Reintentá"):
            agenda.autosalvar_en_nuevo(estado_visible, edicion)
        assert agenda.borradores() == (guardado,)
        semana = agenda.cargar_semana(LUNES, guardado.id)
        assert semana.borrador == guardado
        assert semana.filas[0].celdas[0].casilla == franco()
        assert agenda.cargar_semana(LUNES).estado.vigente is None
