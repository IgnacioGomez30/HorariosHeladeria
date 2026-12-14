from datetime import date, datetime

import pytest

from heladeria.aplicacion.agenda import fechas_de_semana


def test_semana_operativa_contiene_siete_dias_y_conserva_el_cruce_de_ano():
    assert fechas_de_semana(date(2027, 1, 1)) == (
        date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30), date(2026, 12, 31),
        date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3),
    )


@pytest.mark.parametrize("fecha", [datetime(2027, 1, 1), date.max])
def test_semana_rechaza_fecha_ambigua_o_incompleta(fecha):
    with pytest.raises(ValueError):
        fechas_de_semana(fecha)
