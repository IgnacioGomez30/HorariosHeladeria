"""Oráculos de créditos históricos y equivalencia de objetivos CP con bloques elegidos."""
from calendar import Calendar
from datetime import date, timedelta
from itertools import product

import pytest
from ortools.sat.python import cp_model

from heladeria.optimizador.equidad import meta, saldos
from heladeria.optimizador.equidad_cp import compilar_equidad

FIJO = dict(kind="FIXED_OFF", blocks=[])
ROTATIVO = dict(kind="ROTATING_OFF", blocks=[])
LICENCIA = dict(kind="ABSENCE", blocks=[])
NOCHE = dict(kind="WORK", blocks=[dict(start="2026-10-30T22:00:00Z", end="2026-10-31T04:00:00Z", support="NONE")])


def miembro(p, mes, *fechas, grupo="habitual"):
    return dict(personId=p, month=mes, group=grupo, eligible=[
        dict(saturday=f, eligibleDays=[f, (date.fromisoformat(f) + timedelta(days=1)).isoformat()])
        for f in fechas
    ])


def problema(*miembros, modo="ANY", civil=False):
    regla = dict(ruleId="inicial", monthlyGoal=2, targetMonth="2026-10", weekendDays=["SAT","SUN"],
                 members=miembros, calendarDayFree=civil, creditMode=modo, windowMonths=2,
                 creditKinds=["ROTATING_OFF","FIXED_OFF"], debtCapUnits=40)
    return dict(fairness=[regla], history=[], cells=[], timeZone="America/Argentina/Mendoza",
                contextPeriod=dict(start="2026-10-01",endExclusive="2026-11-02"))


def test_T26_metas_exactas_durante_ciclo_de_anios():
    for anio in range(2024, 2033):
        for mes in range(1, 13):
            fechas = [f.isoformat() for f in Calendar().itermonthdates(anio, mes) if f.weekday() == 5 and f.month == mes]
            m = miembro("A", fechas[0][:7], *fechas)
            assert meta({"monthlyGoal": 2}, m) == 40
            m["eligible"] = m["eligible"][:2]
            assert meta({"monthlyGoal": 2}, m) == (16 if len(fechas) == 5 else 20)


@pytest.mark.parametrize("civil,modo", product([False,True], ["ANY","ALL"]))
def test_T07_T12_T26_un_sabado_y_dos_francos_no_duplican_credito(civil, modo):
    m = miembro("A", "2026-10", "2026-10-31")
    entrada = problema(m, modo=modo, civil=civil)
    for a,b in product([FIJO, ROTATIVO, LICENCIA], repeat=2):
        seleccion = {("A","2026-10-30"): NOCHE, ("A","2026-10-31"): a, ("A","2026-11-01"): b}
        _, [detalle] = saldos(entrada, seleccion)
        if modo == "ALL":
            vale = not civil and ROTATIVO in (a,b) and LICENCIA not in (a,b)
        else:
            vale = b == ROTATIVO or (not civil and a == ROTATIVO)
        assert detalle["creditUnits"] == 20 * vale
        assert detalle["creditedSaturdays"] == (["2026-10-31"] if vale else [])
        assert detalle["priorUnits"] == 0
        assert detalle["targetUnits"] == 8


def test_T13_deuda_de_historia_efectiva_con_cambio_de_regimen_y_saturacion():
    anteriores = ("2026-09-05","2026-09-12","2026-09-19","2026-09-26")
    entrada = problema(*(miembro(p,"2026-09",*anteriores) for p in "ABC"),
                       *(miembro(p,"2026-10","2026-10-31", grupo="otro" if p == "C" else "habitual")
                         for p in "ABC"))
    for m in entrada["fairness"][0]["members"][:3]:
        p = m["personId"]
        for oportunidad in m["eligible"]:
            for d in oportunidad["eligibleDays"]:
                entrada["history"].append(dict(personId=p,day=d,revisionId="vigente",
                                               selection=ROTATIVO if p == "B" else FIJO))
    def elegir(p):
        asignaciones = {(q,d): (ROTATIVO if q == p and d.endswith("31") else FIJO)
                        for q in "ABC" for d in ("2026-10-31","2026-11-01")}
        return saldos(entrada, asignaciones)
    valores, detalles = elegir("A")
    assert [m["priorUnits"] for m in detalles] == [40, -40, 0]
    assert valores["WORST_DEBT"] == 28 + 8 < elegir("B")[0]["WORST_DEBT"]


def test_oraculo_CP_indicadores_en_todas_las_combinaciones_incluso_sin_objetivo():
    entrada = problema(miembro("A","2026-10","2026-10-31"), civil=True)
    fechas = ("2026-10-24", "2026-10-30", "2026-10-31", "2026-11-01")
    dominio = ([FIJO,ROTATIVO], [NOCHE, ROTATIVO], [FIJO,ROTATIVO], [ROTATIVO,LICENCIA])
    for i, (dia, opciones) in enumerate(zip(fechas, dominio, strict=True)):
        entrada["cells"].append(dict(id=str(i), personId="A", day=dia, choices=[
            dict(id=str(j), selection=s) for j,s in enumerate(opciones)
        ]))
    for indices in product(range(2), repeat=4):
        cp = cp_model.CpModel()
        x = {(str(i),str(j)): cp.new_constant(int(v == j)) for i,v in enumerate(indices) for j in range(2)}
        costos = compilar_equidad(cp, {"model": entrada}, x)
        solver = cp_model.CpSolver()
        solver.parameters.num_workers = 1
        assert solver.solve(cp) == cp_model.OPTIMAL
        esperados, _ = saldos(entrada, {("A", fechas[i]): dominio[i][v] for i,v in enumerate(indices)})
        assert {k:solver.value(t) for k,t in costos.items()} == esperados
