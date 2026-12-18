"""Circuito manual B06 con personas, reglas y tiempos sintéticos."""

import json
import sqlite3
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from textwrap import dedent

import pytest

from heladeria.aplicacion.horarios import (
    CambioProtegido, ConflictoRevision, ConfirmacionRechazada, ContextoManual, Edicion, Fijacion,
    Horarios, SolicitudConfirmacion,
)
from heladeria.dominio.disponibilidad import Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, dia_civil, minuto_local
from heladeria.infraestructura import base
from heladeria.infraestructura.asignaciones import asignacion_por_id, guardar_asignacion
from heladeria.infraestructura.base import Modo, abrir_base
from heladeria.infraestructura.horarios import HorariosSQLite
from heladeria.infraestructura.repositorios import guardar_persona
from heladeria.validacion import Estado, ReglasValidacion
from heladeria.validacion.autorizaciones import Autorizaciones, ReglaFisica
from heladeria.validacion.cobertura import Cobertura, Demanda

DIA = date(2027, 1, 31)
SIG = DIA + timedelta(days=1)
FIN = SIG + timedelta(days=1)
A = Persona("Demo Sol", Rol.EMPLEADO, DIA, id="A")
AHORA = datetime(2027, 1, 29, tzinfo=UTC)
CLAVE = A.id, DIA


def trabajo(fecha, *bloques):
    return Casilla(A.id, fecha, EstadoCasilla.TRABAJO, A.jornada(fecha, bloques))


def franco(fecha=DIA, estado=EstadoCasilla.FRANCO_FIJO):
    return Casilla(A.id, fecha, estado)


def tramo(fecha, inicio, fin, salida=None):
    return Intervalo(minuto_local(fecha, time(*inicio)), minuto_local(salida or fecha, time(*fin)))


def manual(con, reglas=ReglasValidacion(), reloj=lambda: AHORA, completos=True):
    return Horarios(HorariosSQLite(con), lambda *_: ContextoManual(reglas, completos), reloj)


def editar(servicio, *casillas):
    b = servicio.abrir_borrador()
    return servicio.autosalvar(b.id, b.generacion, *(Edicion.casilla(c) for c in casillas))


def intento(b, id="intento", desde=DIA, hasta=SIG):
    return SolicitudConfirmacion(id, b.id, b.generacion, desde, hasta)


def test_T19_reabrir_hueco_de_diez_minutos_corregir_y_publicar(tmp_path):
    objetivo = tramo(DIA, (18, 0), (19, 0))
    corto = tramo(DIA, (18, 0), (18, 50))
    reglas = ReglasValidacion(cobertura=(Cobertura(dia_civil(DIA), (
        Demanda("sin demanda inicial", DIA, Intervalo(dia_civil(DIA).inicio, objetivo.inicio), 0, 0),
        Demanda("mínimo-demo", DIA, objetivo, 1, 1),
        Demanda("sin demanda final", DIA, Intervalo(objetivo.fin, dia_civil(DIA).fin), 0, 0),
    ), True),))
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        inicial = manual(con)
        revision = inicial.confirmar(intento(editar(inicial, franco()), "inicial"))
        servicio = manual(con, reglas)
        b = editar(servicio, trabajo(DIA, corto))
        assert servicio.vigente()[1].casillas[CLAVE] == franco()
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con, reglas)
        assert servicio.borradores() == (b,)
        assert servicio.recuperar(b.id)[1].casillas[CLAVE] == trabajo(DIA, corto)
        assert servicio.previsualizar(intento(b)).estado is Estado.INCUMPLE
        with pytest.raises(ConfirmacionRechazada) as error:
            servicio.confirmar(intento(b))
        assert {h.franja for h in error.value.informe.hallazgos} == {Intervalo(corto.fin, objetivo.fin)}
        assert servicio.vigente()[0] == revision
        b = servicio.autosalvar(b.id, b.generacion, Edicion.casilla(trabajo(DIA, objetivo)))
        nueva = servicio.confirmar(intento(b))
        assert servicio.historico(revision).casillas == {CLAVE: franco()}
        assert servicio.vigente()[1].casillas == {CLAVE: trabajo(DIA, objetivo)}
        assert nueva != revision
        assert servicio.borradores() == ()


@pytest.mark.parametrize("reglas,completos", [(None, True), (ReglasValidacion(), False)])
def test_datos_pendientes_impiden_publicar(tmp_path, reglas, completos):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con, reglas, completos=completos)
        b = editar(servicio, franco())
        with pytest.raises(ConfirmacionRechazada) as error:
            servicio.confirmar(intento(b))
        assert error.value.informe.estado is Estado.FALTAN_DATOS
        assert servicio.recuperar(b.id)[0] == b
        assert servicio.vigente()[0] is None


