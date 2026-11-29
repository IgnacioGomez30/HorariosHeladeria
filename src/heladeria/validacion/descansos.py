"""Descanso real entre jornadas de la persona en el calendario combinado."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo

from .informe import Estado, Hallazgo


@dataclass(frozen=True)
class DescansoMinimo:
    """Mínimo efectivo en minutos; la inactividad acreditada se expresa en tiempo físico."""

    regla: str
    persona_id: str
    minutos: int | None
    inactividad_acreditada: tuple[Intervalo, ...] = ()

    def __post_init__(self):
        if not self.regla.strip() or not self.persona_id.strip():
            raise ValueError("Indicar regla y persona para el descanso.")
        if self.minutos is not None and (type(self.minutos) is not int or self.minutos < 0):
            raise ValueError("El descanso debe darse en minutos enteros no negativos.")
        object.__setattr__(self, "inactividad_acreditada", tuple(sorted(self.inactividad_acreditada)))


def _acredita(ventana: Intervalo, evidencia: tuple[Intervalo, ...]) -> bool:
    """Permite unir intervalos contiguos, sin completar huecos entre evidencias."""
    cursor = ventana.inicio
    for intervalo in evidencia:
        if intervalo.inicio > cursor:
            break
        cursor = max(cursor, intervalo.fin)
        if cursor >= ventana.fin:
            return True
    return False


def _vecino_desconocido(fecha: date, paso: int, persona: Persona,
                        por_fecha: dict[date, Casilla]) -> date | None:
    """Cruza fechas libres documentadas hasta el vecino o el límite de la actividad."""
    dia = fecha.toordinal() + paso
    fin = persona.hasta.toordinal() if persona.hasta else date.max.toordinal() + 1
    while persona.desde.toordinal() <= dia < fin:
        dia_operativo = date.fromordinal(dia)
        casilla = por_fecha.get(dia_operativo)
        if casilla is None or (casilla.estado is EstadoCasilla.SIN_ASIGNAR
                               and persona.rol is Rol.EMPLEADO):
            return dia_operativo
        if casilla.jornada is not None:
            return None
        dia += paso
    return None


def _comprobar_minimo(casillas: dict[date, Casilla], persona: Persona, regla: DescansoMinimo,
                      desde: date, hasta: date) -> Iterator[Hallazgo]:
    jornadas = sorted((c.jornada for c in casillas.values() if c.jornada is not None),
                      key=lambda j: j.fecha_operativa)
    interiores = [j for j in jornadas if desde <= j.fecha_operativa < hasta]
    pares = [(a, b) for a, b in pairwise(jornadas)
             if a.fecha_operativa < hasta and b.fecha_operativa >= desde]
    minimo = regla.minutos
    if minimo is None:
        if interiores or pares:
            yield Hallazgo(Estado.FALTAN_DATOS, regla.regla, "Falta el mínimo de descanso.",
                           persona.id, desde)
        return
    if minimo == 0:
        return

    for anterior, siguiente in pares:
        pausa = siguiente.inicio - anterior.fin
        if pausa < minimo:
            # Con solape o extremos contiguos no hay intervalo libre positivo.
            franja = Intervalo(anterior.fin, siguiente.inicio) if pausa > 0 else None
            yield Hallazgo(Estado.INCUMPLE, regla.regla,
                           f"Descanso insuficiente entre las jornadas de {anterior.fecha_operativa} "
                           f"y {siguiente.fecha_operativa}.",
                           persona.id, siguiente.fecha_operativa, franja, minimo, max(0, pausa))

    for jornada in interiores:
        for paso, lado, ventana in (
            (-1, "anterior", Intervalo(jornada.inicio - minimo, jornada.inicio)),
            (1, "posterior", Intervalo(jornada.fin, jornada.fin + minimo)),
        ):
            falta = _vecino_desconocido(jornada.fecha_operativa, paso, persona, casillas)
            if falta is not None and not _acredita(ventana, regla.inactividad_acreditada):
                yield Hallazgo(Estado.FALTAN_DATOS, regla.regla,
                               f"Falta el horario {lado} de {falta} o evidencia de inactividad "
                               "que cubra el descanso requerido.",
                               persona.id, jornada.fecha_operativa, ventana, minimo)


def comprobar_descansos(casillas: tuple[Casilla, ...], personas: dict[str, Persona],
                        reglas: tuple[DescansoMinimo, ...], desde: date,
                        hasta: date) -> Iterator[Hallazgo]:
    """Comprueba jornadas interiores y su enlace con los vecinos ya conservados."""
    for regla in reglas:
        persona = personas.get(regla.persona_id)
        if persona is None:
            yield Hallazgo(Estado.FALTAN_DATOS, regla.regla, "Falta la ficha para evaluar el descanso.",
                           regla.persona_id, desde)
            continue
        por_fecha = {c.fecha_operativa: c for c in casillas if c.persona_id == persona.id}
        yield from _comprobar_minimo(por_fecha, persona, regla, desde, hasta)
