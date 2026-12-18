"""Casos de uso del circuito manual. El almacén y el reloj se inyectan."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol

from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, dia_civil
from heladeria.validacion import Estado, Hallazgo, Informe, ReglasValidacion, validar

type Clave = tuple[str, date]


class ConflictoRevision(RuntimeError):
    """La edición o la publicación requiere recargar su base."""


class CambioProtegido(ValueError):
    """El cambio alteraría una fijación o un valor ya iniciado."""


class ConfirmacionRechazada(ValueError):
    def __init__(self, informe: Informe):
        self.informe = informe
        super().__init__(f"El calendario {informe.estado.value}.")


@dataclass(frozen=True)
class EstadoAlmacen:
    conjunto: str
    vigente: str | None
    configuracion: str | None
    epoca: int


@dataclass(frozen=True)
class Borrador:
    id: str
    base: str | None
    configuracion: str | None
    epoca: int
    generacion: int
    cursor: int
    guardado: str
    publicado: str | None


@dataclass(frozen=True)
class Fijacion:
    clave: Clave
    bloque: Intervalo | None = None

    @property
    def alcance(self) -> str:
        if self.bloque is None:
            return "CELL"
        return f"{self.bloque.inicio}/{self.bloque.fin}"


@dataclass(frozen=True)
class Edicion:
    clave: Clave
    valor: Casilla | Fijacion
    quitar: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.valor, Casilla):
            if self.quitar or self.clave != (self.valor.persona_id, self.valor.fecha_operativa):
                raise ValueError("La edición debe identificar la casilla que modifica.")
        elif not isinstance(self.valor, Fijacion) or self.clave != self.valor.clave:
            raise ValueError("La edición debe identificar la fijación que modifica.")

    @classmethod
    def casilla(cls, valor: Casilla) -> 'Edicion':
        return cls((valor.persona_id, valor.fecha_operativa), valor)


@dataclass
class Calendario:
    casillas: dict[Clave, Casilla]
    fijaciones: dict[Fijacion, Casilla | Intervalo]

    def aplicar(self, edicion: Edicion, corte: int | None) -> None:
        clave, valor = edicion.clave, edicion.valor
        if isinstance(valor, Casilla):
            anterior = self.casillas.get(clave)
            if valor == anterior:
                return
            comprobar_transicion(clave, anterior, valor, corte)
            for fijacion, congelado in self.fijaciones.items():
                if fijacion.clave == clave and _valor_fijado(valor, fijacion) != congelado:
                    raise CambioProtegido(f"La edición altera una fijación de {clave}.")
            self.casillas[clave] = valor
            return

        actual = _valor_fijado(self.casillas.get(clave), valor)
        if actual is None or isinstance(actual, Casilla) and actual.estado is EstadoCasilla.SIN_ASIGNAR:
            raise ValueError(f"No hay un valor asignado para fijar en {clave}.")
        _comprobar_fijacion(valor, actual, corte)
        if edicion.quitar:
            if valor not in self.fijaciones:
                raise ValueError(f"No existe la fijación de {clave}.")
            del self.fijaciones[valor]
        else:
            self.fijaciones[valor] = actual


def _comprobar_fijacion(fijacion: Fijacion, valor: Casilla | Intervalo, corte: int | None) -> None:
    if corte is None:
        return
    fecha = fijacion.clave[1]
    bloques = (valor,) if isinstance(valor, Intervalo) else _bloques(valor)
    inicio = bloques[0].inicio if bloques else dia_civil(fecha).inicio
    if inicio <= corte:
        raise CambioProtegido(f"La fijación de {fijacion.clave} afecta un valor iniciado.")


def _bloques(casilla: Casilla | None) -> tuple[Intervalo, ...]:
    return casilla.jornada.bloques if casilla and casilla.jornada else ()


def _valor_fijado(casilla: Casilla | None, fijacion: Fijacion) -> Casilla | Intervalo | None:
    if fijacion.bloque is None:
        return casilla
    return fijacion.bloque if fijacion.bloque in _bloques(casilla) else None


def comprobar_transicion(clave: Clave, anterior: Casilla | None, nueva: Casilla, corte: int | None) -> None:
    if corte is None or anterior == nueva:
        return
    iniciados_antes = tuple(b for b in _bloques(anterior) if b.inicio <= corte)
    iniciados_despues = tuple(b for b in _bloques(nueva) if b.inicio <= corte)
    if iniciados_antes != iniciados_despues:
        raise CambioProtegido(f"La edición altera bloques ya iniciados de {clave}.")
    if dia_civil(clave[1]).fin <= corte:
        # Una jornada de ayer puede seguir en curso después de la medianoche,
        # incluso en la pausa antes de su próximo bloque publicado.
        partida_en_curso = iniciados_antes and any(b.inicio > corte for b in _bloques(anterior))
        if not partida_en_curso:
            raise CambioProtegido(f"La fecha operativa {clave[1]} ya pasó.")


def comprobar_publicacion(anterior: Calendario, nuevo: Calendario, corte: int) -> None:
    for clave, casilla in nuevo.casillas.items():
        comprobar_transicion(clave, anterior.casillas.get(clave), casilla, corte)
    for fijacion in anterior.fijaciones.keys() | nuevo.fijaciones.keys():
        antes, despues = anterior.fijaciones.get(fijacion), nuevo.fijaciones.get(fijacion)
        if antes != despues:
            if antes is not None:
                _comprobar_fijacion(fijacion, antes, corte)
            if despues is not None:
                _comprobar_fijacion(fijacion, despues, corte)


@dataclass(frozen=True)
class ContextoManual:
    reglas: ReglasValidacion | None
    vecinos_completos: bool


@dataclass(frozen=True)
class SolicitudConfirmacion:
    intento: str
    borrador: str
    generacion: int
    desde: date
    hasta: date

    def __post_init__(self) -> None:
        if not isinstance(self.intento, str) or not self.intento.strip():
            raise ValueError("La confirmación requiere una clave de intento.")
        if type(self.desde) is not date or type(self.hasta) is not date or self.desde >= self.hasta:
            raise ValueError("Indicá un alcance operativo no vacío con fin exclusivo.")


class AlmacenHorarios(Protocol):
    def transaccion(self) -> AbstractContextManager[None]: ...
    def estado(self) -> EstadoAlmacen: ...
    def personas(self, configuracion: str | None) -> tuple[Persona, ...]: ...
    def calendario(self, revision: str | None) -> Calendario: ...
    def abiertos(self) -> tuple[Borrador, ...]: ...
    def borrador(self, identificador: str) -> Borrador: ...
    def crear(self, estado: EstadoAlmacen, ahora: datetime) -> Borrador: ...
    def cambios(self, borrador: Borrador) -> tuple[Edicion, ...]: ...
    def guardar(self, borrador: Borrador, ediciones: tuple[Edicion, ...], ahora: datetime) -> None: ...
    def mover(self, borrador: Borrador, cursor: int, ahora: datetime) -> None: ...
    def tiene_paso(self, borrador: Borrador, cursor: int) -> bool: ...
    def actualizar_config(self, borrador: Borrador, estado: EstadoAlmacen, ahora: datetime) -> None: ...
    def confirmada(self, solicitud: SolicitudConfirmacion) -> str | None: ...
    def publicar(self, solicitud: SolicitudConfirmacion, borrador: Borrador,
                 estado: EstadoAlmacen, anterior: Calendario, nuevo: Calendario,
                 contexto: ContextoManual, ahora: datetime) -> str: ...


type ResolverContexto = Callable[[EstadoAlmacen, date, date, Calendario], ContextoManual]
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _minuto(ahora: datetime) -> int:
    if ahora.utcoffset() is None:
        raise ValueError("El reloj debe informar un instante con zona horaria.")
    diferencia = ahora.astimezone(UTC) - _EPOCH
    return diferencia.days * 1440 + diferencia.seconds // 60


class Horarios:
    def __init__(self, almacen: AlmacenHorarios, resolver: ResolverContexto,
                 reloj: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.almacen = almacen
        self.resolver = resolver
        self.reloj = reloj

    def abrir_borrador(self) -> Borrador:
        with self.almacen.transaccion():
            return self.almacen.crear(self.almacen.estado(), self.reloj())

    def borradores(self) -> tuple[Borrador, ...]:
        with self.almacen.transaccion():
            return self.almacen.abiertos()

    def vigente(self) -> tuple[str | None, Calendario]:
        with self.almacen.transaccion():
            revision = self.almacen.estado().vigente
            return revision, self.almacen.calendario(revision)

    def historico(self, revision: str) -> Calendario:
        with self.almacen.transaccion():
            return self.almacen.calendario(revision)

    def _materializar(self, borrador: Borrador,
                      solicitud: SolicitudConfirmacion | None = None) -> Calendario:
        calendario = self.almacen.calendario(borrador.base)
        for edicion in self.almacen.cambios(borrador):
            if solicitud is None or solicitud.desde <= edicion.clave[1] < solicitud.hasta:
                calendario.aplicar(edicion, None)
        return calendario

    def recuperar(self, identificador: str) -> tuple[Borrador, Calendario]:
        with self.almacen.transaccion():
            borrador = self.almacen.borrador(identificador)
            return borrador, self._materializar(borrador)

    def _esperado(self, identificador: str, generacion: int) -> Borrador:
        borrador = self.almacen.borrador(identificador)
        if type(generacion) is not int or borrador.generacion != generacion or borrador.publicado:
            raise ConflictoRevision("El borrador cambió o ya fue confirmado.")
        return borrador

    def autosalvar(self, identificador: str, generacion: int, *ediciones: Edicion) -> Borrador:
        with self.almacen.transaccion():
            borrador = self._esperado(identificador, generacion)
            return self._guardar_ediciones(borrador, self.reloj(), ediciones)

    def _guardar_ediciones(self, borrador: Borrador, ahora: datetime,
                           ediciones: tuple[Edicion, ...]) -> Borrador:
        if not ediciones:
            raise ValueError("Indicá al menos una edición.")
        calendario = self._materializar(borrador)
        corte = _minuto(ahora)
        for edicion in ediciones:
            calendario.aplicar(edicion, corte)
        self.almacen.guardar(borrador, ediciones, ahora)
        return self.almacen.borrador(borrador.id)

    def deshacer(self, identificador: str, generacion: int) -> Borrador:
        return self._mover(identificador, generacion, -1)

    def rehacer(self, identificador: str, generacion: int) -> Borrador:
        return self._mover(identificador, generacion, 1)

    def _mover(self, identificador: str, generacion: int, delta: int) -> Borrador:
        with self.almacen.transaccion():
            borrador = self._esperado(identificador, generacion)
            cursor = borrador.cursor + delta
            if cursor < 0 or not self.almacen.tiene_paso(borrador, cursor):
                raise ValueError("No hay más ediciones en esa dirección.")
            self.almacen.mover(borrador, cursor, self.reloj())
            return self.almacen.borrador(identificador)

    def revisar_configuracion(self, identificador: str, generacion: int) -> Borrador:
        with self.almacen.transaccion():
            borrador = self._esperado(identificador, generacion)
            estado = self.almacen.estado()
            if borrador.base != estado.vigente:
                raise ConflictoRevision("Cambió el horario vigente. Compará el borrador con la cabeza nueva.")
            self.almacen.actualizar_config(borrador, estado, self.reloj())
            return self.almacen.borrador(identificador)

    def _comprobar(self, estado: EstadoAlmacen, anterior: Calendario, nuevo: Calendario,
                   desde: date, hasta: date) -> tuple[Informe, ContextoManual]:
        contexto = self.resolver(estado, desde, hasta,
                                 Calendario(nuevo.casillas.copy(), nuevo.fijaciones.copy()))
        informe = validar(
            desde, hasta, personas=self.almacen.personas(estado.configuracion),
            conservadas=anterior.casillas.values(),
            propuestas=(valor for clave, valor in nuevo.casillas.items()
                        if anterior.casillas.get(clave) != valor),
            reglas=contexto.reglas, vecinos_completos=contexto.vecinos_completos,
        )
        if estado.configuracion is None:
            informe = Informe((*informe.hallazgos, Hallazgo(
                Estado.FALTAN_DATOS, "configuracion", "Falta la revisión de configuración.")))
        return informe, contexto

    def evaluar_vigente(self, desde: date, hasta: date) -> Informe:
        """Comprueba el horario vigente contra las reglas actuales sin publicarlo."""
        with self.almacen.transaccion():
            estado = self.almacen.estado()
            calendario = self.almacen.calendario(estado.vigente)
            informe, _ = self._comprobar(estado, calendario, calendario, desde, hasta)
            return informe

    def previsualizar(self, solicitud: SolicitudConfirmacion) -> Informe:
        with self.almacen.transaccion():
            borrador = self._esperado(solicitud.borrador, solicitud.generacion)
            estado = self.almacen.estado()
            self._comprobar_base(borrador, estado)
            anterior = self.almacen.calendario(borrador.base)
            nuevo = self._materializar(borrador, solicitud)
            comprobar_publicacion(anterior, nuevo, _minuto(self.reloj()))
            informe, _ = self._comprobar(estado, anterior, nuevo, solicitud.desde, solicitud.hasta)
            return self._con_cambios(informe, anterior, nuevo, solicitud.desde)

    @staticmethod
    def _con_cambios(informe: Informe, anterior: Calendario, nuevo: Calendario, fecha: date) -> Informe:
        if anterior != nuevo:
            return informe
        return Informe((*informe.hallazgos, Hallazgo(
            Estado.FALTAN_DATOS, "alcance.sin_cambios",
            "El rango autorizado no contiene cambios efectivos.", fecha=fecha,
        )))

    @staticmethod
    def _comprobar_base(borrador: Borrador, estado: EstadoAlmacen) -> None:
        if borrador.base != estado.vigente:
            raise ConflictoRevision("Cambió el horario vigente. Compará ambas revisiones.")
        if (borrador.configuracion, borrador.epoca) != (estado.configuracion, estado.epoca):
            raise ConflictoRevision("Cambiaron los insumos. Revisá la configuración actual.")

    def confirmar(self, solicitud: SolicitudConfirmacion) -> str:
        with self.almacen.transaccion():
            publicada = self.almacen.confirmada(solicitud)
            if publicada is not None:
                return publicada
            borrador = self._esperado(solicitud.borrador, solicitud.generacion)
            estado = self.almacen.estado()
            self._comprobar_base(borrador, estado)
            anterior = self.almacen.calendario(borrador.base)
            nuevo = self._materializar(borrador, solicitud)
            comprobar_publicacion(anterior, nuevo, _minuto(self.reloj()))
            informe, contexto = self._comprobar(estado, anterior, nuevo, solicitud.desde, solicitud.hasta)
            informe = self._con_cambios(informe, anterior, nuevo, solicitud.desde)
            if informe.estado is not Estado.CUMPLE:
                raise ConfirmacionRechazada(informe)
            ahora = self.reloj()
            # Una validación larga puede atravesar el inicio de un bloque.
            comprobar_publicacion(anterior, nuevo, _minuto(ahora))
            if self.almacen.estado() != estado or self.almacen.borrador(borrador.id) != borrador:
                raise ConflictoRevision("La base cambió durante la validación.")
            return self.almacen.publicar(solicitud, borrador, estado, anterior, nuevo, contexto, ahora)

    def corregir_historia(self, esperado: EstadoAlmacen, valor: Casilla, fuente: str) -> None:
        """Reclasifica una fecha libre pasada con procedencia sin reescribir el plan oficial."""
        admisibles = {EstadoCasilla.FRANCO_FIJO, EstadoCasilla.FRANCO_ROTATIVO, EstadoCasilla.AUSENCIA}
        if not fuente.strip() or not fuente.isprintable() or len(fuente) > 100:
            raise ValueError("Identificá la constancia de la corrección en hasta 100 caracteres.")
        with self.almacen.transaccion():
            if self.almacen.estado() != esperado or not esperado.vigente:
                raise ConflictoRevision("Cambió el horario de referencia. Volvé a abrir el historial.")
            ahora = self.reloj()
            if dia_civil(valor.fecha_operativa).fin > _minuto(ahora):
                raise ValueError("Solo se corrigen fechas terminadas.")
            clave = valor.persona_id, valor.fecha_operativa
            original = self.almacen.presentacion(esperado.vigente, clave)
            if (not original or original.rol != Rol.EMPLEADO or original.casilla.estado not in admisibles
                    or valor.estado not in admisibles):
                raise ValueError("Elegí un franco o ausencia de un empleado ya confirmado.")
            efectiva = self.almacen.correcciones(esperado.vigente).get(clave, (original.casilla,))[0]
            if valor != efectiva:
                self.almacen.registrar_correccion(original.origen, valor, fuente.strip(), ahora)
