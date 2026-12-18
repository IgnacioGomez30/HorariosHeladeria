"""Modelos inmutables de los mensajes 1.0 y su contenido.

Los nombres de campos coinciden con los del esquema. El códec comprueba la
representación JSON y conserva las colecciones como tuplas.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


Estado = Literal['WORK', 'FIXED_OFF', 'ROTATING_OFF', 'ABSENCE', 'UNASSIGNED']
Perfil = Literal['BALANCED', 'IDEAL_COVERAGE', 'LESS_OWNER']

@dataclass(frozen=True, slots=True, kw_only=True)
class Franja:
    start: str
    end: str

@dataclass(frozen=True, slots=True, kw_only=True)
class Periodo:
    start: str
    endExclusive: str

@dataclass(frozen=True, slots=True, kw_only=True)
class BloqueTrabajo:
    start: str
    end: str
    support: Literal['NONE', 'COMMITTED', 'TO_COMMIT']

@dataclass(frozen=True, slots=True, kw_only=True)
class Seleccion:
    kind: Estado
    blocks: tuple[BloqueTrabajo, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class Opcion:
    id: str
    selection: Seleccion
    sourceIds: tuple[str, ...]
    preferencePenalty: int

@dataclass(frozen=True, slots=True, kw_only=True)
class PersonaModelo:
    id: str
    role: Literal['EMPLOYEE', 'OWNER']

@dataclass(frozen=True, slots=True, kw_only=True)
class Celda:
    id: str
    personId: str
    day: str
    scope: Literal['EDIT', 'WITNESS', 'FIXED']
    choices: tuple[Opcion, ...]
    baseline: Seleccion | None
    locks: tuple[FijacionDia | FijacionBloque, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class FijacionDia:
    mode: Literal['DAY']
    value: Seleccion
    sourceId: str

@dataclass(frozen=True, slots=True, kw_only=True)
class FijacionBloque:
    mode: Literal['BLOCK']
    value: BloqueTrabajo
    sourceId: str

@dataclass(frozen=True, slots=True, kw_only=True)
class Termino:
    cellId: str
    choiceId: str
    coefficient: int

@dataclass(frozen=True, slots=True, kw_only=True)
class Limite:
    ruleId: str
    measure: Literal[
        'OP_MINUTES', 'REAL_MINUTES', 'WORK_DAYS', 'FIXED_OFF', 'ROTATING_OFF', 'NIGHT_UNITS',
        'OTHER_COUNT'
    ]
    terms: tuple[Termino, ...]
    constant: int
    min: int | None = None
    max: int | None = None
    targetMinutes: int | None = None

@dataclass(frozen=True, slots=True, kw_only=True)
class DescansoEntreJornadas:
    type: Literal['BETWEEN_DUTIES']
    ruleId: str
    personId: str
    arrivalDates: Periodo
    minMinutes: int

@dataclass(frozen=True, slots=True, kw_only=True)
class DescansoEnVentana:
    type: Literal['UNINTERRUPTED_IN_WINDOW']
    ruleId: str
    personId: str
    window: Franja
    minMinutes: int

@dataclass(frozen=True, slots=True, kw_only=True)
class CoberturaModelo:
    ruleId: str
    window: Franja
    eligiblePersonIds: tuple[str, ...]
    minEmployees: int
    minTotal: int
    idealTotal: int

@dataclass(frozen=True, slots=True, kw_only=True)
class Fuente:
    id: str
    revisionId: str
    kind: Literal[
        'PATTERN', 'CALENDAR', 'AVAILABILITY', 'EXCEPTION', 'LIMIT', 'COVERAGE',
        'LOCK', 'FAIRNESS', 'SUPPORT', 'PERSON', 'PREFERENCE', 'HISTORY'
    ]

@dataclass(frozen=True, slots=True, kw_only=True)
class DiaHistorico:
    personId: str
    day: str
    selection: Seleccion
    revisionId: str

@dataclass(frozen=True, slots=True, kw_only=True)
class Oportunidad:
    saturday: str
    eligibleDays: tuple[str, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class MiembroEquidad:
    personId: str
    group: str
    month: str
    eligible: tuple[Oportunidad, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class ReglaEquidad:
    ruleId: str
    targetMonth: str
    windowMonths: int
    monthlyGoal: int
    debtCapUnits: int
    weekendDays: tuple[Literal['FRI', 'SAT', 'SUN'], ...]
    creditMode: Literal['ANY', 'ALL']
    creditKinds: tuple[Literal['ROTATING_OFF', 'FIXED_OFF'], ...]
    calendarDayFree: bool
    members: tuple[MiembroEquidad, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class OpcionesBusqueda:
    profiles: tuple[Perfil, ...]
    timeLimitMs: int
    seed: int
    threads: int
    minMaterialMinutes: int
    fairnessToleranceUnits: tuple[int, ...]
    maxProposals: int

@dataclass(frozen=True, slots=True, kw_only=True)
class Modelo:
    timeZone: Literal['America/Argentina/Mendoza']
    tzdataVersion: str
    editPeriod: Periodo
    visiblePeriod: Periodo
    contextPeriod: Periodo
    people: tuple[PersonaModelo, ...]
    sources: tuple[Fuente, ...]
    cells: tuple[Celda, ...]
    bounds: tuple[Limite, ...]
    rest: tuple[DescansoEntreJornadas | DescansoEnVentana, ...]
    coverage: tuple[CoberturaModelo, ...]
    history: tuple[DiaHistorico, ...]
    fairness: tuple[ReglaEquidad, ...]
    candidateDomainComplete: bool
    boundaryComplete: bool

@dataclass(frozen=True, slots=True, kw_only=True)
class Solicitud:
    schemaVersion: Literal['1.0']
    requestId: str
    snapshotToken: str
    messageType: Literal['REQUEST']
    operation: Literal['GENERATE', 'REPAIR']
    requires: tuple[str, ...]
    scenario: Literal['GUARANTEED', 'IF_SUPPORT_COMMITS']
    model: Modelo
    options: OpcionesBusqueda

@dataclass(frozen=True, slots=True, kw_only=True)
class Asignacion:
    cellId: str
    choiceId: str
    selection: Seleccion

@dataclass(frozen=True, slots=True, kw_only=True)
class Metrica:
    id: str
    value: int
    unit: Literal['PEOPLE', 'CELLS', 'MINUTES', 'PERSON_MINUTES', 'FAIRNESS_UNITS', 'POINTS', 'EVENTS']

@dataclass(frozen=True, slots=True, kw_only=True)
class Nivel:
    level: str
    incumbent: int
    lowerBound: int | None = None
    proven: bool

@dataclass(frozen=True, slots=True, kw_only=True)
class DetalleEquidad:
    personId: str
    group: str
    ruleId: str
    targetUnits: int
    creditUnits: int
    priorUnits: int
    debtUnits: int
    monthDeficitUnits: int
    creditedSaturdays: tuple[str, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class Propuesta:
    id: str
    profile: Perfil
    assignments: tuple[Asignacion, ...]
    pendingSupportCells: tuple[str, ...]
    metrics: tuple[Metrica, ...]
    levels: tuple[Nivel, ...]
    fairnessByMember: tuple[DetalleEquidad, ...]
    changes: tuple[str, ...]

@dataclass(frozen=True, slots=True, kw_only=True)
class Diagnostico:
    code: str
    ruleIds: tuple[str, ...]
    cellIds: tuple[str, ...]
    window: Franja | None = None
    evidence: Literal[
        'INPUT', 'PRECHECK', 'SUFFICIENT_CORE', 'VALIDATED_SHORTFALL', 'SEARCH_LIMIT', 'CANCEL',
        'INTERNAL'
    ]

@dataclass(frozen=True, slots=True, kw_only=True)
class MetadatosBusqueda:
    elapsedMs: int
    seed: int
    threads: int

@dataclass(frozen=True, slots=True, kw_only=True)
class Respuesta:
    schemaVersion: Literal['1.0']
    requestId: str
    snapshotToken: str
    messageType: Literal['RESPONSE']
    inputSha256: str
    engineVersion: str
    capabilities: tuple[str, ...]
    solverVersion: str
    status: Literal[
        'OPTIMAL', 'FEASIBLE', 'INFEASIBLE', 'UNKNOWN', 'INVALID_INPUT', 'CANCELLED',
        'ENGINE_ERROR'
    ]
    stopReason: Literal[
        'COMPLETED', 'TIME_LIMIT', 'RESOURCE_LIMIT', 'CANCEL', 'INVALID_INPUT', 'ENGINE_ERROR',
        'NO_PROOF'
    ]
    proposals: tuple[Propuesta, ...]
    conditionalPlans: tuple[Propuesta, ...]
    diagnostics: tuple[Diagnostico, ...]
    searchMetadata: MetadatosBusqueda

@dataclass(frozen=True, slots=True, kw_only=True)
class Cancelacion:
    schemaVersion: Literal['1.0']
    messageType: Literal['CANCEL']
    requestId: str
