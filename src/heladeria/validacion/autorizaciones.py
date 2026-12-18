"""Autorizaciones por fecha operativa y restricciones por intervalo físico."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from heladeria.dominio.disponibilidad import Disponibilidad, Indisponibilidad
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.patrones import DiaLocal, Patron, materializar
from heladeria.dominio.personas import Persona
from heladeria.dominio.reglas import Regla, resolver_regla
from heladeria.dominio.tiempo import Intervalo, Jornada, fecha_hora_local

from .informe import Estado, Hallazgo


@dataclass(frozen=True)
class ReglaFisica:
    """Disponibilidad efectiva durante la franja o excepción física confirmada."""

    regla: str
    persona_id: str
    franja: Intervalo
    valor: Disponibilidad | Indisponibilidad | None

    def __post_init__(self):
        if self.valor is not None and self.valor.persona_id != self.persona_id:
            raise ValueError("La fuente y la regla física deben identificar a la misma persona.")

    @classmethod
    def indisponible(cls, regla: str, fuente: Indisponibilidad) -> 'ReglaFisica':
        return cls(regla, fuente.persona_id, fuente.intervalo, fuente)


@dataclass(frozen=True)
class PatronesAutorizados:
    """Variantes alternativas para una casilla; claves=None indica catálogo pendiente."""

    regla: str
    persona_id: str
    fecha: date
    claves: tuple[str, ...] | None
    versiones: tuple[Regla[Patron | None], ...]
    dia_local: DiaLocal | None = None


@dataclass(frozen=True)
class EstadosAutorizados:
    """Estados compatibles con las licencias y acuerdos de la fecha operativa."""

    persona_id: str
    fecha: date
    permitidos: tuple[EstadoCasilla, ...]


@dataclass(frozen=True)
class Autorizaciones:
    fisicas: tuple[ReglaFisica, ...] = ()
    patrones: tuple[PatronesAutorizados, ...] = ()
    estados: tuple[EstadosAutorizados, ...] = ()


def _comprobar_franja(regla: ReglaFisica, jornada: Jornada) -> Iterator[Hallazgo]:
    trabajados = tuple(tramo for b in jornada.bloques if (tramo := b.interseccion(regla.franja)))
    if not trabajados:
        return
    fecha_op = jornada.fecha_operativa
    recorte = Jornada(jornada.persona_id, fecha_op, trabajados)
    if regla.valor is None:
        estado = Estado.FALTAN_DATOS
        detalle = f"Falta la disponibilidad para la jornada operativa del {fecha_op}."
        tramos = trabajados
    else:
        estado = Estado.INCUMPLE
        detalle = f"Trabajo de la jornada operativa del {fecha_op} en un tramo indisponible."
        if isinstance(regla.valor, Indisponibilidad):
            tramos = regla.valor.conflictos((recorte,))
        else:
            tramos = regla.valor.conflictos(recorte)
    for tramo in tramos:
        fecha_civil = fecha_hora_local(tramo.inicio).date()
        yield Hallazgo(estado, regla.regla, detalle, jornada.persona_id, fecha_civil, tramo,
                       fecha_operativa=fecha_op)


def _admite_patron(fuente: Regla[Patron], persona: Persona, jornada: Jornada, dia: DiaLocal | None) -> bool:
    fecha = jornada.fecha_operativa
    patron = fuente.valor
    if persona.id not in patron.personas or fecha.weekday() not in patron.dias:
        return False
    # Todos los bloques de la variante se desplazan juntos. El primer inicio
    # determina el único ajuste posible, incluso cuando cae fuera de la grilla.
    primera = materializar(fuente, persona, fecha, dia, desplazamiento=patron.desplazamiento_min)
    ajuste = jornada.inicio - primera.inicio
    if not 0 <= ajuste <= patron.desplazamiento_max - patron.desplazamiento_min:
        return False
    return len(primera.bloques) == len(jornada.bloques) and all(
        real.inicio == modelo.inicio + ajuste and real.fin == modelo.fin + ajuste
        for real, modelo in zip(jornada.bloques, primera.bloques)
    )


def _comprobar_patrones(
    politica: PatronesAutorizados, jornada: Jornada, persona: Persona | None,
) -> Iterator[Hallazgo]:
    if persona is not None and not persona.activa(politica.fecha):
        yield Hallazgo(Estado.INCUMPLE, politica.regla, "Jornada fuera de las fechas de actividad.",
                       persona.id, politica.fecha, Intervalo(jornada.inicio, jornada.fin))
        return
    pendientes = []
    if persona is None:
        pendientes.append(f"Falta la ficha de {politica.persona_id}.")
    elif politica.claves is None:
        pendientes.append("Falta el catálogo de variantes autorizadas.")
    else:
        for clave in politica.claves:
            try:
                fuente = resolver_regla(politica.versiones, clave, politica.fecha)
                if _admite_patron(fuente, persona, jornada, politica.dia_local):
                    return
            except ValueError as exc:
                # Una variante sin ancla o con versiones ambiguas sigue sin resolverse.
                pendientes.append(f"{clave}: {exc}")
    if pendientes:
        estado, detalle = Estado.FALTAN_DATOS, " ".join(pendientes)
    else:
        estado = Estado.INCUMPLE
        detalle = "La composición de la jornada no coincide con ninguna variante autorizada."
    yield Hallazgo(estado, politica.regla, detalle, jornada.persona_id, jornada.fecha_operativa,
                   Intervalo(jornada.inicio, jornada.fin))


def comprobar_autorizaciones(
    casillas: tuple[Casilla, ...], personas: dict[str, Persona], autorizaciones: Autorizaciones,
) -> Iterator[Hallazgo]:
    """Recibe casillas efectivas con todos los vecinos físicos del intervalo consultado."""
    por_clave = {(c.persona_id, c.fecha_operativa): c for c in casillas}
    for regla in autorizaciones.estados:
        casilla = por_clave.get((regla.persona_id, regla.fecha))
        if casilla and casilla.estado not in regla.permitidos:
            yield Hallazgo(
                Estado.INCUMPLE, "estado.autorizado",
                "La asignación contradice el franco, licencia o acuerdo de la fecha. Revisá Solicitudes y Personal.",
                regla.persona_id, regla.fecha,
            )
    for casilla in casillas:
        if casilla.jornada is None:
            continue
        for regla in autorizaciones.fisicas:
            if regla.persona_id == casilla.persona_id:
                yield from _comprobar_franja(regla, casilla.jornada)
        for politica in autorizaciones.patrones:
            if politica.persona_id == casilla.persona_id and politica.fecha == casilla.fecha_operativa:
                yield from _comprobar_patrones(politica, casilla.jornada, personas.get(casilla.persona_id))
