"""Compilación exacta de restricciones aditivas, cobertura y descanso de B05."""

from datetime import timedelta
from itertools import pairwise

from heladeria.dominio.francos import CupoFrancos, EstadoCasilla
from heladeria.dominio.reglas import ClaseRegla, DatoPendiente, MetaMinutos, resolver_regla
from heladeria.validacion.descansos import _acredita
from heladeria.validacion.limites import MaximoConsecutivos, RangoMinutos, _valor

from .busqueda import ErrorPreparacion, Periodo

_DIA = timedelta(days=1)


def _fila(fuente, celdas, candidatos, medida, aporte, **cotas):
    terminos = []
    for celda in celdas:
        for opcion in celda["choices"]:
            coef = aporte(candidatos[celda["id"], opcion["id"]])
            if coef:
                terminos.append({"cellId": celda["id"], "choiceId": opcion["id"], "coefficient": coef})
    return dict(ruleId=fuente, measure=medida, terms=terminos, constant=0, **cotas)


def _limites(reglas, celdas, candidatos, personal, contexto, fuentes):
    for politica in reglas:
        persona = personal.get(politica.persona_id)
        if persona is None or politica.desde < contexto.desde or politica.hasta > contexto.hasta:
            raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Faltan fechas o personas para calcular un límite.")
        try:
            valor = _valor(politica)
        except DatoPendiente as error:
            raise ErrorPreparacion("INCOMPLETE_CONTEXT", str(error)) from error
        clave = politica.clave, persona.id, politica.desde, politica.hasta
        fuente = fuentes.agregar("LIMIT", clave, (politica.versiones, politica.transicion))
        fechas = tuple(fecha for fecha in politica.fechas() if persona.activa(fecha))
        locales = [celdas[persona.id, fecha] for fecha in fechas]
        if isinstance(valor, CupoFrancos):
            if politica.desde.weekday() != 0 or politica.hasta - politica.desde != 7 * _DIA:
                raise ErrorPreparacion("INCOMPLETE_CONTEXT", "El cupo requiere el ciclo completo.")
            if politica.transicion is None:
                if len(fechas) != 7:
                    raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta el cupo para la semana de actividad parcial.")
                yield _fila(
                    fuentes.agregar("LIMIT", (*clave, "ausencia")), locales, candidatos,
                    "OTHER_COUNT", lambda c: int(c.estado is not EstadoCasilla.AUSENCIA), min=1,
                )
            for fecha, celda in zip(fechas, locales, strict=True):
                esperado = int(fecha.weekday() in valor.dias_fijos)
                yield _fila(
                    fuentes.agregar("LIMIT", (*clave, fecha), fuente), (celda,), candidatos,
                    "FIXED_OFF", lambda c: int(c.estado is EstadoCasilla.FRANCO_FIJO),
                    min=esperado, max=esperado,
                )
            yield _fila(fuente, locales, candidatos, "ROTATING_OFF",
                        lambda c: int(c.estado is EstadoCasilla.FRANCO_ROTATIVO),
                        min=valor.rotativos, max=valor.rotativos)
        elif isinstance(valor, MaximoConsecutivos):
            finales = {fecha: valor.dias for fecha in fechas}
            for fecha in contexto.dias():
                if fecha < politica.hasta or not persona.activa(fecha):
                    continue
                vigentes = [r for r in politica.versiones
                            if r.clave == politica.clave and r.vigencia.contiene(fecha)]
                if not vigentes:
                    continue
                try:
                    siguiente = resolver_regla(vigentes, politica.clave, fecha).valor
                except DatoPendiente as error:
                    if (fecha - politica.hasta).days < valor.dias:
                        raise ErrorPreparacion("INCOMPLETE_CONTEXT", str(error)) from error
                    continue
                if isinstance(siguiente, MaximoConsecutivos) and (fecha - politica.hasta).days < siguiente.dias:
                    finales[fecha] = siguiente.dias
            for fecha, maximo in finales.items():
                if (fecha - persona.desde).days < maximo:
                    continue
                inicio = fecha - maximo * _DIA
                if inicio < contexto.desde:
                    raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Faltan jornadas anteriores para calcular la racha.")
                ventana = [celdas[persona.id, inicio + desplazamiento * _DIA] for desplazamiento in range(maximo + 1)]
                yield _fila(
                    fuentes.agregar("LIMIT", (*clave, fecha), fuente), ventana, candidatos,
                    "WORK_DAYS", lambda c: int(c.jornada is not None), max=maximo,
                )
        elif isinstance(valor, (RangoMinutos, MetaMinutos)):
            if isinstance(valor, RangoMinutos):
                cotas = {k: v for k, v in (("min", valor.minimo), ("max", valor.maximo)) if v is not None}
            elif valor.clase is ClaseRegla.OBLIGATORIA:
                cotas = {"min": valor.minutos, "max": valor.minutos}
            else:
                cotas = {"targetMinutes": valor.minutos}
            yield _fila(fuente, locales, candidatos, "OP_MINUTES",
                        lambda c: c.jornada.minutos if c.jornada else 0, **cotas)
        else:
            raise ErrorPreparacion("UNSUPPORTED_RULE", "Hay un límite sin proyección exacta al contrato.")


