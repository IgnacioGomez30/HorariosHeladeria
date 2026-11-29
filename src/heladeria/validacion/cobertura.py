"""Cobertura garantizada del calendario combinado, medida sobre intervalos físicos."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from types import MappingProxyType

from heladeria.dominio.francos import Casilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, fecha_hora_local

from .informe import Estado, Hallazgo


@dataclass(frozen=True)
class Demanda:
    """Pisos de una regla efectiva para la franja. None indica un piso pendiente."""

    regla: str
    fecha: date
    franja: Intervalo
    minimo_empleados: int | None
    minimo_total: int | None
    ideal_empleados: int | None = None
    ideal_total: int | None = None

    def __post_init__(self):
        if not self.regla.strip() or type(self.fecha) is not date:
            raise ValueError("Cada demanda requiere una regla y su fecha operativa.")
        for minimo, ideal in ((self.minimo_empleados, self.ideal_empleados),
                              (self.minimo_total, self.ideal_total)):
            for valor in (minimo, ideal):
                if valor is not None and (type(valor) is not int or valor < 0):
                    raise ValueError("La demanda se expresa en cantidades enteras no negativas.")
            if minimo is not None and ideal is not None and ideal < minimo:
                raise ValueError("El ideal de cobertura debe alcanzar el mínimo de su colectivo.")


@dataclass(frozen=True)
class Cobertura:
    """Ventana de análisis y reglas aplicables, incluidos los pisos explícitos de cero.

    horario_completo declara si se conocen todos los bloques que tocan la ventana,
    incluidos los exteriores por fecha operativa. Los compromisos son los aprobados.
    """

    ventana: Intervalo
    demandas: tuple[Demanda, ...]
    horario_completo: bool
    compromisos: Mapping[str, tuple[Intervalo, ...]] = field(default_factory=dict)

    def __post_init__(self):
        if type(self.horario_completo) is not bool:
            raise ValueError("Indicar si se conoce todo el horario de la ventana de cobertura.")
        object.__setattr__(self, "demandas", tuple(self.demandas))
        object.__setattr__(self, "compromisos", MappingProxyType(
            {clave: tuple(tramos) for clave, tramos in self.compromisos.items()}
        ))


def comprobar_cobertura(
    casillas: tuple[Casilla, ...], personas: dict[str, Persona], cobertura: Cobertura,
) -> Iterator[Hallazgo]:
    ventana = cobertura.ventana
    bloques = []
    for casilla in casillas:
        persona = personas.get(casilla.persona_id)
        if not casilla.jornada or (persona and not persona.activa(casilla.fecha_operativa)):
            continue
        for bloque in casilla.jornada.bloques:
            cruce = ventana.interseccion(bloque)
            if cruce:
                bloques.append((casilla.persona_id, cruce))

    bordes = {ventana.inicio, ventana.fin}
    intervalos = [d.franja for d in cobertura.demandas]
    intervalos.extend(b for _, b in bloques)
    intervalos.extend(c for tramos in cobertura.compromisos.values() for c in tramos)
    for intervalo in intervalos:
        comun = ventana.interseccion(intervalo)
        if comun:
            bordes.update((comun.inicio, comun.fin))

    for inicio, fin in pairwise(sorted(bordes)):
        tramo = Intervalo(inicio, fin)
        demandas = [d for d in cobertura.demandas if d.franja.contiene(inicio)]
        if not demandas:
            yield Hallazgo(Estado.FALTAN_DATOS, "cobertura.demanda",
                           "Falta declarar la demanda de este tramo.",
                           fecha=fecha_hora_local(inicio).date(), franja=tramo)
            continue

        presentes = {clave for clave, bloque in bloques if bloque.contiene(inicio)}
        sin_ficha = presentes - personas.keys()
        empleados = {p for p in presentes - sin_ficha if personas[p].rol is Rol.EMPLEADO}
        propietarios = presentes - sin_ficha - empleados
        apoyo = {p for p in propietarios if any(
            c.contiene(inicio) for c in cobertura.compromisos.get(p, ())
        )}
        for demanda in demandas:
            for colectivo, minimo, observados in (
                ("empleados", demanda.minimo_empleados, len(empleados)),
                ("personas garantizadas", demanda.minimo_total, len(empleados) + len(apoyo)),
            ):
                if minimo is None:
                    yield Hallazgo(Estado.FALTAN_DATOS, demanda.regla,
                                   f"Falta el mínimo de {colectivo}.",
                                   fecha=demanda.fecha, franja=tramo)
                    continue
                if observados >= minimo:
                    continue
                estado = Estado.INCUMPLE
                detalle = f"El tramo requiere {minimo} {colectivo} y tiene {observados} acreditados."
                if not cobertura.horario_completo:
                    estado = Estado.FALTAN_DATOS
                    detalle += " Falta horario del contexto para comprobar el mínimo."
                if sin_ficha:
                    detalle += f" Falta la ficha de {', '.join(sorted(sin_ficha))}."
                    if observados + len(sin_ficha) >= minimo:
                        estado = Estado.FALTAN_DATOS
                if colectivo == "personas garantizadas" and propietarios - apoyo:
                    pendientes = ", ".join(sorted(propietarios - apoyo))
                    detalle += f" Apoyo asignado sin compromiso en esta franja: {pendientes}."
                yield Hallazgo(estado, demanda.regla, detalle, fecha=demanda.fecha,
                               franja=tramo, esperado=minimo, observado=observados)
