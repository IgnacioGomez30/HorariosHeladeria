"""Vista semanal coherente y alta de personal para el circuito manual."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from heladeria.dominio.francos import Casilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, dia_civil, fecha_hora_local

from .configuracion import ConfiguracionLocal
from .horarios import (
    AlmacenHorarios, Borrador, Clave, ConflictoRevision, Edicion, EstadoAlmacen,
    Fijacion, Horarios, ResolverContexto, _minuto,
)


class ErrorPersistencia(RuntimeError):
    """Un error de infraestructura impidió terminar la operación."""


@dataclass(frozen=True)
class PresenciaEntrante:
    fecha_operativa: date
    franja: Intervalo
    desfases: tuple[int, int] | None = None


@dataclass(frozen=True)
class PresentacionPublicada:
    casilla: Casilla
    etiqueta: str
    rol: Rol
    origen: str
    desfases: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class CeldaSemana:
    fecha: date
    casilla: Casilla | None
    activa: bool
    fijaciones: tuple[Fijacion, ...]
    etiqueta: str
    origen: str | None
    desfases: tuple[tuple[int, int], ...] | None
    entrantes: tuple[PresenciaEntrante, ...]


@dataclass(frozen=True)
class FilaSemana:
    persona_id: str
    etiqueta: str
    rol: Rol | None
    celdas: tuple[CeldaSemana, ...]
    persona: Persona | None


@dataclass(frozen=True)
class Semana:
    lunes: date
    fechas: tuple[date, ...]
    filas: tuple[FilaSemana, ...]
    estado: EstadoAlmacen
    borrador: Borrador | None
    puede_rehacer: bool
    pendientes_configuracion: tuple[str, ...]


class AlmacenAgenda(AlmacenHorarios, Protocol):
    def alta_persona(self, persona: Persona) -> str: ...
    def presentacion(self, revision: str, clave: Clave) -> PresentacionPublicada | None: ...


def fechas_de_semana(fecha: date) -> tuple[date, ...]:
    if type(fecha) is not date:
        raise ValueError("Indicá una fecha para abrir la semana.")
    lunes = fecha - timedelta(days=fecha.weekday())
    try:
        return tuple(lunes + timedelta(days=dia) for dia in range(7))
    except OverflowError as exc:
        raise ValueError("La semana excede el calendario disponible.") from exc


def _presencias_entrantes(
    casillas: Iterable[Casilla], fechas: tuple[date, ...],
    presentacion: Callable[[Casilla], PresentacionPublicada | None],
) -> dict[Clave, list[PresenciaEntrante]]:
    por_celda = defaultdict(list)
    ventanas = tuple((fecha, dia_civil(fecha)) for fecha in fechas)
    for casilla in casillas:
        if casilla.jornada is None:
            continue
        for fecha, ventana in ventanas:
            if fecha == casilla.fecha_operativa:
                continue
            for ordinal, bloque in enumerate(casilla.jornada.bloques):
                franja = ventana.interseccion(bloque)
                if franja is not None:
                    publicada = presentacion(casilla)
                    desfases = None
                    if publicada is not None:
                        inicio, fin = publicada.desfases[ordinal]
                        if franja.inicio != bloque.inicio:
                            inicio = _desfase_local(franja.inicio)
                        if franja.fin != bloque.fin:
                            fin = _desfase_local(franja.fin)
                        desfases = inicio, fin
                    por_celda[casilla.persona_id, fecha].append(
                        PresenciaEntrante(casilla.fecha_operativa, franja, desfases)
                    )
    return por_celda


def _desfase_local(minuto: int) -> int:
    return fecha_hora_local(minuto).utcoffset() // timedelta(minutes=1)


class AgendaSemanal(Horarios):
    almacen: AlmacenAgenda
    configuracion: ConfiguracionLocal | None = None

    def __init__(
        self, almacen: AlmacenAgenda, resolver: ResolverContexto, reloj: Callable[[], datetime],
        *, modo: str, pendientes_configuracion: tuple[str, ...] = (),
    ):
        super().__init__(almacen, resolver, reloj)
        self.modo = modo
        self.pendientes_configuracion = pendientes_configuracion

    def hoy(self) -> date:
        """Fecha civil de Mendoza, independientemente de la zona del equipo."""
        return fecha_hora_local(_minuto(self.reloj())).date()

    def autosalvar_en_nuevo(self, esperado: EstadoAlmacen, *ediciones: Edicion) -> Borrador:
        """Crea y edita sobre la misma base que estaba visible al abrir el editor."""
        with self.almacen.transaccion():
            estado = self.almacen.estado()
            if estado != esperado:
                raise ConflictoRevision(
                    "Cambió el horario vigente o su configuración. Volvé a abrir la casilla desde la vista actual."
                )
            ahora = self.reloj()
            borrador = self.almacen.crear(estado, ahora)
            return self._guardar_ediciones(borrador, ahora, ediciones)

    def alta(self, persona: Persona) -> str:
        with self.almacen.transaccion():
            estado = self.almacen.estado()
            for actual in self.almacen.personas(estado.configuracion):
                if actual.id == persona.id and actual != persona:
                    raise ValueError("Este ID ya pertenece a una ficha existente.")
            return self.almacen.alta_persona(persona)

    def cargar_semana(self, fecha: date, borrador_id: str | None = None) -> Semana:
        fechas = fechas_de_semana(fecha)
        with self.almacen.transaccion():
            estado = self.almacen.estado()
            personal = {p.id: p for p in self.almacen.personas(estado.configuracion)}
            borrador = self.almacen.borrador(borrador_id) if borrador_id is not None else None
            revision = estado.vigente if borrador is None else borrador.base
            calendario = (self.almacen.calendario(revision) if borrador is None
                          else self._materializar(borrador))
            puede_rehacer = (borrador is not None and borrador.publicado is None
                             and self.almacen.tiene_paso(borrador, borrador.cursor + 1))

            presentadas: dict[Clave, PresentacionPublicada | None] = {}

            def presentacion(casilla: Casilla) -> PresentacionPublicada | None:
                if revision is None:
                    return None
                clave = casilla.persona_id, casilla.fecha_operativa
                if clave not in presentadas:
                    dato = self.almacen.presentacion(revision, clave)
                    presentadas[clave] = dato if dato is not None and dato.casilla == casilla else None
                return presentadas[clave]

            entrantes = _presencias_entrantes(calendario.casillas.values(), fechas, presentacion)
            fijaciones = defaultdict(list)
            for fijacion in calendario.fijaciones:
                fijaciones[fijacion.clave].append(fijacion)
            visibles = {p.id for p in personal.values() if any(p.activa(dia) for dia in fechas)}
            visibles.update(pid for pid, dia in calendario.casillas if dia in fechas)
            visibles.update(pid for pid, _ in entrantes)
            filas = []
            for pid in visibles:
                persona = personal.get(pid)
                etiqueta = persona.distintivo if persona else pid
                rol = persona.rol if persona else None
                celdas = []
                primera_publicacion = None
                for dia in fechas:
                    clave = pid, dia
                    casilla = calendario.casillas.get(clave)
                    publicada = presentacion(casilla) if casilla is not None else None
                    primera_publicacion = primera_publicacion or publicada
                    celdas.append(CeldaSemana(
                        dia, casilla, persona is not None and persona.activa(dia),
                        tuple(fijaciones.get(clave, ())), publicada.etiqueta if publicada else etiqueta,
                        publicada.origen if publicada else None,
                        publicada.desfases if publicada else None,
                        tuple(entrantes.get(clave, ())),
                    ))
                if primera_publicacion is not None and borrador is None:
                    etiqueta, rol = primera_publicacion.etiqueta, primera_publicacion.rol
                filas.append(FilaSemana(pid, etiqueta, rol, tuple(celdas), persona))
            filas.sort(key=lambda fila: (fila.rol is Rol.PROPIETARIO, fila.etiqueta.casefold(), fila.persona_id))
            pendientes = self.pendientes_configuracion
            if self.configuracion is not None:
                pendientes = self.configuracion.pendientes(estado, fechas[0], fechas[-1] + timedelta(days=1))
            return Semana(
                fechas[0], fechas, tuple(filas), estado, borrador, puede_rehacer, pendientes,
            )
