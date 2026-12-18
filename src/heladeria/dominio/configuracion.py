"""Políticas reutilizables y hechos fechados del local. Ningún valor comercial implícito."""

import re
from dataclasses import dataclass
from datetime import date, time
from enum import StrEnum
from itertools import pairwise

from .francos import CupoFrancos
from .patrones import Especial, HoraLocal, Horario
from .reglas import ClaseRegla
from .tiempo import Intervalo

DIAS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
SEMANA = tuple(range(7))
ESPECIALES = {"Feriado": Especial.FERIADO, "Víspera": Especial.VISPERA}


def hora(valor: str) -> HoraLocal:
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d(?:\+1)?", valor):
        raise ValueError("Usá horas de 00:00 a 23:59. Para el día siguiente agregá +1, por ejemplo 01:00+1.")
    return HoraLocal(time.fromisoformat(valor[:5]), int(valor.endswith("+1")))


def selector(valor: str) -> int | date | Especial:
    if valor in DIAS:
        return DIAS.index(valor)
    if valor in ESPECIALES:
        return ESPECIALES[valor]
    try:
        fecha = date.fromisoformat(valor)
        if fecha.isoformat() == valor:
            return fecha
    except ValueError:
        pass
    raise ValueError("Indicá un día semanal, Feriado, Víspera o una fecha AAAA-MM-DD.")


def _unicos(valores, nombre: str):
    if len(valores) != len(set(valores)):
        raise ValueError(f"Hay {nombre} repetidos.")


def _dias(dias: tuple[int, ...]):
    _unicos(dias, "días")
    if not dias or any(type(d) is not int or d not in SEMANA for d in dias):
        raise ValueError("Seleccioná al menos un día de lunes a domingo.")


def _minutos(*valores):
    if any(v is not None and (type(v) is not int or not 0 <= v <= 7*1440) for v in valores):
        raise ValueError("Los minutos deben ser enteros entre 0 y 10 080.")


@dataclass(frozen=True)
class Tramo:
    inicio: str
    fin: str

    def __post_init__(self):
        if self.extremos[1] <= self.extremos[0]:
            raise ValueError("El fin debe ser posterior al inicio. Indicá +1 al cruzar medianoche.")

    @property
    def extremos(self) -> tuple[int, int]:
        def minuto(valor: str) -> int:
            h = hora(valor)
            return h.hora.hour * 60 + h.hora.minute + 1440 * h.dias
        return minuto(self.inicio), minuto(self.fin)

    def en(self, fecha: date) -> Intervalo:
        return Intervalo(hora(self.inicio).resolver(fecha), hora(self.fin).resolver(fecha))


@dataclass(frozen=True)
class Apertura:
    dia: str
    publico: Tramo | None   # None indica cerrado explícito
    prioridad: int = 0

    def __post_init__(self):
        especial = isinstance(selector(self.dia), Especial)
        if type(self.prioridad) is not int or not 0 <= self.prioridad <= 99 or (not especial and self.prioridad):
            raise ValueError("Solo feriado y víspera admiten una prioridad entre 0 y 99.")

    def horario(self) -> Horario:
        if self.publico is None:
            return Horario(cerrado=True)
        return Horario(hora(self.publico.inicio), hora(self.publico.fin))


@dataclass(frozen=True)
class Necesidad:
    dia: str
    tramo: Tramo
    empleados: int
    total: int
    ideal_empleados: int | None = None
    ideal_total: int | None = None

    def __post_init__(self):
        selector(self.dia)
        for piso, ideal in ((self.empleados, self.ideal_empleados), (self.total, self.ideal_total)):
            if type(piso) is not int or not 0 <= piso <= 999:
                raise ValueError("Indicá los dos mínimos entre 0 y 999. El cero debe ser explícito.")
            if ideal is not None and (type(ideal) is not int or not piso <= ideal <= 999):
                raise ValueError("Cada ideal debe alcanzar el mínimo del mismo grupo y no superar 999.")


@dataclass(frozen=True)
class Variante:
    dias: tuple[int, ...]
    bloques: tuple[Tramo, ...]
    antes: int = 0
    despues: int = 0

    def __post_init__(self):
        _dias(self.dias)
        if not 1 <= len(self.bloques) <= 32:
            raise ValueError("Cada jornada requiere de uno a 32 bloques.")
        if any(a.extremos[1] > b.extremos[0] for a, b in pairwise(self.bloques)):
            raise ValueError("Ordená los bloques de la jornada y corregí las superposiciones.")
        _minutos(self.antes, self.despues)
        if self.bloques[0].extremos[0] < self.antes or self.bloques[-1].extremos[1]+self.despues >= 2880:
            raise ValueError("La ventana debe permanecer entre la fecha operativa y las 23:59 del día siguiente.")


