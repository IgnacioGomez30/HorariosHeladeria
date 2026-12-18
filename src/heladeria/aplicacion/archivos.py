"""Contratos del intercambio y proyección de datos permitidos para el personal."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol

from heladeria.dominio.francos import EstadoCasilla

from .agenda import PresentacionPublicada


@dataclass(frozen=True)
class VistaCopia:
    archivo: Path
    fecha: datetime
    modo: str
    conjunto: str
    revision: str | None
    esquema: int
    digest: str
    base: str
    sesion: str


@dataclass(frozen=True)
class VistaConfiguracion:
    archivo: Path
    desde: date
    nuevas: tuple[str, ...]
    modificadas: tuple[str, ...]
    omitidas: tuple[str, ...]
    cambios_reglas: bool
    publicaciones: int
    digest: str
    base: str
    sesion: str

    @property
    def coincide(self) -> bool:
        return not (self.nuevas or self.modificadas or self.omitidas or self.cambios_reglas)


@dataclass(frozen=True)
class Publicacion:
    revision: str
    fecha: datetime


@dataclass(frozen=True)
class FilaPublica:
    dia: date
    persona: str
    detalle: tuple[str, ...]


@dataclass(frozen=True)
class SemanaPublica:
    lunes: date
    publicacion: Publicacion
    modo: str
    filas: tuple[FilaPublica, ...]


def _hora(dia: date, minuto: int, desfase: int) -> str:
    reloj = datetime(1970, 1, 1) + timedelta(minutes=minuto + desfase)
    diferencia = (reloj.date() - dia).days
    cambio = "" if not diferencia else f" {diferencia:+} día" + ("s" if abs(diferencia) != 1 else "")
    return reloj.strftime("%H:%M") + cambio


def fila_publica(dato: PresentacionPublicada) -> FilaPublica:
    """Los desfases, rótulos y turnos son los congelados al confirmar."""
    celda = dato.casilla
    dia = celda.fecha_operativa
    if celda.jornada:
        detalle = tuple(
            f"{_hora(dia, b.inicio, ini)} – {_hora(dia, b.fin, fin)}"
            for b, (ini, fin) in zip(celda.jornada.bloques, dato.desfases, strict=True)
        )
    else:
        detalle = ({
            EstadoCasilla.FRANCO_FIJO: "Franco fijo",
            EstadoCasilla.FRANCO_ROTATIVO: "Franco rotativo",
            EstadoCasilla.AUSENCIA: "Ausente",
            EstadoCasilla.SIN_ASIGNAR: "Sin asignar",
        }[celda.estado],)
    return FilaPublica(dia, dato.etiqueta, detalle)


class Archivos(Protocol):
    def publicaciones(self) -> tuple[Publicacion, ...]: ...
    def semana(self, revision: str, fecha: date) -> SemanaPublica: ...
    def guardar_configuracion(self, destino: Path) -> Path: ...
    def previsualizar_configuracion(self, archivo: Path, desde: date) -> VistaConfiguracion: ...
    def aplicar_configuracion(self, vista: VistaConfiguracion, *,
                              desactivar_omitidos: bool = False) -> str | None: ...
    def respaldar(self, directorio: Path) -> Path: ...
    def respaldar_si_corresponde(self) -> Path | None: ...
    def frecuencia(self) -> tuple[int, int]: ...
    def programar(self, dias: int, conservar: int) -> None: ...
    def ultima_copia(self) -> datetime | None: ...
    def previsualizar_copia(self, archivo: Path) -> VistaCopia: ...
    def restaurar(self, vista: VistaCopia) -> Path: ...
