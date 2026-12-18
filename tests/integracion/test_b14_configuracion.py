"""Configuración versionada B14, habilitación real y aislamiento del ejemplo B18."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from heladeria.aplicacion.horarios import ConflictoRevision
from heladeria.dominio.personas import Persona, Rol
from heladeria.infraestructura.agenda import abrir_agenda
from heladeria.infraestructura.base import Modo

LUNES = date(2030, 4, 1)


def test_ejemplo_solo_en_demo_vacia(tmp_path):
    with abrir_agenda(tmp_path, Modo.REAL) as agenda:
        with pytest.raises(ValueError, match="demostración"):
            agenda.configuracion.cargar_ejemplo(LUNES)
        assert not agenda.cargar_semana(LUNES).filas
    with abrir_agenda(tmp_path, Modo.DEMO) as agenda:
        agenda.configuracion.cargar_ejemplo(LUNES)
        carga = agenda.configuracion.leer(LUNES)
        assert len(carga.personas) == 6
        assert len(carga.perfil.individuales) == 6
        with pytest.raises(ValueError, match="vacío"):
            agenda.configuracion.cargar_ejemplo(LUNES)
        assert carga == agenda.configuracion.leer(LUNES)
    with abrir_agenda(tmp_path, Modo.DEMO) as agenda:
        assert agenda.configuracion.leer(LUNES) == carga


def test_versiones_adyacentes_obsolescencia_e_identidad(tmp_path):
    with abrir_agenda(tmp_path, Modo.DEMO) as agenda:
        config = agenda.configuracion
        config.cargar_ejemplo(LUNES)
        inicio = config.leer(LUNES)
        fecha = LUNES + timedelta(days=2)
        perfil = replace(inicio.perfil, feriados=(fecha,))
        config.guardar(inicio.estado, fecha, perfil)
        assert config.leer(LUNES).perfil == inicio.perfil
        assert config.leer(fecha).perfil == perfil
        with pytest.raises(ConflictoRevision):
            config.guardar(inicio.estado, fecha, inicio.perfil)
        agenda.alta(Persona("Nueva", Rol.EMPLEADO, fecha))
        assert config.leer(fecha).perfil == perfil
        ficha = replace(inicio.personas[0], nombre="Corregido", hasta=fecha)
        config.editar_persona(config.leer(fecha).estado, ficha)
        assert ficha in config.leer(fecha).personas
        assert config.leer(fecha).perfil == perfil


def test_T39_perfil_no_habilita_reglas_desconocidas_y_fechas_conflictivas(tmp_path):
    from heladeria.aplicacion.configuracion import ejemplo
    from heladeria.dominio.configuracion import Apertura, RevisionLaboral, Tramo
    from heladeria.dominio.reglas import DatoPendiente

    personas, datos = ejemplo(LUNES)
    perfil = datos.version(LUNES).perfil
    with abrir_agenda(tmp_path, Modo.REAL) as agenda:
        for persona in personas:
            agenda.alta(persona)
        config = agenda.configuracion
        config.guardar(config.leer(LUNES).estado, LUNES, perfil)
        assert "laboral" in agenda.cargar_semana(LUNES).pendientes_configuracion[0]
        revision = RevisionLaboral("Sintético", "Guion T39", "Control", agenda.hoy(),
                                  tuple(p.id for p in personas), True)
        config.guardar(config.leer(LUNES).estado, LUNES, perfil, revision)
        assert "todavía no se puede" in agenda.cargar_semana(LUNES).pendientes_configuracion[0]
        aprobada = replace(revision, obligaciones_sin_soporte=False)
        config.guardar(config.leer(LUNES).estado, LUNES, perfil, aprobada)
        assert not agenda.cargar_semana(LUNES).pendientes_configuracion
        conflicto = replace(perfil, feriados=(LUNES, LUNES + timedelta(days=1)), aperturas=(
            *perfil.aperturas, Apertura("Feriado", Tramo("17:00", "22:00")), Apertura("Víspera", None)))
        config.guardar(config.leer(LUNES).estado, LUNES, conflicto, aprobada)
        with pytest.raises(DatoPendiente, match="incompatible"):
            config.resolver_busqueda(config.leer(LUNES).estado, LUNES, LUNES + timedelta(days=7), None)
        assert "incompatible" in agenda.cargar_semana(LUNES).pendientes_configuracion[0]


def test_T35_alta_integral_atomica_y_solicitud_con_rol_incorrecto(tmp_path, monkeypatch):
    from heladeria.dominio.configuracion import Individual, Solicitud, TipoSolicitud, Tramo
    from heladeria.aplicacion.agenda import ErrorPersistencia

    persona = Persona("Demo Sol", Rol.EMPLEADO, LUNES)
    reglas = Individual(persona.id, (), (), None, None, None)
    with abrir_agenda(tmp_path, Modo.REAL) as agenda:
        config = agenda.configuracion
        base = config.leer(LUNES)
        original = agenda.almacen.guardar_datos

        def fallar(datos):
            original(datos)
            raise ErrorPersistencia("Simulación de fallo")

        with monkeypatch.context() as m:
            m.setattr(agenda.almacen, "guardar_datos", fallar)
            with pytest.raises(ErrorPersistencia):
                config.guardar_ficha(base.estado, LUNES, persona, reglas, nueva=True)
        assert config.leer(LUNES) == base
        config.guardar_ficha(base.estado, LUNES, persona, reglas, nueva=True)
        creada = config.leer(LUNES)
        with pytest.raises(ConflictoRevision):
            config.guardar_ficha(base.estado, LUNES, persona, reglas, nueva=True)
        with pytest.raises(ValueError, match="propietario"):
            config.solicitudes(creada.estado, (Solicitud(persona.id, LUNES, TipoSolicitud.COMPROMISO,
                                                        Tramo("18:00", "00:00+1")),))
        assert config.leer(LUNES) == creada


def test_T07_T12_licencia_fijo_conflictivo_y_permiso_civil_con_cola(tmp_path):
    from heladeria.dominio.configuracion import Solicitud, TipoSolicitud
    from heladeria.dominio.tiempo import dia_civil

    martes = LUNES + timedelta(days=1)
    with abrir_agenda(tmp_path, Modo.DEMO) as agenda:
        config = agenda.configuracion
        config.cargar_ejemplo(LUNES)
        base = config.leer(LUNES)
        persona = next(i.persona_id for i in base.perfil.individuales if i.fijos == (1,))
        config.ausencia(persona, martes, base.estado)
        assert "coincidencia" in agenda.cargar_semana(LUNES).pendientes_configuracion[0]
        config.solicitudes(config.leer(LUNES).estado, (Solicitud(persona, martes, TipoSolicitud.DIA_CIVIL),))
        insumos = config.resolver_busqueda(config.leer(LUNES).estado, LUNES, LUNES + timedelta(days=7), None)
        assert any(f.persona_id == persona and f.franja == dia_civil(martes)
                   for f in insumos.reglas.autorizaciones.fisicas)