@dataclass(frozen=True)
class DisponibilidadSemanal:
    dias: tuple[int, ...]
    tramo: Tramo

    def __post_init__(self):
        _dias(self.dias)


@dataclass(frozen=True)
class Individual:
    persona_id: str
    disponibilidad: tuple[DisponibilidadSemanal, ...]
    variantes: tuple[Variante, ...]
    descanso: int | None
    fijos: tuple[int, ...] | None
    rotativos: int | None
    minimo: int | None = None
    maximo: int | None = None
    meta: int | None = None
    clase: ClaseRegla | None = None
    maximo_diario: int | None = None

    def __post_init__(self):
        if self.fijos is not None:
            _unicos(self.fijos, "francos fijos")
            CupoFrancos(frozenset(self.fijos), self.rotativos or 0)
        if self.rotativos is not None:
            CupoFrancos(frozenset(self.fijos or ()), self.rotativos)
        _minutos(self.descanso, self.minimo, self.maximo, self.meta, self.maximo_diario)
        if self.minimo is not None and self.maximo is not None and self.minimo > self.maximo:
            raise ValueError("El mínimo semanal supera el máximo semanal.")
        if (self.meta is None) != (self.clase is None):
            raise ValueError("Completá tanto la meta semanal como su carácter obligatorio o preferente.")
        if self.clase is ClaseRegla.OBLIGATORIA and not (
            (self.minimo is None or self.meta >= self.minimo) and
            (self.maximo is None or self.meta <= self.maximo)
        ):
            raise ValueError("La meta obligatoria está fuera de los límites semanales.")


@dataclass(frozen=True)
class Perfil:
    aperturas: tuple[Apertura, ...] = ()
    cobertura: tuple[Necesidad, ...] = ()
    feriados: tuple[date, ...] = ()
    individuales: tuple[Individual, ...] = ()
    equidad: bool = False

    def __post_init__(self):
        _unicos([a.dia for a in self.aperturas], "selectores de apertura")
        _unicos(self.feriados, "feriados")
        _unicos([i.persona_id for i in self.individuales], "perfiles individuales")
        dias = {a.dia for a in self.aperturas}
        por_dia = {}
        for n in self.cobertura:
            if n.dia not in dias:
                raise ValueError(f"Agregá el horario del local para {n.dia} antes de indicar cobertura.")
            por_dia.setdefault(n.dia, []).append(n.tramo.extremos)
        for dia, tramos in por_dia.items():
            if any(a[1] > b[0] for a, b in pairwise(sorted(tramos))):
                raise ValueError(f"Las franjas de cobertura de {dia} se superponen. Separalas por hora.")

    def individual(self, persona_id: str) -> Individual | None:
        return next((i for i in self.individuales if i.persona_id == persona_id), None)


class TipoSolicitud(StrEnum):
    PREFERENCIA = "Preferiría librar"
    AUSENCIA = "Ausencia o licencia operativa"
    FRANCO = "Franco operativo acordado"
    DIA_CIVIL = "Día civil sin presencia"
    IMPEDIMENTO = "No puede trabajar en la franja"
    COMPROMISO = "Apoyo acordado en la franja"
    CONSULTA = "Apoyo a consultar"
    INACTIVIDAD = "Inactividad acreditada en la franja"


@dataclass(frozen=True)
class Solicitud:
    persona_id: str
    fecha: date
    tipo: TipoSolicitud
    tramo: Tramo | None = None
    fuente: str = ""

    def __post_init__(self):
        por_hora = self.tipo in (
            TipoSolicitud.IMPEDIMENTO, TipoSolicitud.COMPROMISO,
            TipoSolicitud.CONSULTA, TipoSolicitud.INACTIVIDAD,
        )
        if por_hora != (self.tramo is not None):
            raise ValueError("Indicá ambos extremos únicamente para solicitudes por franja.")
        if self.tipo is TipoSolicitud.INACTIVIDAD and not self.fuente.strip():
            raise ValueError("Identificá la fuente de la inactividad acreditada.")


@dataclass(frozen=True)
class RevisionLaboral:
    regimen: str
    fuente: str
    responsable: str
    revisada: date
    personas: tuple[str, ...]
    obligaciones_sin_soporte: bool

    def __post_init__(self):
        if not self.personas or not all(v.strip() for v in (self.regimen, self.fuente, self.responsable)):
            raise ValueError("Indicá régimen, fuente, responsable y personal alcanzado.")
        _unicos(self.personas, "responsables del perfil")
