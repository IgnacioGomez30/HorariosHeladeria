"""Preparación coherente del contrato del optimizador y selección para un borrador."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from hashlib import sha256
from types import MappingProxyType
from uuid import uuid4

from heladeria.dominio.francos import Casilla
from heladeria.dominio.personas import Persona
from heladeria.dominio.reglas import DatoPendiente
from heladeria.dominio.tiempo import Intervalo, dia_civil
from heladeria.optimizador.contrato.codec import a_objeto, codificar_solicitud, leer_solicitud
from heladeria.optimizador.contrato.solicitud import verificar_solicitud
from heladeria.validacion import Estado, Informe, ReglasValidacion, validar

from .configuracion import DatosLocales
from .horarios import (
    Borrador, Calendario, Clave, ConflictoRevision, Edicion, EstadoAlmacen, Horarios,
    SolicitudConfirmacion, _minuto,
)


@dataclass(frozen=True)
class Periodo:
    desde: date
    hasta: date

    def __post_init__(self):
        if type(self.desde) is not date or type(self.hasta) is not date or self.desde >= self.hasta:
            raise ValueError("El período necesita fechas válidas y un fin exclusivo posterior.")

    def contiene(self, fecha: date) -> bool:
        return self.desde <= fecha < self.hasta

    def dias(self):
        for numero in range((self.hasta - self.desde).days):
            yield self.desde + timedelta(days=numero)

    def a_objeto(self) -> dict:
        return {"start": self.desde.isoformat(), "endExclusive": self.hasta.isoformat()}


@dataclass(frozen=True)
class AlcanceBusqueda:
    editable: Periodo
    visible: Periodo
    contexto: Periodo
    operacion: str = "GENERATE"

    def __post_init__(self):
        if self.operacion not in {"GENERATE", "REPAIR"}:
            raise ValueError("Operación de planificación desconocida.")
        for periodo in (self.editable, self.visible):
            if self.contexto.desde > periodo.desde or self.contexto.hasta < periodo.hasta:
                raise ValueError("Las fechas editables y visibles deben quedar dentro del contexto.")


@dataclass(frozen=True)
class InsumosBusqueda:
    """Reglas efectivas y procedencia del resolvedor, obtenidas bajo la misma lectura."""

    reglas: ReglasValidacion | None
    vecinos_completos: bool
    version: str
    preferencias: tuple[tuple[str, date], ...] = ()
    paso: int = 1
    perfiles: DatosLocales | None = None
    correcciones: tuple[tuple[Clave, Casilla, str], ...] = ()

    def __post_init__(self):
        if type(self.vecinos_completos) is not bool or not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("Identificá la versión de los insumos y la completitud del contexto.")
        if type(self.paso) is not int or not 1 <= self.paso <= 1440:
            raise ValueError("El paso de materialización debe expresarse en minutos enteros positivos.")
        object.__setattr__(self, "preferencias", tuple(self.preferencias))


type ResolverInsumos = Callable[[EstadoAlmacen, date, date, Calendario], InsumosBusqueda]


class ErrorPreparacion(ValueError):
    def __init__(self, codigo: str, detalle: str):
        self.codigo = codigo
        super().__init__(detalle)


class PropuestaRechazada(ValueError):
    def __init__(self, informe: Informe):
        self.informe = informe
        super().__init__(f"La validación independiente devolvió {informe.estado.value}.")


@dataclass(frozen=True)
class CapturaBusqueda:
    bytes: bytes
    digest: str
    token: str
    estado: EstadoAlmacen
    borrador: Borrador | None
    alcance: AlcanceBusqueda
    sesion: str
    personas: tuple[Persona, ...] = field(repr=False)
    base: Mapping[Clave, Casilla] = field(repr=False)
    fijaciones: Mapping = field(repr=False)
    opciones: Mapping[tuple[str, str], Casilla] = field(repr=False)
    insumos: InsumosBusqueda = field(repr=False)
    corte: int

    @property
    def peticion(self):
        return leer_solicitud(self.bytes)


@dataclass(frozen=True)
class PropuestaVerificada:
    token: str
    digest: str
    selecciones: tuple[tuple[str, str], ...]
    evidencia: str


def _id(*campos) -> str:
    # Los rótulos y los IDs locales nunca se transmiten al motor.
    return sha256(repr(campos).encode("utf-8")).hexdigest()


def _periodo_fisico(periodo: Periodo) -> Intervalo:
    return Intervalo(dia_civil(periodo.desde).inicio, dia_civil(periodo.hasta).inicio)


def _leer(horarios, resolver, alcance, borrador):
    almacen = horarios.almacen
    estado = almacen.estado()
    if estado.configuracion is None:
        raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Falta una revisión de configuración.")
    vigente = almacen.calendario(estado.vigente)
    calendario = Calendario(vigente.casillas.copy(), vigente.fijaciones.copy())
    if borrador is not None:
        actual = horarios._esperado(borrador.id, borrador.generacion)
        if actual != borrador:
            raise ConflictoRevision("El borrador cambió desde la lectura anterior.")
        horarios._comprobar_base(actual, estado)
        solicitud = SolicitudConfirmacion("captura", actual.id, actual.generacion,
                                        alcance.editable.desde, alcance.editable.hasta)
        calendario = horarios._materializar(actual, solicitud)
    personas = almacen.personas(estado.configuracion)
    try:
        insumos = resolver(estado, alcance.contexto.desde, alcance.contexto.hasta,
                           Calendario(calendario.casillas.copy(), calendario.fijaciones.copy()))
    except DatoPendiente as error:
        raise ErrorPreparacion("INCOMPLETE_CONTEXT", str(error)) from error
    if insumos.reglas is None or not insumos.vecinos_completos:
        raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Faltan reglas aplicables o hechos de borde.")
    correcciones = almacen.correcciones(estado.vigente)
    insumos = replace(insumos, correcciones=tuple(
        (clave, casilla, origen) for clave, (casilla, origen) in sorted(correcciones.items())
    ))
    if almacen.estado() != estado:
        raise ConflictoRevision("Los insumos cambiaron durante la captura.")
    return estado, vigente, calendario, personas, insumos


def preparar_busqueda(
    horarios: Horarios, resolver: ResolverInsumos, alcance: AlcanceBusqueda, opciones: Mapping,
    *, sesion: str, borrador: Borrador | None = None,
) -> CapturaBusqueda:
    """Captura el problema y sus dependencias. Una búsqueda jamás crea un borrador."""
    from .materializacion import materializar_modelo

    if not isinstance(sesion, str) or not sesion.strip():
        raise ValueError("Identificá la sesión del almacén.")
    with horarios.almacen.transaccion():
        estado, vigente, calendario, personas, insumos = _leer(horarios, resolver, alcance, borrador)
        corte = _minuto(horarios.reloj())
    sal = _id(estado.conjunto, sesion)
    modelo, candidatos, capacidades = materializar_modelo(
        estado, vigente, calendario, personas, insumos, alcance, corte, sal,
    )
    peticion = {
        "schemaVersion": "1.0", "messageType": "REQUEST", "operation": alcance.operacion,
        "scenario": "GUARANTEED", "requires": sorted(capacidades), "model": modelo, "options": dict(opciones),
    }
    if len(opciones.get("profiles", ())) > 1 or opciones.get("maxProposals", 1) > 1:
        peticion["requires"] = sorted(capacidades | {"diversity-v1"})
    token = _id(estado, borrador, sesion, insumos.version, corte, peticion)
    peticion.update(requestId=str(uuid4()), snapshotToken=token)
    datos = codificar_solicitud(peticion)
    verificar_solicitud(peticion)
    return CapturaBusqueda(
        datos, sha256(datos).hexdigest(), token, estado, borrador, alcance, sesion, personas,
        MappingProxyType(calendario.casillas), MappingProxyType(calendario.fijaciones),
        MappingProxyType(candidatos), insumos, corte,
    )


def _comprobar_vigencia(horarios, resolver, captura):
    if horarios.almacen.estado() != captura.estado:
        raise ConflictoRevision("Cambió el calendario o la configuración de la búsqueda.")
    if horarios.almacen.consumida(captura.peticion.requestId):
        raise ConflictoRevision("Ya se eligió una opción de esta búsqueda. Revisá el borrador.")
    estado, _, calendario, personas, insumos = _leer(horarios, resolver, captura.alcance, captura.borrador)
    if (estado != captura.estado or calendario.casillas != captura.base
            or calendario.fijaciones != captura.fijaciones or personas != captura.personas
            or insumos != captura.insumos):
        raise ConflictoRevision("Cambió el calendario o la configuración de la búsqueda.")
    ahora = horarios.reloj()
    corte = _minuto(ahora)
    if corte < captura.corte:
        raise ConflictoRevision("Cambió el reloj desde la captura.")
    if corte > captura.corte:
        for casilla in captura.opciones.values():
            if casilla.jornada and any(captura.corte < b.inicio <= corte for b in casilla.jornada.bloques):
                raise ConflictoRevision("Comenzó un bloque durante la búsqueda.")
        for fecha in captura.alcance.editable.dias():
            if captura.corte < dia_civil(fecha).fin <= corte:
                raise ConflictoRevision("Transcurrió una fecha del alcance durante la búsqueda.")
    return ahora


def comprobar_vigencia(horarios: Horarios, resolver: ResolverInsumos, captura: CapturaBusqueda) -> None:
    with horarios.almacen.transaccion():
        _comprobar_vigencia(horarios, resolver, captura)


def _verificar_selecciones(captura, propuesta, respuesta) -> PropuestaVerificada:
    datos = propuesta if isinstance(propuesta, Mapping) else a_objeto(propuesta)
    celdas = {c["id"]: c for c in a_objeto(captura.peticion)["model"]["cells"]}
    selecciones = {}
    for asignacion in datos["assignments"]:
        celda, opcion = asignacion["cellId"], asignacion["choiceId"]
        if celda in selecciones or (celda, opcion) not in captura.opciones:
            raise ErrorPreparacion("INVALID_RESPONSE", "La propuesta contiene una selección inválida.")
        declarada = next(o["selection"] for o in celdas[celda]["choices"] if o["id"] == opcion)
        if dict(asignacion["selection"]) != declarada:
            raise ErrorPreparacion("INVALID_RESPONSE", "La opción de la propuesta fue modificada.")
        selecciones[celda] = opcion
    if selecciones.keys() != celdas.keys() or datos["pendingSupportCells"]:
        raise ErrorPreparacion("INVALID_RESPONSE", "La propuesta no resuelve todas las celdas garantizadas.")
    evidencia = {"proposal": datos}
    if respuesta is not None:
        if (respuesta.requestId != captura.peticion.requestId
                or respuesta.snapshotToken != captura.token or respuesta.inputSha256 != captura.digest
                or respuesta.status not in {"OPTIMAL", "FEASIBLE"}
                or datos not in [a_objeto(p) for p in respuesta.proposals]):
            raise ErrorPreparacion("INVALID_RESPONSE", "La propuesta no pertenece al resultado del intento.")
        evidencia.update({k: v for k, v in a_objeto(respuesta).items()
                          if k not in ("proposals", "conditionalPlans")})
    return PropuestaVerificada(captura.token, captura.digest, tuple(sorted(selecciones.items())),
                               json.dumps(evidencia, sort_keys=True, separators=(",", ":")))


def _validar(captura, verificada):
    if (verificada.token, verificada.digest) != (captura.token, captura.digest):
        raise ConflictoRevision("La propuesta pertenece a otra captura.")
    modelo = a_objeto(captura.peticion)["model"]
    celdas = {c["id"]: c for c in modelo["cells"]}
    if len(verificada.selecciones) != len(celdas) or {c for c, _ in verificada.selecciones} != celdas.keys():
        raise ErrorPreparacion("INVALID_RESPONSE", "La propuesta no resuelve el contexto capturado.")
    try:
        elegidas = [(celdas[c]["scope"], captura.opciones[c, o]) for c, o in verificada.selecciones]
    except KeyError as error:
        raise ErrorPreparacion("INVALID_RESPONSE", "La propuesta contiene una opción inexistente.") from error
    contexto = captura.alcance.contexto
    # B05 vuelve a leer reglas fuente y celdas exteriores, sin usar coeficientes del motor.
    informe = validar(
        contexto.desde, contexto.hasta, personas=captura.personas, conservadas=captura.base.values(),
        propuestas=(casilla for _, casilla in elegidas),
        reglas=captura.insumos.reglas, vecinos_completos=captura.insumos.vecinos_completos,
    )
    if informe.estado is not Estado.CUMPLE:
        raise PropuestaRechazada(informe)
    return tuple(Edicion.casilla(casilla) for scope, casilla in elegidas
                 if scope == "EDIT"
                 and captura.base.get((casilla.persona_id, casilla.fecha_operativa)) != casilla)


def verificar_propuesta(horarios: Horarios, resolver: ResolverInsumos, captura: CapturaBusqueda,
                        propuesta, *, respuesta=None) -> PropuestaVerificada:
    verificada = _verificar_selecciones(captura, propuesta, respuesta)
    comprobar_vigencia(horarios, resolver, captura)
    _validar(captura, verificada)
    return verificada


def aplicar_propuesta(horarios: Horarios, resolver: ResolverInsumos, captura: CapturaBusqueda,
                      verificada: PropuestaVerificada) -> Borrador:
    """Vuelve a validar dentro de la transacción y guarda únicamente celdas EDIT."""
    with horarios.almacen.transaccion():
        _comprobar_vigencia(horarios, resolver, captura)
        ediciones = _validar(captura, verificada)
        ahora = _comprobar_vigencia(horarios, resolver, captura)
        if not ediciones:
            raise ValueError("La propuesta no cambia ninguna casilla editable.")
        borrador = captura.borrador or horarios.almacen.crear(captura.estado, ahora)
        guardado = horarios._guardar_ediciones(borrador, ahora, ediciones)
        horarios.almacen.registrar_busqueda(captura.peticion.requestId, guardado.id, captura.token,
                                           captura.digest, captura.bytes, verificada.evidencia)
        return guardado
