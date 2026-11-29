"""Límites configurados sobre fechas operativas del calendario efectivo."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from heladeria.dominio.francos import Casilla, CupoFrancos, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.reglas import DatoPendiente, MetaMinutos, Regla, resolver_regla

from .informe import Estado, Hallazgo


_DIA = timedelta(days=1)


@dataclass(frozen=True)
class RangoMinutos:
    minimo: int | None = None
    maximo: int | None = None

    def __post_init__(self):
        cotas = [c for c in (self.minimo, self.maximo) if c is not None]
        if not cotas or any(type(c) is not int or c < 0 for c in cotas):
            raise ValueError("Se necesita al menos un límite de minutos entero no negativo.")
        if self.minimo is not None and self.maximo is not None and self.minimo > self.maximo:
            raise ValueError("El mínimo supera el máximo configurado.")


@dataclass(frozen=True)
class MaximoConsecutivos:
    dias: int

    def __post_init__(self):
        if type(self.dias) is not int or self.dias < 0:
            raise ValueError("El máximo de fechas consecutivas debe ser un entero no negativo.")


type Limite = RangoMinutos | MetaMinutos | CupoFrancos | MaximoConsecutivos


@dataclass(frozen=True)
class LimitePeriodo:
    """La regla fuente identifica la unidad; [desde, hasta) es su ventana de cómputo.

    Un cupo se solicita para un ciclo lunes–domingo. Una racha se comprueba en
    las ventanas de días consecutivos que intersectan el rango, incluidos vecinos conservados.
    """

    persona_id: str
    clave: str
    desde: date
    hasta: date
    versiones: tuple[Regla[Limite | None], ...]
    transicion: Regla[Limite] | None = None

    def __post_init__(self):
        if self.desde >= self.hasta:
            raise ValueError("La ventana del límite debe contener al menos una fecha.")
        object.__setattr__(self, "versiones", tuple(self.versiones))

    def fechas(self):
        for dias in range((self.hasta - self.desde).days):
            yield self.desde + _DIA * dias

    def hallazgo(self, estado, detalle, fecha, esperado=None, observado=None):
        return Hallazgo(estado, self.clave, detalle, persona_id=self.persona_id,
                        fecha=fecha, esperado=esperado, observado=observado)


def _valor(politica: LimitePeriodo) -> Limite:
    transicion = politica.transicion
    if transicion is not None:
        if (transicion.clave != politica.clave or transicion.vigencia.desde != politica.desde
                or transicion.vigencia.hasta != politica.hasta):
            raise DatoPendiente("La regla transitoria debe cubrir la clave y el ciclo exactos.")
        return resolver_regla((transicion,), politica.clave, politica.desde).valor

    valor = resolver_regla(politica.versiones, politica.clave, politica.desde).valor
    for fecha in politica.fechas():
        siguiente = resolver_regla(politica.versiones, politica.clave, fecha).valor
        if siguiente != valor:
            raise DatoPendiente(f"El límite cambia el {fecha}; falta la regla aplicable al ciclo.")
    return valor


def _desconocida(casilla: Casilla | None, persona: Persona) -> bool:
    return casilla is None or (casilla.estado is EstadoCasilla.SIN_ASIGNAR and persona.rol is Rol.EMPLEADO)


def _rachas(politica, maximo, persona, por_fecha):
    finales = {fecha: maximo for fecha in politica.fechas()}
    # La edición también puede completar una serie que termina en una jornada
    # conservada posterior. Aplicar la versión que rige en esa última fecha.
    for (identidad, fecha), casilla in por_fecha.items():
        if identidad != persona.id or fecha < politica.hasta or casilla.jornada is None:
            continue
        vigentes = [r for r in politica.versiones if r.clave == politica.clave and r.vigencia.contiene(fecha)]
        if not vigentes:
            continue
        try:
            valor = resolver_regla(vigentes, politica.clave, fecha).valor
        except DatoPendiente as exc:
            if (fecha - politica.hasta).days < maximo:
                yield politica.hallazgo(Estado.FALTAN_DATOS, str(exc), fecha)
            continue
        if isinstance(valor, MaximoConsecutivos) and (fecha - politica.hasta).days < valor.dias:
            finales[fecha] = valor.dias

    for fecha, dias in sorted(finales.items()):
        if not persona.activa(fecha) or (fecha - persona.desde).days < dias:
            continue
        # Basta un día libre conocido en esta ventana para descartar el exceso,
        # incluso si faltan otros días de la misma ventana.
        faltante = None
        for retroceso in range(dias + 1):
            dia = fecha - retroceso * _DIA
            casilla = por_fecha.get((persona.id, dia))
            if _desconocida(casilla, persona):
                if faltante is None:
                    faltante = dia
            elif casilla.estado is not EstadoCasilla.TRABAJO:
                break
        else:
            if faltante is not None:
                yield politica.hallazgo(Estado.FALTAN_DATOS, "Falta la asignación para medir la racha.", faltante)
            else:
                yield politica.hallazgo(Estado.INCUMPLE, "Excede los días consecutivos.", fecha, dias, dias + 1)


def _comprobar_periodo(politica, valor, persona, por_fecha):
    if isinstance(valor, MaximoConsecutivos):
        yield from _rachas(politica, valor.dias, persona, por_fecha)
        return

    if isinstance(valor, CupoFrancos):
        if politica.desde.weekday() != 0 or politica.hasta - politica.desde != 7 * _DIA:
            yield politica.hallazgo(Estado.FALTAN_DATOS, "Se requiere el ciclo completo de lunes a domingo.",
                                    politica.desde)
            return
        parcial = not (persona.activa(politica.desde) and persona.activa(politica.hasta - _DIA))
        if parcial and politica.transicion is None:
            yield politica.hallazgo(Estado.FALTAN_DATOS, "Falta el cupo de esta semana de actividad parcial.",
                                    politica.desde)
            return

        if politica.transicion is None and all(
            (c := por_fecha.get((persona.id, fecha))) is not None and c.estado is EstadoCasilla.AUSENCIA
            for fecha in politica.fechas()
        ):
            yield politica.hallazgo(Estado.FALTAN_DATOS, "Falta el cupo aplicable a la semana de ausencia.",
                                    politica.desde)
            return

    completas = True
    minutos = rotativos = 0
    for fecha in politica.fechas():
        if not persona.activa(fecha):
            continue
        casilla = por_fecha.get((persona.id, fecha))
        if _desconocida(casilla, persona):
            completas = False
            yield politica.hallazgo(Estado.FALTAN_DATOS, "Falta una asignación del período.", fecha)
            continue
        if casilla.jornada:
            minutos += casilla.jornada.minutos
        if isinstance(valor, CupoFrancos):
            fijo_esperado = fecha.weekday() in valor.dias_fijos
            fijo_asignado = casilla.estado is EstadoCasilla.FRANCO_FIJO
            if fijo_asignado != fijo_esperado:
                yield politica.hallazgo(Estado.INCUMPLE, "El franco fijo difiere de lo pactado.", fecha,
                                        int(fijo_esperado), int(fijo_asignado))
            rotativos += casilla.estado is EstadoCasilla.FRANCO_ROTATIVO

    fecha = politica.desde
    if isinstance(valor, CupoFrancos):
        if rotativos > valor.rotativos or (completas and rotativos != valor.rotativos):
            yield politica.hallazgo(Estado.INCUMPLE, "Cantidad de francos rotativos adicionales.",
                                    fecha, valor.rotativos, rotativos)
    elif isinstance(valor, MetaMinutos):
        if minutos != valor.minutos and (completas or minutos > valor.minutos):
            estado = Estado.CUMPLE if valor.admite(minutos) else Estado.INCUMPLE
            yield politica.hallazgo(estado, "Desvío de la meta de minutos operativos.", fecha,
                                    valor.minutos, minutos)
    elif isinstance(valor, RangoMinutos):
        if valor.maximo is not None and minutos > valor.maximo:
            yield politica.hallazgo(Estado.INCUMPLE, "Supera el máximo de minutos operativos.",
                                    fecha, valor.maximo, minutos)
        if completas and valor.minimo is not None and minutos < valor.minimo:
            yield politica.hallazgo(Estado.INCUMPLE, "No alcanza el mínimo de minutos operativos.",
                                    fecha, valor.minimo, minutos)
    else:
        yield politica.hallazgo(Estado.FALTAN_DATOS, "Tipo de límite sin comprobador.", fecha)


def comprobar_limites(casillas: tuple[Casilla, ...], personas: dict[str, Persona],
                      limites: Iterable[LimitePeriodo]) -> tuple[Hallazgo, ...]:
    """Evalúa el calendario combinado, incluidas las fechas exteriores del ciclo."""
    por_fecha = {(c.persona_id, c.fecha_operativa): c for c in casillas}
    hallazgos = []
    for politica in limites:
        persona = personas.get(politica.persona_id)
        if persona is None:
            hallazgos.append(politica.hallazgo(Estado.FALTAN_DATOS, "Falta la ficha de la persona.",
                                               politica.desde))
            continue
        try:
            valor = _valor(politica)
        except DatoPendiente as exc:
            hallazgos.append(politica.hallazgo(Estado.FALTAN_DATOS, str(exc), politica.desde))
            continue
        hallazgos.extend(_comprobar_periodo(politica, valor, persona, por_fecha))
    return tuple(dict.fromkeys(hallazgos))
