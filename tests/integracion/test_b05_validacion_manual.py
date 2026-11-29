"""B05: validación manual en memoria del horario que resultaría de la edición."""

from datetime import date, time, timedelta

from heladeria.dominio.disponibilidad import Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.validacion import DescansoMinimo, Estado, ReglasValidacion, validar
from heladeria.validacion.autorizaciones import Autorizaciones, ReglaFisica

LUNES = date(2026, 11, 30)
MARTES = date(2026, 12, 1)
MIERCOLES = date(2026, 12, 2)
A = Persona("Demo Alba", Rol.EMPLEADO, date(2026, 11, 1), id="A")


def tramo(fecha, entrada, salida, dias=0):
    return Intervalo(minuto_local(fecha, time(entrada)),
                     minuto_local(fecha + timedelta(days=dias), time(salida)))


def trabajo(fecha, *bloques):
    return Casilla(A.id, fecha, EstadoCasilla.TRABAJO, A.jornada(fecha, bloques))


def revisar(conservadas, propuestas, reglas, *, vecinos_completos=True):
    return validar(MARTES, MIERCOLES, personas=(A,), conservadas=conservadas,
                   propuestas=propuestas, reglas=reglas, vecinos_completos=vecinos_completos)


def test_aceptacion_T07_martes_civil_indisponible_detecta_la_cola_conservada_del_lunes():
    cierre = trabajo(LUNES, tramo(LUNES, 19, 1, 1))
    turno_anterior = trabajo(MARTES, tramo(MARTES, 18, 0, 1))
    propuesta = Casilla("A", MARTES, EstadoCasilla.FRANCO_FIJO)
    reglas = ReglasValidacion(autorizaciones=Autorizaciones(fisicas=(
        ReglaFisica.indisponible("ausencia-martes", Indisponibilidad.dia_completo("A", MARTES)),
    )))
    informe = revisar((cierre, turno_anterior), (propuesta,), reglas)
    assert informe.estado is Estado.INCUMPLE
    [h] = informe.hallazgos
    assert (h.regla, h.persona_id, h.fecha, h.franja) == (
        "ausencia-martes", "A", MARTES, tramo(MARTES, 0, 1))
    assert turno_anterior.jornada.minutos == 360


def test_aceptacion_salida_anterior_desconocida_deja_pendiente_el_descanso():
    martes = trabajo(MARTES, tramo(MARTES, 18, 0, 1))
    siguiente = trabajo(MIERCOLES, tramo(MIERCOLES, 14, 19))
    reglas = ReglasValidacion(descansos=(DescansoMinimo("reposo-demo", "A", 720),))
    informe = revisar((siguiente,), (martes,), reglas)
    assert informe.estado is Estado.FALTAN_DATOS
    [h] = informe.hallazgos
    assert (h.regla, h.persona_id, h.fecha) == ("reposo-demo", "A", MARTES)
    assert h.franja == tramo(MARTES, 6, 18)
    assert h.observado is None
    assert "anterior" in h.detalle

    lunes = trabajo(LUNES, tramo(LUNES, 19, 1, 1))
    assert revisar((lunes, siguiente), (martes,), reglas).estado is Estado.CUMPLE


def test_verifica_el_vecino_posterior_y_conserva_los_datos_faltantes_en_el_informe():
    martes = trabajo(MARTES, tramo(MARTES, 18, 0, 1))
    siguiente = trabajo(MIERCOLES, tramo(MIERCOLES, 9, 14))
    reglas = ReglasValidacion(descansos=(DescansoMinimo("reposo-demo", "A", 720),))
    informe = revisar((siguiente,), (martes,), reglas)
    assert informe.estado is Estado.INCUMPLE
    assert {h.estado for h in informe.hallazgos} == {Estado.INCUMPLE, Estado.FALTAN_DATOS}
    [h] = [h for h in informe.hallazgos if h.estado is Estado.INCUMPLE]
    assert (h.franja, h.esperado, h.observado) == (tramo(MIERCOLES, 0, 9), 720, 540)


def test_el_reemplazo_de_casilla_puede_resolver_un_solape_de_dias_distintos():
    cierre = trabajo(LUNES, tramo(LUNES, 19, 1, 1))
    temprano = trabajo(MARTES, tramo(MARTES, 0, 3))
    assert revisar((cierre,), (temprano,), ReglasValidacion()).hallazgos[0].franja == tramo(MARTES, 0, 1)
    tarde = trabajo(MARTES, tramo(MARTES, 18, 0, 1))
    assert revisar((cierre, temprano), (tarde,), ReglasValidacion()).estado is Estado.CUMPLE


def test_intento_de_modificar_exterior_se_informa_y_se_valida_el_vecino_original():
    cierre = trabajo(LUNES, tramo(LUNES, 19, 1, 1))
    fuera = Casilla("A", LUNES, EstadoCasilla.FRANCO_FIJO)
    temprano = trabajo(MARTES, tramo(MARTES, 0, 3))
    informe = revisar((cierre,), (fuera, temprano), ReglasValidacion())
    assert informe.estado is Estado.INCUMPLE
    assert {h.regla for h in informe.hallazgos} == {"alcance", "solapamiento"}


def test_reglas_o_contexto_faltantes_no_aprueban_un_horario():
    libre = Casilla("A", MARTES, EstadoCasilla.FRANCO_ROTATIVO)
    assert revisar((), (libre,), None).estado is Estado.FALTAN_DATOS
    assert revisar((), (libre,), ReglasValidacion(), vecinos_completos=False).estado is Estado.FALTAN_DATOS
    assert revisar((), (), ReglasValidacion()).estado is Estado.FALTAN_DATOS


def test_solo_se_valida_la_casilla_efectiva_y_las_propuestas_ambiguas_se_explican():
    vieja = trabajo(MARTES, tramo(MARTES, 12, 16))
    nueva = Casilla("A", MARTES, EstadoCasilla.FRANCO_FIJO)
    assert revisar((vieja, vieja), (nueva,), ReglasValidacion()).estado is Estado.CUMPLE
    informe = revisar((vieja,), (nueva, vieja), ReglasValidacion())
    assert informe.estado is Estado.INCUMPLE
    assert any(h.regla == "casilla.duplicada" and h.persona_id == "A" and h.fecha == MARTES
               for h in informe.hallazgos)


def test_validacion_manual_se_ejecuta_con_importaciones_del_optimizador_bloqueadas():
    import subprocess
    import sys
    from textwrap import dedent

    script = dedent("""
        import sys
        from datetime import date

        def bloquear(evento, argumentos):
            if evento == "import" and any("optimi" in s or s == "ortools"
                                          for s in argumentos[0].split(".")):
                raise AssertionError("La edición manual intentó importar el optimizador")

        sys.addaudithook(bloquear)
        from heladeria.dominio.francos import Casilla, EstadoCasilla
        from heladeria.dominio.personas import Persona, Rol
        from heladeria.validacion import Estado, ReglasValidacion, validar

        martes = date(2026, 12, 1)
        persona = Persona("Demo A", Rol.EMPLEADO, martes, id="A")
        informe = validar(martes, date(2026, 12, 2), personas=(persona,), conservadas=(),
                          propuestas=(Casilla("A", martes, EstadoCasilla.FRANCO_FIJO),),
                          reglas=ReglasValidacion(), vecinos_completos=True)
        assert informe.estado is Estado.CUMPLE
    """)
    subprocess.run([sys.executable, "-I", "-c", script], check=True, timeout=20)
