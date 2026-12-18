"""Casos de uso del local. Una escritura reemplaza prospectivamente una versión completa."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import pairwise
from typing import Protocol
from uuid import uuid4

from heladeria.dominio.configuracion import (
    DIAS, SEMANA, Apertura, DisponibilidadSemanal, Individual, Necesidad, Perfil,
    RevisionLaboral, Solicitud, TipoSolicitud, Tramo, Variante,
)
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.reglas import ClaseRegla, DatoPendiente, Vigencia

from .horarios import Calendario, ConflictoRevision, ContextoManual, EstadoAlmacen


@dataclass(frozen=True)
class VersionPerfil:
    id: str
    vigencia: Vigencia
    perfil: Perfil
    revision: RevisionLaboral | None = None


@dataclass(frozen=True)
class DatosLocales:
    versiones: tuple[VersionPerfil, ...] = ()
    solicitudes: tuple[Solicitud, ...] = ()

    def __post_init__(self):
        if len({v.id for v in self.versiones}) != len(self.versiones):
            raise ValueError("Hay versiones de configuración duplicadas.")
        for previa, siguiente in pairwise(self.versiones):
            if previa.vigencia.hasta is None or previa.vigencia.hasta > siguiente.vigencia.desde:
                raise ValueError("Las vigencias de configuración se superponen.")
        if len(set(self.solicitudes)) != len(self.solicitudes):
            raise ValueError("Hay solicitudes repetidas.")

    def comprobar_referencias(self, personas: set[str]) -> None:
        for version in self.versiones:
            ids = {i.persona_id for i in version.perfil.individuales}
            if version.revision:
                ids.update(version.revision.personas)
            if not ids <= personas:
                raise ValueError("El perfil hace referencia a personal desconocido.")
        if any(s.persona_id not in personas for s in self.solicitudes):
            raise ValueError("Una solicitud hace referencia a personal desconocido.")

    def version(self, fecha: date) -> VersionPerfil | None:
        return next((v for v in self.versiones if v.vigencia.contiene(fecha)), None)

    def antes_de(self, fecha: date) -> tuple[VersionPerfil, ...]:
        """Recortar la copia heredada sin modificar el historial del original."""
        return tuple(
            replace(v, vigencia=Vigencia(v.vigencia.desde, fecha), id=str(uuid4()))
            if v.vigencia.contiene(fecha) else v
            for v in self.versiones if v.vigencia.desde < fecha
        )

    def aplicar(self, fecha: date, perfil: Perfil, revision: RevisionLaboral | None):
        actual = self.version(fecha)
        if actual and (actual.perfil, actual.revision) == (perfil, revision):
            return self
        futuras = tuple(v for v in self.versiones if v.vigencia.desde > fecha)
        hasta = actual.vigencia.hasta if actual else (futuras[0].vigencia.desde if futuras else None)
        nueva = VersionPerfil(str(uuid4()), Vigencia(fecha, hasta), perfil, revision)
        return replace(self, versiones=(*self.antes_de(fecha), nueva, *futuras))


@dataclass(frozen=True)
class Consulta:
    estado: EstadoAlmacen
    personas: tuple[Persona, ...]
    perfil: Perfil
    solicitudes: tuple[Solicitud, ...]
    vigencia: Vigencia | None
    revision: RevisionLaboral | None


class RepositorioLocal(Protocol):
    def transaccion(self) -> AbstractContextManager[None]: ...
    def lectura(self) -> AbstractContextManager[None]: ...
    def estado(self) -> EstadoAlmacen: ...
    def personas(self, configuracion: str | None) -> tuple[Persona, ...]: ...
    def alta_persona(self, persona: Persona) -> str: ...
    def datos(self, configuracion: str | None) -> DatosLocales: ...
    def guardar_datos(self, datos: DatosLocales) -> str: ...
    def otras_reglas(self, configuracion: str | None) -> bool: ...


class ConfiguracionLocal:
    def __init__(self, repo: RepositorioLocal, demo: bool, hoy: Callable[[], date]):
        self.repo, self.demo, self.hoy = repo, demo, hoy

    def leer(self, fecha: date) -> Consulta:
        with self.repo.lectura():
            estado = self.repo.estado()
            personas = self.repo.personas(estado.configuracion)
            datos = self.repo.datos(estado.configuracion)
            version = datos.version(fecha)
            return Consulta(
                estado, personas, version.perfil if version else Perfil(), datos.solicitudes,
                version.vigencia if version else None, version.revision if version else None,
            )

    def _comprobar(self, esperado: EstadoAlmacen) -> DatosLocales:
        if self.repo.estado() != esperado:
            raise ConflictoRevision("Cambió la base. Cerrá y volvé a abrir el formulario antes de guardar.")
        return self.repo.datos(esperado.configuracion)

    def guardar(self, esperado: EstadoAlmacen, fecha: date, perfil: Perfil,
                revision: RevisionLaboral | None = None) -> str | None:
        with self.repo.transaccion():
            datos = self._comprobar(esperado)
            if revision and revision.revisada > self.hoy():
                raise ValueError("La fecha de la revisión laboral no puede ser futura.")
            if esperado.vigente and fecha < self.hoy():
                raise ValueError("Hay horarios publicados. Elegí una vigencia desde hoy en adelante.")
            nuevos = datos.aplicar(fecha, perfil, revision)
            if nuevos == datos:
                return esperado.configuracion
            return self.repo.guardar_datos(nuevos)

    def editar_persona(self, esperado: EstadoAlmacen, ficha: Persona) -> str:
        return self.guardar_ficha(esperado, self.hoy(), ficha, None, nueva=False)

    def guardar_ficha(self, esperado: EstadoAlmacen, fecha: date, ficha: Persona,
                      individual: Individual | None, *, nueva: bool) -> str:
        """Actualiza la identidad y sus reglas en una única transacción de escritura."""
        with self.repo.transaccion():
            datos = self._comprobar(esperado)
            personas = self.repo.personas(esperado.configuracion)
            previa = next((p for p in personas if p.id == ficha.id), None)
            if (previa is None) != nueva:
                raise ValueError("La identidad no coincide con la ficha. Volvé a abrir Personal.")
            if previa and esperado.vigente and (previa.rol, previa.desde) != (ficha.rol, ficha.desde):
                raise ValueError("Hay publicaciones. Conservá el rol y el alta de esta identidad.")
            if previa and ficha.hasta and previa.hasta != ficha.hasta and esperado.vigente and ficha.hasta < self.hoy():
                raise ValueError("Hay publicaciones. Indicá una baja desde hoy en adelante.")
            if previa and previa.rol != ficha.rol and any(s.persona_id == ficha.id for s in datos.solicitudes):
                raise ValueError("Revisá las solicitudes asociadas antes de modificar el rol.")
            if individual is not None and individual.persona_id != ficha.id:
                raise ValueError("Las reglas no corresponden a la persona elegida.")
            revision = self.repo.alta_persona(ficha)
            if individual is None:
                return revision
            version = datos.version(fecha)
            perfil = version.perfil if version else Perfil()
            if perfil.individual(ficha.id) == individual:
                return revision
            if esperado.vigente and fecha < self.hoy():
                raise ValueError("Hay horarios publicados. Elegí una vigencia desde hoy en adelante.")
            resto = tuple(i for i in perfil.individuales if i.persona_id != ficha.id)
            cambios = replace(perfil, individuales=(*resto, individual))
            # La conformidad laboral no se extiende a condiciones individuales modificadas.
            return self.repo.guardar_datos(datos.aplicar(fecha, cambios, None))

    def solicitudes(self, esperado: EstadoAlmacen, nuevas: tuple[Solicitud, ...]) -> str | None:
        with self.repo.transaccion():
            datos = self._comprobar(esperado)
            personas = {p.id: p for p in self.repo.personas(esperado.configuracion)}
            for s in set(nuevas) - set(datos.solicitudes):
                persona = personas.get(s.persona_id)
                if not persona:
                    raise ValueError("Elegí la persona de la solicitud.")
                if s.tipo in (TipoSolicitud.COMPROMISO, TipoSolicitud.CONSULTA) and persona.rol != Rol.PROPIETARIO:
                    raise ValueError("Solo un propietario puede figurar como apoyo.")
                if s.tipo in (TipoSolicitud.AUSENCIA, TipoSolicitud.FRANCO) and not persona.activa(s.fecha):
                    raise ValueError("La persona no está activa en esa fecha operativa.")
            cambios = replace(datos, solicitudes=nuevas)
            return esperado.configuracion if cambios == datos else self.repo.guardar_datos(cambios)

    def ausencia(self, persona_id: str, fecha: date, esperado: EstadoAlmacen):
        existentes = self.leer(fecha).solicitudes
        nueva = Solicitud(persona_id, fecha, TipoSolicitud.AUSENCIA)
        return self.solicitudes(esperado, tuple(dict.fromkeys((*existentes, nueva))))

    def cargar_ejemplo(self, lunes: date) -> str:
        if not self.demo:
            raise ValueError("El ejemplo se limita al almacén de demostración.")
        if lunes.weekday():
            raise ValueError("El ejemplo comienza un lunes.")
        with self.repo.transaccion():
            estado = self.repo.estado()
            if estado.configuracion or estado.vigente:
                raise ValueError("El ejemplo requiere un almacén vacío. Se conservaron los datos existentes.")
            personas, datos = ejemplo(lunes)
            for ficha in personas:
                self.repo.alta_persona(ficha)
            return self.repo.guardar_datos(datos)

    def _resolver(self, estado: EstadoAlmacen, desde: date, hasta: date):
        from .configuracion_reglas import resolver

        if self.repo.otras_reglas(estado.configuracion):
            raise DatoPendiente("Hay reglas anteriores sin período de cómputo. Revisá el perfil importado.")
        return resolver(self.repo.datos(estado.configuracion), self.repo.personas(estado.configuracion),
                        desde, hasta, self.demo)

    def pendientes(self, estado: EstadoAlmacen, desde: date, hasta: date) -> tuple[str, ...]:
        if self.demo and not self.repo.datos(estado.configuracion).versiones:
            return ()
        try:
            self._resolver(estado, desde, hasta)
        except DatoPendiente as exc:
            return (str(exc),)
        return ()

    def resolver_manual(self, estado: EstadoAlmacen, desde: date, hasta: date,
                        calendario: Calendario) -> ContextoManual:
        try:
            return ContextoManual(self._resolver(estado, desde, hasta).reglas, True)
        except DatoPendiente:
            return ContextoManual(None, False)

    def resolver_busqueda(self, estado: EstadoAlmacen, desde: date, hasta: date, calendario: Calendario):
        from .busqueda import InsumosBusqueda

        with self.repo.lectura():
            resultado = self._resolver(estado, desde, hasta)
            return InsumosBusqueda(resultado.reglas, True, estado.configuracion, resultado.preferencias,
                                   perfiles=self.repo.datos(estado.configuracion))


def ejemplo(lunes: date) -> tuple[tuple[Persona, ...], DatosLocales]:
    """Caso didáctico B18. La actividad completa cabe en una semana cerrada por ambos bordes."""
    fin = lunes + timedelta(days=7)
    personas = tuple(Persona(n, Rol.EMPLEADO, lunes, fin) for n in ("Alma", "Bruno", "Celia", "Darío"))
    personas += (Persona("Alma", Rol.PROPIETARIO, lunes, fin), Persona("Eva", Rol.PROPIETARIO, lunes, fin))
    tarde = Variante(SEMANA, (Tramo("12:00", "18:00"),))
    noche = Variante(SEMANA, (Tramo("18:00", "00:30+1"),))
    partida = Variante(SEMANA, (Tramo("12:00", "16:00"), Tramo("20:00", "00:30+1")))
    corta = Variante(SEMANA, (Tramo("16:00", "20:00"),))
    abierta = Tramo("12:00", "00:30+1")
    fichas = tuple(
        Individual(
            p.id, (DisponibilidadSemanal(SEMANA, abierta),),
            ((noche, tarde), (partida, noche, tarde), (corta, tarde, noche), (tarde, noche),
             (corta,), (tarde,))[i],
            600, (1,) if i == 0 else (), 1 if i < 4 else 0,
            maximo=2880 if i < 4 else 720, meta=2160 if i < 4 else 0, clase=ClaseRegla.PREFERENCIA,
        ) for i, p in enumerate(personas)
    )
    perfil = Perfil(
        tuple(Apertura(d, abierta) for d in DIAS),
        tuple(Necesidad(d, abierta, 1, 1, 1, 2) for d in DIAS),
        individuales=fichas, equidad=True,
    )
    datos = DatosLocales(
        (VersionPerfil(str(uuid4()), Vigencia(lunes, fin), perfil),),
        (Solicitud(personas[0].id, lunes + timedelta(days=6), TipoSolicitud.PREFERENCIA),
         Solicitud(personas[4].id, lunes + timedelta(days=5), TipoSolicitud.COMPROMISO, corta.bloques[0])),
    )
    return personas, datos
