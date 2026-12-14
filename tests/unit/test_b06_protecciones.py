from datetime import date, time

import pytest

from heladeria.aplicacion.horarios import Calendario, CambioProtegido, Edicion, Fijacion, comprobar_publicacion
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.tiempo import Intervalo, Jornada, minuto_local

DIA = date(2027, 2, 1)
CLAVE = "A", DIA
INICIO = minuto_local(DIA, time(12))


def trabajo(*bloques):
    return Casilla("A", DIA, EstadoCasilla.TRABAJO, Jornada("A", DIA, bloques))


def test_reparacion_jornada_partida_conserva_exactamente_el_bloque_iniciado():
    iniciado = Intervalo(INICIO, INICIO + 120)
    futuro = Intervalo(INICIO + 300, INICIO + 420)
    actual = Calendario({CLAVE: trabajo(iniciado, futuro)}, {})
    nuevo = Calendario({CLAVE: trabajo(iniciado, Intervalo(futuro.inicio + 20, futuro.fin))}, {})
    comprobar_publicacion(actual, nuevo, INICIO)
    with pytest.raises(CambioProtegido):
        comprobar_publicacion(actual, nuevo, futuro.inicio)
    with pytest.raises(CambioProtegido):
        comprobar_publicacion(actual, nuevo, minuto_local(date(2027, 2, 2), time(0)))


def test_bloque_iniciado_intacto_permite_edicion_en_otra_celda():
    iniciado = Intervalo(INICIO, INICIO + 120)
    antes = Calendario({CLAVE: trabajo(iniciado)}, {})
    despues = Calendario(antes.casillas.copy(), {})
    edicion = Edicion.casilla(Casilla("B", DIA, EstadoCasilla.FRANCO_FIJO))
    despues.aplicar(edicion, INICIO)
    comprobar_publicacion(antes, despues, INICIO)


def test_fijar_o_desfijar_bloque_iniciado_tampoco_es_valido_si_la_casilla_no_cambia():
    bloque = Intervalo(INICIO, INICIO + 60)
    fijacion = Fijacion(CLAVE, bloque)
    antes = Calendario({CLAVE: trabajo(bloque)}, {fijacion: bloque})
    despues = Calendario(antes.casillas.copy(), {})
    with pytest.raises(CambioProtegido):
        comprobar_publicacion(antes, despues, INICIO)


def test_edicion_rechaza_clave_distinta_de_la_casilla_antes_de_persistir():
    with pytest.raises(ValueError):
        Edicion(CLAVE, Casilla("B", DIA, EstadoCasilla.FRANCO_FIJO))
