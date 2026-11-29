"""Validación de horarios en memoria, compartida por los casos de uso."""

from .descansos import DescansoMinimo
from .informe import Estado, Hallazgo, Informe
from .manual import ReglasValidacion, validar

__all__ = ["DescansoMinimo", "Estado", "Hallazgo", "Informe", "ReglasValidacion", "validar"]
