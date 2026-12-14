"""Resultado de comprobar un horario en memoria con las reglas aplicables."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from heladeria.dominio.tiempo import Intervalo


class Estado(StrEnum):
    CUMPLE = "cumple"
    INCUMPLE = "incumple"
    FALTAN_DATOS = "faltan datos"


@dataclass(frozen=True)
class Hallazgo:
    estado: Estado
    regla: str
    detalle: str
    persona_id: str | None = None
    fecha: date | None = None
    franja: Intervalo | None = None
    esperado: int | None = None
    observado: int | None = None
    fecha_operativa: date | None = None


@dataclass(frozen=True)
class Informe:
    hallazgos: tuple[Hallazgo, ...]

    @property
    def estado(self) -> Estado:
        estados = {h.estado for h in self.hallazgos}
        if Estado.INCUMPLE in estados:
            return Estado.INCUMPLE
        if Estado.FALTAN_DATOS in estados:
            return Estado.FALTAN_DATOS
        return Estado.CUMPLE
