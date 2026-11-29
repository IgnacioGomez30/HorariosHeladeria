from datetime import date, time, timedelta

import pytest

from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.validacion.cobertura import Cobertura, Demanda, comprobar_cobertura
from heladeria.validacion.informe import Estado

LUNES = date(2027, 2, 1)
MARTES = LUNES + timedelta(days=1)
INICIO = minuto_local(MARTES, time(0))
FRANJA = Intervalo(INICIO, INICIO + 60)
A = Persona("Demo A", Rol.EMPLEADO, LUNES, id="A")
B = Persona("Demo B", Rol.EMPLEADO, LUNES, id="B")
J = Persona("Demo J", Rol.PROPIETARIO, LUNES, id="J")


def casilla(persona, inicio, fin, fecha=MARTES):
    jornada = persona.jornada(fecha, (Intervalo(INICIO + inicio, INICIO + fin),))
    return Casilla(persona.id, fecha, EstadoCasilla.TRABAJO, jornada)


def test_T15_franja_exacta_de_vista_con_bloque_entrante_desde_lunes():
    a = casilla(A, -300, 60, LUNES)
    b = casilla(B, 15, 60)
    demanda = Demanda("dos-empleados", MARTES, FRANJA, 2, 0)
    [h] = comprobar_cobertura((a, b), {"A": A, "B": B}, Cobertura(FRANJA, (demanda,), True))
    assert h.regla == "dos-empleados" and h.fecha == MARTES
    assert h.estado == Estado.INCUMPLE
    assert (h.esperado, h.observado) == (2, 1)
    assert h.franja == Intervalo(INICIO, INICIO + 15)


def test_T11_recalcula_empleados_y_total_con_compromiso_parcial():
    a, j = casilla(A, 0, 60), casilla(J, 0, 60)
    demanda = Demanda("apoyo", MARTES, FRANJA, 1, 2)
    # A las 00:07 empieza el compromiso. Dos compromisos simultáneos de J cuentan una vez.
    compromiso = Intervalo(INICIO + 7, FRANJA.fin)
    regla = Cobertura(FRANJA, (demanda,), True, {"J": (compromiso, compromiso)})
    [h] = comprobar_cobertura((a, j), {"A": A, "J": J}, regla)
    assert h.estado == Estado.INCUMPLE
    assert (h.esperado, h.observado) == (2, 1)
    assert h.franja == Intervalo(INICIO, INICIO + 7)
    assert "J" in h.detalle
    demanda = Demanda("empleados", MARTES, FRANJA, 2, 2)
    regla = Cobertura(FRANJA, (demanda,), True, {"J": (FRANJA,)})
    [h] = comprobar_cobertura((a, j), {"A": A, "J": J}, regla)
    assert h.franja == FRANJA and "empleados" in h.detalle
    assert (h.esperado, h.observado) == (2, 1)


def test_cobertura_sin_requerimiento_explicito_y_sin_politica():
    sin_minimo = Intervalo(INICIO, INICIO + 13)
    cero = Demanda("cerrado", MARTES, sin_minimo, 0, 0)
    [h] = comprobar_cobertura((), {}, Cobertura(FRANJA, (cero,), False))
    assert h.estado == Estado.FALTAN_DATOS and h.fecha == MARTES
    assert h.franja == Intervalo(sin_minimo.fin, FRANJA.fin)


def test_desconocer_horario_no_equivale_a_detectar_un_hueco():
    demanda = Demanda("empleados", MARTES, FRANJA, 1, 0)
    [h] = comprobar_cobertura((), {}, Cobertura(FRANJA, (demanda,), False))
    assert h.estado == Estado.FALTAN_DATOS
    assert h.regla == demanda.regla and h.franja == FRANJA
    assert not tuple(comprobar_cobertura((casilla(A, 0, 60),), {"A": A},
                                        Cobertura(FRANJA, (demanda,), False)))


def test_T27_identidad_unica_en_segmentos_con_jornadas_en_conflicto():
    a1, a2 = casilla(A, -300, 15, LUNES), casilla(A, 0, 60)
    demanda = Demanda("duplicados", MARTES, FRANJA, 2, 0)
    hallazgos = tuple(comprobar_cobertura((a1, a2), {"A": A}, Cobertura(FRANJA, (demanda,), True)))
    for minuto in range(INICIO, FRANJA.fin):
        assert [(h.observado, h.esperado) for h in hallazgos if h.franja.contiene(minuto)] == [(1, 2)]


def test_RF10_minimos_ideales_y_dato_de_demanda_pendiente():
    with pytest.raises(ValueError):
        Demanda("incoherente", MARTES, FRANJA, 2, 0, ideal_empleados=1)
    demanda = Demanda("pendiente", MARTES, FRANJA, None, 0)
    [h] = comprobar_cobertura((), {}, Cobertura(FRANJA, (demanda,), True))
    assert h.estado == Estado.FALTAN_DATOS and h.regla == demanda.regla
