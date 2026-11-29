"""Límites sintéticos sobre fechas operativas, incluida la parte conservada."""

from datetime import date, time, timedelta

from heladeria.dominio.francos import Casilla, CupoFrancos, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.reglas import ClaseRegla, MetaMinutos, Regla, Vigencia
from heladeria.dominio.tiempo import Intervalo, Jornada, minuto_local
from heladeria.validacion.informe import Estado
from heladeria.validacion.limites import (
    LimitePeriodo, MaximoConsecutivos, RangoMinutos, comprobar_limites,
)


LUNES = date(2027, 2, 1)
DIA = timedelta(days=1)
A = Persona("Demo A", Rol.EMPLEADO, LUNES, id="A")


def trabajo(fecha, minutos=360):
    inicio = minuto_local(fecha, time(19))
    jornada = Jornada("A", fecha, (Intervalo(inicio, inicio + minutos),))
    return Casilla("A", fecha, EstadoCasilla.TRABAJO, jornada)


def limite(valor, desde=LUNES, dias=1):
    regla = Regla("acuerdo", 1, Vigencia(LUNES), valor)
    return LimitePeriodo("A", "acuerdo", desde, desde + dias * DIA, (regla,))


def evaluar(casillas, politica):
    return comprobar_limites(tuple(casillas), {"A": A}, (politica,))


def test_T02_T08_los_minutos_nocturnos_se_imputan_a_la_jornada():
    casillas = [trabajo(LUNES), trabajo(LUNES + DIA)]
    assert not evaluar(casillas, limite(RangoMinutos(360, 360)))
    [tope] = evaluar(casillas, limite(RangoMinutos(maximo=700), dias=2))
    assert (tope.estado, tope.persona_id, tope.regla, tope.esperado, tope.observado) == (
        Estado.INCUMPLE, "A", "acuerdo", 700, 720
    )
    [meta] = evaluar(casillas, limite(MetaMinutos(721, ClaseRegla.PREFERENCIA), dias=2))
    assert (meta.estado, meta.observado, meta.esperado) == (Estado.CUMPLE, 720, 721)
    [meta] = evaluar(casillas, limite(MetaMinutos(721, ClaseRegla.OBLIGATORIA), dias=2))
    assert meta.estado == Estado.INCUMPLE


def test_B05_un_dato_desconocido_no_es_cero_ni_borra_un_exceso_demostrado():
    casillas = [trabajo(LUNES)]
    observaciones = evaluar(casillas, limite(RangoMinutos(maximo=300), dias=2))
    assert {h.estado for h in observaciones} == {Estado.INCUMPLE, Estado.FALTAN_DATOS}
    [h] = evaluar(casillas, limite(RangoMinutos(minimo=500), dias=2))
    assert (h.estado, h.fecha) == (Estado.FALTAN_DATOS, LUNES + DIA)


def test_T06_T26_cupo_completo_distingue_fijo_y_rotativo():
    fin = LUNES + 6 * DIA
    casillas = [trabajo(LUNES + d * DIA) for d in range(6)]
    casillas[1] = Casilla("A", LUNES + DIA, EstadoCasilla.FRANCO_FIJO)
    politica = limite(CupoFrancos({1}, 1), dias=7)
    [pendiente] = evaluar(casillas, politica)
    assert (pendiente.estado, pendiente.fecha) == (Estado.FALTAN_DATOS, fin)
    [incumple] = evaluar([*casillas, trabajo(fin)], politica)
    assert (incumple.estado, incumple.esperado, incumple.observado) == (Estado.INCUMPLE, 1, 0)
    assert not evaluar([*casillas, Casilla("A", fin, EstadoCasilla.FRANCO_ROTATIVO)], politica)


def test_T14_racha_continua_a_traves_del_lunes_y_consulta_el_borde():
    casillas = [trabajo(LUNES + d * DIA) for d in range(8)]
    siguiente_lunes = LUNES + 7 * DIA
    politica = limite(MaximoConsecutivos(6), siguiente_lunes, dias=1)
    [exceso] = evaluar(casillas, politica)
    assert exceso.estado == Estado.INCUMPLE
    assert exceso.fecha == siguiente_lunes
    assert exceso.esperado == 6 and exceso.observado >= 7
    [pendiente] = evaluar(casillas[-2:], politica)
    assert pendiente.estado == Estado.FALTAN_DATOS
    assert pendiente.fecha == siguiente_lunes - 2 * DIA


def test_B05_regla_requerida_sin_version_y_cambio_sin_transicion():
    regla = LimitePeriodo("A", "objetivo", LUNES, LUNES + DIA, ())
    [falta] = evaluar([trabajo(LUNES)], regla)
    assert (falta.regla, falta.estado) == ("objetivo", Estado.FALTAN_DATOS)
    vieja = Regla("objetivo", 1, Vigencia(LUNES, LUNES + DIA), RangoMinutos(maximo=500))
    nueva = Regla("objetivo", 2, Vigencia(LUNES + DIA), RangoMinutos(maximo=800))
    datos = [trabajo(LUNES), trabajo(LUNES + DIA)]
    periodo = LimitePeriodo("A", "objetivo", LUNES, LUNES + 2 * DIA, (vieja, nueva))
    [cambio] = evaluar(datos, periodo)
    assert cambio.estado == Estado.FALTAN_DATOS
    puente = Regla("objetivo", 3, Vigencia(LUNES, LUNES + 2 * DIA), RangoMinutos(maximo=730))
    assert not evaluar(datos, LimitePeriodo("A", "objetivo", LUNES, LUNES + 2 * DIA,
                                           (vieja, nueva), puente))


def test_T14_racha_se_extiende_hasta_dias_posteriores_conservados():
    # Se cambia el martes. El miércoles y jueves conservados también son trabajo.
    martes = LUNES + DIA
    cuatro_dias = [trabajo(LUNES + i * DIA) for i in range(4)]
    [exceso] = evaluar(cuatro_dias, limite(MaximoConsecutivos(3), martes))
    assert (exceso.estado, exceso.fecha, exceso.esperado, exceso.observado) == (
        Estado.INCUMPLE, LUNES + 3 * DIA, 3, 4)
    # Si la regla termina el miércoles, no se extiende su máximo al jueves.
    version = Regla("acuerdo", 1, Vigencia(LUNES, LUNES + 2 * DIA), MaximoConsecutivos(3))
    politica = LimitePeriodo("A", "acuerdo", martes, martes + DIA, (version,))
    assert not evaluar(cuatro_dias, politica)


def test_T14_un_franco_conocido_interrumpe_la_racha_aunque_haya_un_hueco():
    jueves = LUNES + 3 * DIA
    casillas = [Casilla("A", LUNES + DIA, EstadoCasilla.FRANCO_FIJO), trabajo(jueves)]
    assert not evaluar(casillas, limite(MaximoConsecutivos(3), jueves))


def test_T06_T26_licencia_de_semana_completa_requiere_cupo_del_ciclo():
    casillas = [Casilla("A", LUNES + i * DIA, EstadoCasilla.AUSENCIA) for i in range(7)]
    ordinaria = limite(CupoFrancos({1}, 1), dias=7)
    [pendiente] = evaluar(casillas, ordinaria)
    assert pendiente.estado is Estado.FALTAN_DATOS and "ausencia" in pendiente.detalle
    exenta = Regla("acuerdo", 2, Vigencia(LUNES, LUNES + 7 * DIA), CupoFrancos(set(), 0))
    politica = LimitePeriodo("A", "acuerdo", LUNES, LUNES + 7 * DIA, ordinaria.versiones, exenta)
    assert not evaluar(casillas, politica)
