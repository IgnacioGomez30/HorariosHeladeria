from datetime import date, time, timedelta

from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.validacion.descansos import DescansoMinimo, comprobar_descansos
from heladeria.validacion.informe import Estado


LUNES = date(2027, 2, 1)
DIA = timedelta(days=1)
MARTES = LUNES + DIA
MIERCOLES = MARTES + DIA
JUEVES = MIERCOLES + DIA
A = Persona("Demo Alba", Rol.EMPLEADO, LUNES, JUEVES, id="A")


def turno(fecha, inicio, fin):
    bloque = Intervalo(minuto_local(fecha, time(inicio)), minuto_local(fecha, time(fin)))
    return Casilla("A", fecha, EstadoCasilla.TRABAJO, A.jornada(fecha, (bloque,)))


def evaluar(casillas, desde, hasta, minimo=720, evidencia=()):
    regla = DescansoMinimo("descanso-demo", "A", minimo, evidencia)
    return tuple(comprobar_descansos(tuple(casillas), {"A": A}, (regla,), desde, hasta))


def test_el_alta_y_la_baja_delimitan_los_extremos_conocidos():
    casillas = (turno(LUNES, 10, 14), Casilla("A", MARTES, EstadoCasilla.FRANCO_FIJO),
                turno(MIERCOLES, 12, 16))
    assert evaluar(casillas, LUNES, JUEVES) == ()


def test_turno_lejano_no_reemplaza_la_casilla_desconocida_intermedia():
    casillas = (turno(LUNES, 10, 14), turno(MIERCOLES, 12, 16))
    [h] = evaluar(casillas, MIERCOLES, JUEVES)
    assert h.estado is Estado.FALTAN_DATOS and h.fecha == MIERCOLES
    assert h.franja == Intervalo(minuto_local(MIERCOLES, time(0)),
                                  minuto_local(MIERCOLES, time(12)))
    pendiente = Casilla("A", MARTES, EstadoCasilla.SIN_ASIGNAR)
    assert evaluar((*casillas, pendiente), MIERCOLES, JUEVES) == (h,)


def test_solo_acredita_inactividad_si_cubre_toda_la_ventana_real():
    casillas = (turno(MIERCOLES, 12, 16),)
    inicio = minuto_local(MIERCOLES, time(0))
    mitad = Intervalo(inicio, inicio + 360)
    resto = Intervalo(mitad.fin, inicio + 720)
    assert not evaluar(casillas, MIERCOLES, JUEVES, evidencia=(resto, mitad))
    [falta] = evaluar(casillas, MIERCOLES, JUEVES, evidencia=(Intervalo(inicio, resto.fin - 1),))
    assert falta.estado is Estado.FALTAN_DATOS


def test_descanso_entre_jornadas_se_informa_una_sola_vez():
    casillas = (turno(LUNES, 12, 22), turno(MARTES, 7, 13),
                Casilla("A", MIERCOLES, EstadoCasilla.AUSENCIA))
    [h] = evaluar(casillas, LUNES, MIERCOLES)
    assert (h.estado, h.fecha, h.esperado, h.observado) == (Estado.INCUMPLE, MARTES, 720, 540)


def test_falta_valor_de_descanso_y_cero_explicito_son_distintos():
    casillas = (turno(MARTES, 12, 16),)
    [h] = evaluar(casillas, MARTES, MIERCOLES, minimo=None)
    assert h.estado is Estado.FALTAN_DATOS and h.regla == "descanso-demo"
    assert evaluar(casillas, MARTES, MIERCOLES, minimo=0) == ()
