"""Proyección ADR 006 de la política activada expresamente en cada perfil.

Una oportunidad se decide por vigencia y jornada autorizada, antes del solver.
Las revisiones sustituidas y los borradores nunca forman parte del saldo.
"""

from collections import defaultdict
from datetime import timedelta

from heladeria.dominio.configuracion import TipoSolicitud
from heladeria.dominio.francos import EstadoCasilla
from heladeria.dominio.personas import Rol

from .busqueda import ErrorPreparacion, _id


_DIA = timedelta(days=1)


def _sabados(mes):
    sabado = mes + (5 - mes.weekday()) % 7 * _DIA
    while sabado.month == mes.month:
        yield sabado
        sabado += 7 * _DIA


def _grupo(datos, persona, dia):
    if not persona.activa(dia) or persona.rol is not Rol.EMPLEADO:
        return None
    version = datos.version(dia)
    if version is None or not version.perfil.equidad:
        return None
    ficha = version.perfil.individual(persona.id)
    if not ficha or not ficha.rotativos or ficha.fijos is None or dia.weekday() in ficha.fijos:
        return None
    return f"rotativos-{ficha.rotativos}"


def compilar_equidad(insumos, vigente, celdas, personal, fuentes, ids, estado, alcance):
    from .materializacion import _seleccion

    datos = insumos.perfiles
    if not datos or not any(v.perfil.equidad for v in datos.versiones):
        return [], []
    # Las semanas se atribuyen al mes de su sábado, también si acaban en otro año.
    fecha = alcance.visible.desde
    objetivo = (fecha + (5 - fecha.weekday()) * _DIA).replace(day=1)
    meses = [objetivo]
    for _ in range(2):
        meses.insert(0, (meses[0] - _DIA).replace(day=1))
    ausencias = {(s.persona_id, s.fecha) for s in datos.solicitudes if s.tipo is TipoSolicitud.AUSENCIA}
    correcciones = {clave: (c, revision) for clave, c, revision in insumos.correcciones}
    filas = []
    historicas = {}
    for pid, persona in sorted(personal.items()):
        if persona.rol is not Rol.EMPLEADO:
            continue
        por_grupo = defaultdict(list)
        for mes in meses:
            for sabado in _sabados(mes):
                elegibles = []
                grupos = set()
                incompleto = False
                for dia in (sabado, sabado + _DIA):
                    grupo = _grupo(datos, persona, dia)
                    if not grupo:
                        continue
                    clave = pid, dia
                    oficial = vigente.casillas.get(clave)
                    anterior = correcciones.get(clave, (oficial, estado.vigente))[0]
                    if clave in celdas and mes == objetivo:
                        if clave in ausencias:
                            continue
                    elif anterior is None or anterior.estado is EstadoCasilla.SIN_ASIGNAR:
                        incompleto = True
                        break
                    elif anterior.estado is EstadoCasilla.AUSENCIA:
                        continue
                    grupos.add(grupo)
                    elegibles.append(dia.isoformat())
                if incompleto or not elegibles:
                    continue
                if len(grupos) != 1:
                    raise ErrorPreparacion("INCOMPLETE_CONTEXT",
                                           f"Definí la transición del régimen del fin de semana del {sabado}.")
                por_grupo[mes, grupos.pop()].append(
                    {"saturday": sabado.isoformat(), "eligibleDays": elegibles},
                )
        activos = {g for mes, g in por_grupo if mes == objetivo}
        if not activos:
            continue
        for (mes, grupo), oportunidades in sorted(por_grupo.items()):
            if grupo in activos:
                filas.append(dict(personId=ids[pid], group=grupo, month=mes.isoformat()[:7],
                                  eligible=oportunidades))
        for clave, oficial in vigente.casillas.items():
            if clave[0] != pid or clave in celdas or not meses[0] <= clave[1]:
                continue
            if clave[1] > max(_sabados(objetivo)) + _DIA:
                continue
            casilla, origen = correcciones.get(clave, (oficial, estado.vigente))
            fuentes.agregar("HISTORY", clave, origen)
            historicas[clave] = dict(personId=ids[pid], day=clave[1].isoformat(),
                                    selection=_seleccion(casilla, persona, insumos.reglas),
                                    revisionId=_id(fuentes.sal, origen))
    if not filas:
        return [], []
    regla = dict(
        ruleId=fuentes.agregar("FAIRNESS", "adr-006-v1"), targetMonth=objetivo.isoformat()[:7],
        windowMonths=2, monthlyGoal=2, debtCapUnits=40, weekendDays=["SAT", "SUN"],
        creditMode="ANY", creditKinds=["ROTATING_OFF"], calendarDayFree=False, members=filas,
    )
    return [historicas[k] for k in sorted(historicas)], [regla]