def test_T05_publicacion_parcial_preserva_y_valida_el_vecino_efectivo(tmp_path):
    noche = tramo(DIA, (19, 0), (1, 0), SIG)
    vecino = trabajo(DIA, noche)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        rev = servicio.confirmar(intento(editar(servicio, vecino), "domingo"))
        b = editar(servicio, franco(), franco(SIG))
        # La propuesta exterior de quitar el turno dominical no puede ocultar su cola.
        permiso = ReglaFisica.indisponible("permiso", Indisponibilidad.dia_completo(A.id, SIG))
        restringido = manual(con, ReglasValidacion(autorizaciones=Autorizaciones(fisicas=(permiso,))))
        with pytest.raises(ConfirmacionRechazada) as error:
            restringido.confirmar(intento(b, desde=SIG, hasta=FIN))
        assert error.value.informe.hallazgos[0].franja == tramo(SIG, (0, 0), (1, 0))
        nueva = servicio.confirmar(intento(b, desde=SIG, hasta=FIN))
        assert servicio.vigente()[1].casillas == {CLAVE: vecino, (A.id, SIG): franco(SIG)}
        assert HorariosSQLite(con).presentado(nueva, *CLAVE)[1] == rev
        assert vecino.jornada.minutos == 360
        [restante] = servicio.borradores()
        assert restante.base == nueva
        assert servicio.recuperar(restante.id)[1].casillas[CLAVE] == franco()