def _descansos(reglas, celdas, candidatos, personal, contexto, ids, fuentes):
    from heladeria.dominio.tiempo import Intervalo

    for regla in reglas:
        persona = personal.get(regla.persona_id)
        if persona is None or regla.minutos is None:
            raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta la ficha o el mínimo de descanso aplicable.")
        if not regla.minutos:
            continue
        celdas_persona = [c for (pid, _), c in celdas.items() if pid == persona.id]
        fijas = {fecha for (pid, fecha), celda in celdas.items() if pid == persona.id
                 and celda["choices"] and all(o["selection"]["kind"] == "WORK" for o in celda["choices"])}
        for celda in celdas_persona:
            for opcion in celda["choices"]:
                casilla = candidatos[celda["id"], opcion["id"]]
                if casilla.jornada is None:
                    continue
                fecha = casilla.fecha_operativa
                desde = casilla.jornada.inicio
                hasta = casilla.jornada.fin
                if persona.desde < contexto.desde and not any(f < fecha for f in fijas):
                    if not _acredita(Intervalo(desde - regla.minutos, desde), regla.inactividad_acreditada):
                        raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta la jornada anterior o inactividad de borde.")
                if (persona.hasta is None or persona.hasta > contexto.hasta) and not any(f > fecha for f in fijas):
                    if not _acredita(Intervalo(hasta, hasta + regla.minutos), regla.inactividad_acreditada):
                        raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta la jornada posterior o inactividad de borde.")
        yield {
            "type": "BETWEEN_DUTIES",
            "ruleId": fuentes.agregar("LIMIT", (regla.regla, persona.id)),
            "personId": ids[persona.id], "arrivalDates": contexto.a_objeto(), "minMinutes": regla.minutos,
        }


def _cobertura(politicas, personas, fuentes):
    from .materializacion import franja

    if not politicas:
        raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta especificar la cobertura o declarar pisos explícitos.")
    for politica in politicas:
        if not politica.horario_completo:
            raise ErrorPreparacion("INCOMPLETE_CONTEXT", "No se conoce la ventana física de cobertura completa.")
        fronteras = {politica.ventana.inicio, politica.ventana.fin}
        demandas = []
        for demanda in politica.demandas:
            tramo = demanda.franja.interseccion(politica.ventana)
            if tramo is not None:
                demandas.append((demanda, tramo))
                fronteras.update((tramo.inicio, tramo.fin))
        for inicio, fin in pairwise(sorted(fronteras)):
            from heladeria.dominio.tiempo import Intervalo

            vigentes = [d for d, tramo in demandas if tramo.contiene(inicio)]
            if not vigentes or any(d.minimo_empleados is None or d.minimo_total is None for d in vigentes):
                raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta un mínimo físico en la ventana de cobertura.")
            empleados = max(d.minimo_empleados for d in vigentes)
            total = max(d.minimo_total for d in vigentes)
            if any(d.ideal_empleados not in (None, d.minimo_empleados) for d in vigentes):
                raise ErrorPreparacion("UNSUPPORTED_RULE", "El ideal específico de empleados no se proyecta sin distorsión.")
            ideal = max(empleados, total, *(d.ideal_total or 0 for d in vigentes))
            yield {
                "ruleId": fuentes.agregar("COVERAGE", (tuple(d.regla for d in vigentes), inicio, fin)),
                "window": franja(Intervalo(inicio, fin)), "eligiblePersonIds": sorted(personas),
                "minEmployees": empleados, "minTotal": total, "idealTotal": ideal,
            }


def compilar_reglas(reglas, celdas, candidatos, personal, alcance, ids, fuentes):
    contexto = alcance.contexto
    return (
        list(_limites(reglas.limites, celdas, candidatos, personal, contexto, fuentes)),
        list(_descansos(reglas.descansos, celdas, candidatos, personal, contexto, ids, fuentes)),
        list(_cobertura(reglas.cobertura, ids.values(), fuentes)),
    )
