"""Reglas fuente de B05 aplicadas a la planificación combinada en Mendoza."""

from dataclasses import replace
from datetime import date, time, timedelta

import pytest

from heladeria.dominio.disponibilidad import Disponibilidad, Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.patrones import Ancla, BloquePatron, DiaLocal, HoraLocal, Patron, Relativo
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.reglas import Regla, Vigencia
from heladeria.dominio.tiempo import Intervalo, dia_civil, minuto_local
from heladeria.validacion.autorizaciones import (
    Autorizaciones, PatronesAutorizados, ReglaFisica, comprobar_autorizaciones,
)
from heladeria.validacion.informe import Estado

LUNES = date(2027, 2, 1)
MARTES = LUNES + timedelta(days=1)
A = Persona("Demo Alfa", Rol.EMPLEADO, LUNES, id="A")
PERSONAL = {A.id: A}


def trabajo(fecha, *bloques):
    return Casilla(A.id, fecha, EstadoCasilla.TRABAJO, A.jornada(fecha, bloques))


def test_T07_detecta_cola_nocturna_del_lunes_ante_indisponibilidad_civil():
    medianoche = minuto_local(MARTES, time(0))
    lunes = trabajo(LUNES, Intervalo(medianoche - 300, medianoche + 60))
    regla = ReglaFisica.indisponible("permiso-A", Indisponibilidad.dia_completo("A", MARTES))
    [falta] = comprobar_autorizaciones((lunes,), PERSONAL, Autorizaciones(fisicas=(regla,)))
    assert falta.estado is Estado.INCUMPLE
    assert (falta.regla, falta.persona_id, falta.fecha) == ("permiso-A", "A", MARTES)
    assert falta.franja == Intervalo(medianoche, medianoche + 60)
    assert LUNES.isoformat() in falta.detalle


def test_T04_ventanas_solo_en_el_horizonte_requerido_y_ultimo_minuto_exacto():
    medianoche = minuto_local(MARTES, time(0))
    lunes = trabajo(LUNES, Intervalo(medianoche - 300, medianoche + 60))
    regla = ReglaFisica("permiso-A", "A", dia_civil(MARTES),
                        Disponibilidad("A", (Intervalo(medianoche, medianoche + 59),)))
    [falta] = comprobar_autorizaciones((lunes,), PERSONAL, Autorizaciones(fisicas=(regla,)))
    assert falta.estado is Estado.INCUMPLE
    assert falta.franja == Intervalo(medianoche + 59, medianoche + 60)
    pendiente = ReglaFisica("permiso-A", "A", dia_civil(MARTES), None)
    [dato] = comprobar_autorizaciones((lunes,), PERSONAL, Autorizaciones(fisicas=(pendiente,)))
    assert dato.estado is Estado.FALTAN_DATOS
    assert dato.franja == Intervalo(medianoche, medianoche + 60)


def patron_partido():
    return Patron(frozenset({"A"}), frozenset({0}), (
        BloquePatron(HoraLocal(time(12)), HoraLocal(time(16))),
        BloquePatron(HoraLocal(time(20)), Relativo(Ancla.CIERRE, 0)),
    ), desplazamiento_min=3, desplazamiento_max=15)


def test_T27_verifica_bloques_y_desplazamiento_comun_sin_grilla():
    inicio = minuto_local(LUNES, time(12))
    apertura = DiaLocal(LUNES, Intervalo(inicio, inicio + 720), (("calendario", 1),))
    fuente = Regla("partida", 2, Vigencia(LUNES), patron_partido())
    opciones = PatronesAutorizados("turnos-A", "A", LUNES, ("partida",), (fuente,), apertura)
    permisos = Autorizaciones(patrones=(opciones,))
    primero = Intervalo(inicio + 7, inicio + 247)
    segundo = Intervalo(inicio + 487, inicio + 727)
    assert list(comprobar_autorizaciones((trabajo(LUNES, primero, segundo),), PERSONAL, permisos)) == []
    distinto = Intervalo(segundo.inicio + 1, segundo.fin + 1)
    [error] = comprobar_autorizaciones((trabajo(LUNES, primero, distinto),), PERSONAL, permisos)
    assert error.estado is Estado.INCUMPLE
    assert (error.regla, error.persona_id, error.fecha) == ("turnos-A", "A", LUNES)


@pytest.mark.parametrize(("claves", "versiones", "estado"), [
    (None, (), Estado.FALTAN_DATOS),
    ((), (), Estado.INCUMPLE),
    (("partida",), (), Estado.FALTAN_DATOS),
    (("partida",), (Regla("partida", 1, Vigencia(LUNES), patron_partido()),), Estado.FALTAN_DATOS),
])
def test_T08_distingue_catalogo_vacio_faltante_y_ancla_desconocida(claves, versiones, estado):
    casilla = trabajo(LUNES, dia_civil(LUNES))
    regla = PatronesAutorizados("turnos-A", "A", LUNES, claves, versiones)
    [hallazgo] = comprobar_autorizaciones((casilla,), PERSONAL, Autorizaciones(patrones=(regla,)))
    assert hallazgo.estado is estado


def test_T21_ficha_inactiva_no_convierte_patron_inadmisible_en_dato_pendiente():
    baja = replace(A, hasta=MARTES)
    fijas = Patron(frozenset({"A"}), frozenset({1}),
                   (BloquePatron(HoraLocal(time(12)), HoraLocal(time(18))),))
    fuente = Regla("base", 1, Vigencia(LUNES), fijas)
    opciones = PatronesAutorizados("turnos-A", "A", MARTES, ("base",), (fuente,))
    casilla = trabajo(MARTES, Intervalo(minuto_local(MARTES, time(12)), minuto_local(MARTES, time(18))))
    [hallazgo] = comprobar_autorizaciones((casilla,), {"A": baja}, Autorizaciones(patrones=(opciones,)))
    assert hallazgo.estado is Estado.INCUMPLE
    assert (hallazgo.persona_id, hallazgo.fecha, hallazgo.regla) == ("A", MARTES, "turnos-A")