def test_T40_deshacer_lote_rehacer_y_descartar_rama(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        b = editar(servicio, franco(), franco(SIG))
        viejo = b
        b = servicio.deshacer(b.id, b.generacion)
        assert servicio.recuperar(b.id)[1].casillas == {}
        with pytest.raises(ConflictoRevision):
            servicio.rehacer(viejo.id, viejo.generacion)
        b = servicio.rehacer(b.id, b.generacion)
        assert len(servicio.recuperar(b.id)[1].casillas) == 2
        b = servicio.deshacer(b.id, b.generacion)
        b = servicio.autosalvar(b.id, b.generacion, Edicion.casilla(franco(SIG)))
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        assert servicio.recuperar(b.id)[1].casillas == {(A.id, SIG): franco(SIG)}
        with pytest.raises(ValueError, match="No hay más"):
            servicio.rehacer(b.id, b.generacion)
        assert servicio.vigente()[1].casillas == {}


def test_T35_dos_borradores_y_reintento_idempotente_tras_reapertura(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        uno = editar(servicio, franco())
        dos = editar(servicio, franco(estado=EstadoCasilla.FRANCO_ROTATIVO))
        solicitud = intento(uno)
        rev = servicio.confirmar(solicitud)
        with pytest.raises(ConflictoRevision, match="vigente"):
            servicio.confirmar(intento(dos, "otro"))
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        assert servicio.confirmar(solicitud) == rev
        with pytest.raises(ConflictoRevision, match="intento"):
            servicio.confirmar(intento(dos))
        assert con.execute("SELECT count(*) FROM schedule_event").fetchone() == (1,)
        assert servicio.borradores() == (dos,)


def test_T09_T40_configuracion_obsoleta_e_historial_preserva_nombre(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        primera = guardar_persona(con, A)
        servicio = manual(con)
        rev = servicio.confirmar(intento(editar(servicio, franco()), "anterior"))
        cambio = editar(servicio, franco(estado=EstadoCasilla.FRANCO_ROTATIVO))
        actual = guardar_persona(con, replace(A, nombre="Demo Renombrada"))
        with pytest.raises(ConflictoRevision, match="insumos"):
            servicio.confirmar(intento(cambio))
        assert servicio.evaluar_vigente(DIA, SIG).estado is Estado.CUMPLE
        cambio = servicio.revisar_configuracion(cambio.id, cambio.generacion)
        otra = servicio.confirmar(intento(cambio))
        almacen = HorariosSQLite(con)
        assert almacen.presentado(rev, *CLAVE)[0].etiqueta_visible == A.distintivo
        assert almacen.presentado(otra, *CLAVE)[0].etiqueta_visible == replace(A, nombre="Demo Renombrada").distintivo
        anteriores = con.execute("SELECT config_id FROM schedule_revision WHERE id = ?", (rev,)).fetchone()
        assert anteriores == (primera,)
        config, captura, digest = con.execute(
            "SELECT config_id, snapshot_json, digest FROM schedule_revision WHERE id = ?", (otra,)
        ).fetchone()
        assert config == actual == json.loads(captura)["configuracion"]
        assert sha256(captura.encode()).hexdigest() == digest


@pytest.mark.parametrize("bloque_individual", [False, True])
def test_T17_fijacion_persiste_y_desbloqueo_es_explicito(tmp_path, bloque_individual):
    primero = tramo(DIA, (12, 0), (14, 0))
    segundo = tramo(DIA, (18, 0), (20, 0))
    trabajo_partido = trabajo(DIA, primero, segundo)
    fijacion = Fijacion(CLAVE, primero if bloque_individual else None)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        b = servicio.abrir_borrador()
        b = servicio.autosalvar(b.id, b.generacion, Edicion.casilla(trabajo_partido),
                               Edicion(CLAVE, fijacion))
        rev = servicio.confirmar(intento(b, "fijada"))
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        b = servicio.abrir_borrador()
        assert fijacion in servicio.vigente()[1].fijaciones
        with pytest.raises(CambioProtegido):
            servicio.autosalvar(b.id, b.generacion, Edicion.casilla(franco()))
        if bloque_individual:
            b = servicio.autosalvar(b.id, b.generacion, Edicion.casilla(trabajo(DIA, primero)))
        b = servicio.autosalvar(b.id, b.generacion, Edicion(CLAVE, fijacion, quitar=True),
                               Edicion.casilla(franco()))
        assert fijacion in servicio.historico(rev).fijaciones
        servicio.confirmar(intento(b))
        assert servicio.vigente()[1].fijaciones == {}


def test_bloque_iniciado_en_validacion_rechaza_publicacion(tmp_path):
    bloque = tramo(DIA, (18, 0), (19, 0))
    comienzo = datetime(2027, 1, 31, 21, tzinfo=UTC)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        b = editar(manual(con), trabajo(DIA, bloque))
        instantes = iter([comienzo - timedelta(seconds=1), comienzo])
        with pytest.raises(CambioProtegido, match="iniciados"):
            manual(con, reloj=lambda: next(instantes)).confirmar(intento(b))
        assert manual(con).vigente()[0] is None
        assert manual(con).recuperar(b.id)[1].casillas[CLAVE] == trabajo(DIA, bloque)


def test_T35_falla_en_publicacion_revierte_e_intento_se_puede_repetir(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        rev = servicio.confirmar(intento(editar(servicio, franco()), "anterior"))
        b = editar(servicio, franco(estado=EstadoCasilla.FRANCO_ROTATIVO))
        con.execute("""CREATE TEMP TRIGGER fallo BEFORE UPDATE OF closed_by ON draft
                       BEGIN SELECT raise(ABORT, 'fallo sintético'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="fallo sintético"):
            servicio.confirmar(intento(b))
        assert con.execute("SELECT count(*) FROM day_assignment").fetchone() == (1,)
        assert con.execute("SELECT count(*) FROM schedule_event").fetchone() == (1,)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        assert servicio.vigente()[0] == rev
        assert servicio.borradores() == (b,)
        assert servicio.confirmar(intento(b)) != rev


def test_T35_autoguardado_sqlite_full_no_mueve_cursor_ni_vigente(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        b = editar(servicio, franco())
        con.execute("CREATE TABLE llenar (valor BLOB)")
        con.execute("""CREATE TEMP TRIGGER sin_espacio BEFORE INSERT ON draft_change
                       BEGIN INSERT INTO llenar VALUES (zeroblob(1048576)); END""")
        paginas, = con.execute("PRAGMA page_count").fetchone()
        con.execute(f"PRAGMA max_page_count = {paginas}")
        with pytest.raises(sqlite3.OperationalError) as error:
            servicio.autosalvar(b.id, b.generacion, Edicion.casilla(franco(SIG)))
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_FULL
        assert servicio.recuperar(b.id)[0] == b
        assert servicio.vigente()[0] is None


def test_T35_cierre_abrupto_recupera_ultimo_autoguardado(tmp_path):
    codigo = dedent("""
        import os, sys
        from datetime import UTC, date, datetime
        from pathlib import Path
        from heladeria.aplicacion.horarios import Edicion, Horarios
        from heladeria.dominio.francos import Casilla, EstadoCasilla
        from heladeria.infraestructura.base import Modo, abrir_base
        from heladeria.infraestructura.horarios import HorariosSQLite
        with abrir_base(Path(sys.argv[1]), Modo.DEMO) as con:
            h = Horarios(HorariosSQLite(con), None, lambda: datetime(2027, 1, 29, tzinfo=UTC))
            [b] = h.borradores()
            b = h.autosalvar(b.id, b.generacion, Edicion.casilla(
                Casilla("A", date(2027, 2, 1), EstadoCasilla.FRANCO_FIJO)))
            con.execute("BEGIN IMMEDIATE")
            con.execute("DELETE FROM draft_change")
            os._exit(47)
    """)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        rev = servicio.confirmar(intento(editar(servicio, franco()), "anterior"))
        servicio.abrir_borrador()
    proceso = subprocess.run([sys.executable, "-I", "-c", codigo, str(tmp_path)], timeout=20)
    assert proceso.returncode == 47
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        [b] = servicio.borradores()
        assert b.generacion == 1
        assert servicio.recuperar(b.id)[1].casillas[(A.id, SIG)] == franco(SIG)
        assert servicio.vigente()[0] == rev


def test_T22_migracion_v2_conserva_celdas_y_crea_cabeza_vacia(tmp_path, monkeypatch):
    with monkeypatch.context() as parche:
        parche.setattr(base, "MIGRACIONES", base.MIGRACIONES[:2])
        with abrir_base(tmp_path, Modo.DEMO) as con:
            revision = guardar_persona(con, A)
            materializada = guardar_asignacion(con, franco())
    with abrir_base(tmp_path, Modo.DEMO) as con:
        assert con.execute("PRAGMA user_version").fetchone() == (len(base.MIGRACIONES),)
        assert HorariosSQLite(con).estado().configuracion == revision
        assert manual(con).vigente()[0] is None
        assert asignacion_por_id(con, materializada).casilla == franco()
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert len(list((tmp_path / "demo" / "respaldos").glob("*.hhbackup"))) == 1


def test_T35_muerte_tras_mover_cabeza_antes_del_commit(tmp_path):
    codigo = dedent("""
        import os, sys
        from datetime import UTC, date, datetime
        from pathlib import Path
        from heladeria.aplicacion.horarios import ContextoManual, Horarios, SolicitudConfirmacion
        from heladeria.infraestructura.base import Modo, abrir_base
        from heladeria.infraestructura.horarios import HorariosSQLite
        from heladeria.validacion import ReglasValidacion

        class MuereAntesDelCommit(HorariosSQLite):
            def publicar(self, *args):
                super().publicar(*args)
                os._exit(48)

        with abrir_base(Path(sys.argv[1]), Modo.DEMO) as con:
            h = Horarios(MuereAntesDelCommit(con), lambda *_: ContextoManual(ReglasValidacion(), True),
                         lambda: datetime(2027, 1, 29, tzinfo=UTC))
            [b] = h.borradores()
            h.confirmar(SolicitudConfirmacion("intento", b.id, b.generacion,
                                             date(2027, 1, 31), date(2027, 2, 1)))
    """)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        revision = servicio.confirmar(intento(editar(servicio, franco()), "anterior"))
        pendiente = editar(servicio, franco(estado=EstadoCasilla.FRANCO_ROTATIVO))
    proceso = subprocess.run([sys.executable, "-I", "-c", codigo, str(tmp_path)], timeout=20)
    assert proceso.returncode == 48
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        assert servicio.vigente()[0] == revision
        assert servicio.borradores() == (pendiente,)
        assert con.execute("SELECT count(*) FROM schedule_revision").fetchone() == (1,)
        assert servicio.confirmar(intento(pendiente)) != revision


def test_T09_nueva_regla_de_configuracion_identifica_impacto_sin_reescribir_vigente(tmp_path):
    from heladeria.dominio.reglas import ClaseRegla, MetaMinutos, Regla, Vigencia
    from heladeria.infraestructura.repositorios import guardar_reglas, reglas_de_persona
    from heladeria.validacion.limites import LimitePeriodo

    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        clave = "minutos-demo"
        anterior = Regla(clave, 1, Vigencia(DIA), MetaMinutos(60, ClaseRegla.OBLIGATORIA))
        guardar_reglas(con, A.id, (anterior,))

        def resolver(estado, desde, hasta, _calendario):
            reglas = reglas_de_persona(con, A.id, clave, estado.configuracion)
            return ContextoManual(ReglasValidacion(limites=(
                LimitePeriodo(A.id, clave, desde, hasta, reglas),
            )), True)

        servicio = Horarios(HorariosSQLite(con), resolver, lambda: AHORA)
        jornada = trabajo(DIA, tramo(DIA, (18, 0), (19, 0)))
        rev = servicio.confirmar(intento(editar(servicio, jornada)))
        guardar_reglas(con, A.id, (
            Regla(clave, 2, Vigencia(DIA), MetaMinutos(70, ClaseRegla.OBLIGATORIA)),
        ))
        informe = servicio.evaluar_vigente(DIA, SIG)
        assert informe.estado is Estado.INCUMPLE
        [hallazgo] = informe.hallazgos
        assert (hallazgo.regla, hallazgo.esperado, hallazgo.observado) == (clave, 70, 60)
        assert servicio.vigente()[0] == rev
        assert servicio.historico(rev).casillas[CLAVE] == jornada


def test_T29_reparar_bloque_futuro_de_jornada_partida_despues_de_medianoche(tmp_path):
    primero = tramo(DIA, (23, 0), (0, 30), SIG)
    segundo = tramo(SIG, (1, 0), (2, 0))
    ajustado = tramo(SIG, (1, 0), (2, 30))
    fijado = Fijacion(CLAVE, segundo)
    inicial = trabajo(DIA, primero, segundo)
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        b = editar(servicio, inicial)
        b = servicio.autosalvar(b.id, b.generacion, Edicion(CLAVE, fijado))
        rev = servicio.confirmar(intento(b, "anterior"))
        en_curso = manual(con, reloj=lambda: datetime(2027, 2, 1, 3, 15, tzinfo=UTC))
        b = en_curso.abrir_borrador()
        with pytest.raises(CambioProtegido, match="fijación"):
            en_curso.autosalvar(b.id, b.generacion, Edicion.casilla(trabajo(DIA, primero, ajustado)))
        b = en_curso.autosalvar(
            b.id, b.generacion, Edicion(CLAVE, fijado, quitar=True),
            Edicion.casilla(trabajo(DIA, primero, ajustado)),
        )
        en_curso.confirmar(intento(b))
        assert en_curso.historico(rev).casillas[CLAVE] == inicial
        assert en_curso.vigente()[1].casillas[CLAVE] == trabajo(DIA, primero, ajustado)


def test_T40_confirmacion_parcial_conserva_pasos_exteriores_y_rama_de_rehacer(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        b = editar(servicio, franco(), franco(SIG))
        b = servicio.autosalvar(b.id, b.generacion, Edicion.casilla(franco(FIN)))
        b = servicio.autosalvar(b.id, b.generacion, Edicion.casilla(
            franco(SIG, EstadoCasilla.FRANCO_ROTATIVO)))
        b = servicio.deshacer(b.id, b.generacion)
        rev = servicio.confirmar(intento(b))
    with abrir_base(tmp_path, Modo.DEMO) as con:
        servicio = manual(con)
        [exterior] = servicio.borradores()
        assert exterior.base == rev
        assert exterior.cursor == 2
        assert servicio.recuperar(exterior.id)[1].casillas[(A.id, SIG)] == franco(SIG)
        exterior = servicio.deshacer(exterior.id, exterior.generacion)
        assert (A.id, FIN) not in servicio.recuperar(exterior.id)[1].casillas
        assert (A.id, SIG) in servicio.recuperar(exterior.id)[1].casillas
        exterior = servicio.rehacer(exterior.id, exterior.generacion)
        exterior = servicio.rehacer(exterior.id, exterior.generacion)
        assert servicio.recuperar(exterior.id)[1].casillas[(A.id, SIG)].estado is EstadoCasilla.FRANCO_ROTATIVO
        assert servicio.vigente()[1].casillas == {CLAVE: franco()}


def test_previsualizar_y_confirmar_rechazan_alcance_sin_cambios(tmp_path):
    with abrir_base(tmp_path, Modo.DEMO) as con:
        guardar_persona(con, A)
        servicio = manual(con)
        rev = servicio.confirmar(intento(editar(servicio, franco()), "anterior"))
        solicitud = intento(servicio.abrir_borrador())
        informe = servicio.previsualizar(solicitud)
        assert informe.estado is Estado.FALTAN_DATOS
        assert {h.regla for h in informe.hallazgos} == {"alcance.sin_cambios"}
        with pytest.raises(ConfirmacionRechazada) as error:
            servicio.confirmar(solicitud)
        assert error.value.informe == informe
        assert servicio.vigente()[0] == rev
