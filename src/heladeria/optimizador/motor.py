"""Modelo CP-SAT de opciones finitas y búsqueda lexicográfica local."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise
from threading import Event, Thread
from time import monotonic
from typing import Any

from ortools import __version__ as VERSION_ORTOOLS
from ortools.sat.python import cp_model as cp

from .contrato.errores import ErrorContrato
from .contrato.solicitud import CAPACIDADES, EPOCA, MAX_ENTERO, verificar_solicitud
from .equidad_cp import compilar_equidad
from .metricas import cambia, diferencia, evaluar, intervalo, material, minutos_apoyo, prioridades

MAX_RELACIONES = 2_000_000
MAX_HILOS = 64
_METRICAS_EQUIDAD = ("WORST_DEBT", "TOTAL_DEBT", "MONTH_DEFICIT")

type Objeto = Mapping[str, Any]
type Expresion = cp.LinearExpr | int


@dataclass(frozen=True)
class Opcion:
    celda: Objeto
    datos: Objeto
    variable: cp.IntVar
    bloques: tuple[tuple[int, int], ...]

    @property
    def clave(self) -> tuple[str, str]:
        return self.celda["id"], self.datos["id"]


class _Interrumpida(Exception):
    def __init__(self, motivo: str):
        self.motivo = motivo


class _Contradiccion(Exception):
    def __init__(self, diagnostico: dict):
        self.diagnostico = diagnostico


class _Control:
    def __init__(self, limite: int, cancelar: Event | None):
        self.inicio = monotonic()
        self.fin = self.inicio + limite / 1000
        self.cancelar = cancelar
        self.relaciones = 0

    def revisar(self, cantidad: int = 0) -> None:
        if self.cancelar is not None and self.cancelar.is_set():
            raise _Interrumpida("CANCEL")
        if monotonic() >= self.fin:
            raise _Interrumpida("TIME_LIMIT")
        self.relaciones += cantidad
        if self.relaciones > MAX_RELACIONES:
            raise _Interrumpida("RESOURCE_LIMIT")


def _diagnostico(codigo, evidencia, reglas=(), celdas=(), ventana=None) -> dict:
    datos = {"code": codigo, "evidence": evidencia, "ruleIds": list(reglas), "cellIds": list(celdas)}
    if ventana is not None:
        datos["window"] = ventana
    return datos


def _instante(minuto: int) -> str:
    return (EPOCA + timedelta(minutes=minuto)).isoformat(timespec="seconds").replace("+00:00", "Z")


def _intervalo_wire(inicio: int, fin: int) -> dict:
    return {"start": _instante(inicio), "end": _instante(fin)}


def _admitida(seleccion, rol, escenario) -> bool:
    if rol == "EMPLOYEE" and seleccion["kind"] == "UNASSIGNED":
        return False
    return escenario != "GUARANTEED" or not any(b["support"] == "TO_COMMIT" for b in seleccion["blocks"])


def _opciones(modelo, datos, roles, control):
    por_celda = {}
    por_persona = defaultdict(list)
    for celda in sorted(datos["model"]["cells"], key=lambda fila: fila["id"]):
        control.revisar(len(celda["choices"]))
        opciones = []
        persona = celda["personId"]
        for opcion in sorted(celda["choices"], key=lambda fila: fila["id"]):
            seleccion = opcion["selection"]
            variable = modelo.new_bool_var(f'{celda["id"]}/{opcion["id"]}')
            if not _admitida(seleccion, roles[persona], datos["scenario"]):
                modelo.add(variable == 0)
            bloques = tuple(intervalo(bloque) for bloque in seleccion["blocks"])
            opciones.append(Opcion(celda, opcion, variable, bloques))
        if not any(_admitida(o.datos["selection"], roles[persona], datos["scenario"]) for o in opciones):
            codigo = "LOCK_CONFLICT" if celda["locks"] else "EMPTY_CANDIDATE_DOMAIN"
            raise _Contradiccion(_diagnostico(
                codigo, "PRECHECK", sorted({f["sourceId"] for f in celda["locks"]}), (celda["id"],),
            ))
        modelo.add_exactly_one(o.variable for o in opciones)
        por_celda[celda["id"]] = opciones
        por_persona[persona].extend(opciones)
    return por_celda, por_persona


def _orden_y_descanso(modelo, reglas, por_persona, control):
    entre_jornadas = defaultdict(list)
    for regla in reglas:
        if regla["type"] == "BETWEEN_DUTIES":
            entre_jornadas[regla["personId"]].append(regla)
    for persona, opciones in por_persona.items():
        jornadas = sorted((o for o in opciones if o.bloques), key=lambda o: o.celda["day"])
        for indice, anterior in enumerate(jornadas):
            control.revisar(len(jornadas) - indice - 1)
            for posterior in jornadas[indice + 1:]:
                fecha = posterior.celda["day"]
                if anterior.celda["day"] == fecha:
                    continue
                minima = max(
                    (r["minMinutes"] for r in entre_jornadas[persona]
                     if r["arrivalDates"]["start"] <= fecha < r["arrivalDates"]["endExclusive"]),
                    default=0,
                )
                if posterior.bloques[0][0] - anterior.bloques[-1][1] < minima:
                    modelo.add_bool_or((anterior.variable.Not(), posterior.variable.Not()))


def _descanso_en_ventanas(modelo, reglas, por_persona, control):
    for regla in reglas:
        if regla["type"] != "UNINTERRUPTED_IN_WINDOW":
            continue
        inicio, fin = intervalo(regla["window"])
        duracion = regla["minMinutes"]
        opciones = por_persona[regla["personId"]]
        candidatos = {inicio}
        candidatos.update(
            salida for o in opciones for _, salida in o.bloques if inicio < salida <= fin - duracion
        )
        testigos = []
        for candidato in sorted(candidatos):
            control.revisar(len(opciones))
            if candidato + duracion > fin:
                continue
            testigo = modelo.new_bool_var("descanso")
            testigos.append(testigo)
            for opcion in opciones:
                if any(a < candidato + duracion and candidato < b for a, b in opcion.bloques):
                    modelo.add_bool_or((testigo.Not(), opcion.variable.Not()))
        if not testigos:
            raise _Contradiccion(_diagnostico(
                "REST_WINDOW_TOO_SHORT", "PRECHECK", (regla["ruleId"],), ventana=regla["window"],
            ))
        modelo.add_bool_or(testigos)


def _cobertura(modelo, filas, por_persona, roles, escenario, control):
    costos = []
    maximo = 0
    for fila in filas:
        inicio, fin = intervalo(fila["window"])
        opciones = [o for persona in fila["eligiblePersonIds"] for o in por_persona[persona]
                    if _admitida(o.datos["selection"], roles[persona], escenario)]
        puntos = {inicio, fin}
        puntos.update(t for o in opciones for b in o.bloques for t in b if inicio < t < fin)
        for a, b in pairwise(sorted(puntos)):
            control.revisar(len(opciones))
            cubren = [o for o in opciones if any(i <= a and b <= f for i, f in o.bloques)]
            empleados = [o for o in cubren if roles[o.celda["personId"]] == "EMPLOYEE"]
            if (len({o.celda["personId"] for o in empleados}) < fila["minEmployees"]
                    or len({o.celda["personId"] for o in cubren}) < fila["minTotal"]):
                raise _Contradiccion(_diagnostico(
                    "INSUFFICIENT_ELIGIBLE_PEOPLE", "PRECHECK", (fila["ruleId"],),
                    sorted({o.celda["id"] for o in cubren}), _intervalo_wire(a, b),
                ))
            total = sum(o.variable for o in cubren)
            modelo.add(total >= fila["minTotal"])
            modelo.add(sum(o.variable for o in empleados) >= fila["minEmployees"])
            ideal = fila["idealTotal"]
            if ideal:
                maximo += ideal * (b - a)
                if maximo > MAX_ENTERO:
                    raise ErrorContrato("INVALID_MODEL", "El déficit ideal excede el rango entero admitido.")
                deficit = modelo.new_int_var(0, ideal, "deficit")
                modelo.add_max_equality(deficit, (ideal - total, 0))
                costos.append((b - a) * deficit)
    return sum(costos)


def _expresiones(modelo, datos, por_celda, por_persona, variables, roles, control):
    entrada = datos["model"]
    expresiones = compilar_equidad(modelo, datos, variables)
    control.revisar()
    expresiones["IDEAL_SHORTFALL"] = _cobertura(
        modelo, entrada["coverage"], por_persona, roles, datos["scenario"], control,
    )
    costos_horas = []
    for fila in entrada["bounds"]:
        control.revisar(len(fila["terms"]))
        valor = fila["constant"] + sum(
            t["coefficient"] * variables[t["cellId"], t["choiceId"]] for t in fila["terms"]
        )
        if "min" in fila:
            modelo.add(valor >= fila["min"])
        if "max" in fila:
            modelo.add(valor <= fila["max"])
        if "targetMinutes" in fila:
            objetivo = fila["targetMinutes"]
            tope = objetivo + abs(fila["constant"]) + sum(abs(t["coefficient"]) for t in fila["terms"])
            desviacion = modelo.new_int_var(0, tope, "desviacion")
            modelo.add_abs_equality(desviacion, valor - objetivo)
            costos_horas.append(desviacion)
    expresiones["HOURS_DEVIATION"] = sum(costos_horas)
    opciones = [o for c in por_celda.values() for o in c]
    if sum(o.datos["preferencePenalty"] for o in opciones) > MAX_ENTERO:
        raise ErrorContrato("INVALID_MODEL", "La penalización excede el rango entero admitido.")
    expresiones["PREFERENCE_PENALTY"] = sum(o.variable * o.datos["preferencePenalty"] for o in opciones)
    expresiones["OWNER_MINUTES"] = sum(
        o.variable * minutos_apoyo(o.celda, o.datos["selection"])
        for o in opciones if roles[o.celda["personId"]] == "OWNER"
    )
    personas, celdas, minutos = [], [], []
    if datos["operation"] == "REPAIR":
        for lista in por_persona.values():
            cambiadas = []
            for opcion in lista:
                base, seleccion = opcion.celda["baseline"], opcion.datos["selection"]
                if opcion.celda["scope"] == "EDIT" and cambia(base, seleccion):
                    cambiadas.append(opcion.variable)
                    minutos.append(opcion.variable * diferencia(base, seleccion))
            if cambiadas:
                indicador = modelo.new_bool_var("persona_cambiada")
                modelo.add_max_equality(indicador, cambiadas)
                personas.append(indicador)
                celdas.extend(cambiadas)
    expresiones.update(CHANGED_PEOPLE=sum(personas), CHANGED_CELLS=sum(celdas), CHANGED_MINUTES=sum(minutos))
    return expresiones


def _resolver_modelo(modelo, opciones, control):
    control.revisar()
    ejecutor = cp.CpSolver()
    ejecutor.parameters.max_time_in_seconds = max(0.000001, control.fin - monotonic())
    ejecutor.parameters.random_seed = opciones["seed"]
    ejecutor.parameters.num_search_workers = opciones["threads"]
    fin = Event()

    def vigilar():
        while not fin.wait(0.01):
            if control.cancelar.is_set():
                ejecutor.stop_search()

    vigilante = None
    if control.cancelar is not None:
        vigilante = Thread(target=vigilar, daemon=True)
        vigilante.start()
    try:
        resultado = ejecutor.solve(modelo)
    finally:
        fin.set()
        if vigilante is not None:
            vigilante.join()
    if control.cancelar is not None and control.cancelar.is_set():
        raise _Interrumpida("CANCEL")
    if resultado == cp.MODEL_INVALID:
        raise ErrorContrato("ENGINE_MODEL_INVALID", "CP-SAT rechazó el modelo interno.")
    return resultado, ejecutor


@dataclass
class Hallada:
    elegidas: dict[str, str]
    niveles: list[dict]
    optima: bool


def _elegidas(por_celda, ejecutor):
    return {celda: next(o.datos["id"] for o in opciones if ejecutor.boolean_value(o.variable))
            for celda, opciones in por_celda.items()}


def _lexicografica(base, datos, expresiones, por_celda, perfil, control):
    modelo = base.clone()
    niveles = []
    elegidas = None
    opciones = datos["options"]
    objetivos = prioridades(datos["operation"], perfil)
    for nombre in objetivos:
        expresion = expresiones[nombre]
        if isinstance(expresion, int):
            niveles.append({"level": nombre, "incumbent": expresion, "lowerBound": expresion, "proven": True})
            continue
        modelo.minimize(expresion)
        try:
            estado, ejecutor = _resolver_modelo(modelo, opciones, control)
        except _Interrumpida as error:
            if elegidas is not None and error.motivo != "CANCEL":
                return Hallada(elegidas, niveles, False), error.motivo
            raise
        if estado == cp.INFEASIBLE:
            return None, "COMPLETED"
        if estado == cp.UNKNOWN:
            hallada = Hallada(elegidas, niveles, False) if elegidas is not None else None
            return hallada, "TIME_LIMIT"
        elegidas = _elegidas(por_celda, ejecutor)
        valor = ejecutor.value(expresion)
        nivel = {"level": nombre, "incumbent": valor, "proven": estado == cp.OPTIMAL}
        niveles.append(nivel)
        if estado != cp.OPTIMAL:
            return Hallada(elegidas, niveles, False), "TIME_LIMIT"
        nivel["lowerBound"] = valor
        modelo.add(expresion == valor)
    if elegidas is None:
        estado, ejecutor = _resolver_modelo(modelo, opciones, control)
        if estado not in {cp.OPTIMAL, cp.FEASIBLE}:
            return None, "COMPLETED" if estado == cp.INFEASIBLE else "TIME_LIMIT"
        elegidas = _elegidas(por_celda, ejecutor)
    return Hallada(elegidas, niveles, True), "COMPLETED"


def _corte(modelo, datos, por_celda, elegidas, control) -> None:
    rango = datos["model"]["visiblePeriod"]
    minimo = datos["options"]["minMaterialMinutes"]
    distintas = []
    for celda, opciones in por_celda.items():
        control.revisar(len(opciones))
        fila = opciones[0].celda
        if fila["scope"] != "EDIT" or not rango["start"] <= fila["day"] < rango["endExclusive"]:
            continue
        base = next(o.datos["selection"] for o in opciones if o.datos["id"] == elegidas[celda])
        distintas.extend(o.variable for o in opciones if material(base, o.datos["selection"], minimo))
    modelo.add_bool_or(distintas)


def _domina(primera: dict, segunda: dict) -> bool:
    a = {m["id"]: m["value"] for m in primera["metrics"]}
    b = {m["id"]: m["value"] for m in segunda["metrics"]}
    return all(a[k] <= b[k] for k in a) and any(a[k] < b[k] for k in a)


def _buscar(modelo, datos, expresiones, por_celda, control):
    perfiles = list(datos["options"]["profiles"])
    if "BALANCED" in perfiles:
        perfiles.remove("BALANCED")
        perfiles.insert(0, "BALANCED")
    resultado = []
    principal_optima = False
    maximo = datos["options"]["maxProposals"]
    motivo = "COMPLETED"
    for indice in range(maximo + len(perfiles) - 1):
        perfil = perfiles[indice % len(perfiles)]
        try:
            hallada, motivo = _lexicografica(modelo, datos, expresiones, por_celda, perfil, control)
            if hallada is None:
                break
            valores = evaluar(datos, hallada.elegidas)
            propuesta = {"id": f"propuesta-{indice + 1}", "profile": perfil, "levels": hallada.niveles, **valores}
            if datos["scenario"] == "IF_SUPPORT_COMMITS" and not valores["pendingSupportCells"]:
                if not resultado:
                    return [], False, "NO_PROOF"
            elif not any(_domina(anterior, propuesta) for anterior in resultado):
                resultado = [anterior for anterior in resultado if not _domina(propuesta, anterior)]
                resultado.append(propuesta)
            if indice == 0:
                principal_optima = hallada.optima
            if len(resultado) >= maximo or motivo != "COMPLETED":
                break
            if indice == 0:
                metricas = {m["id"]: m["value"] for m in valores["metrics"]}
                for nombre, tolerancia in zip(_METRICAS_EQUIDAD, datos["options"]["fairnessToleranceUnits"],
                                               strict=True):
                    modelo.add(expresiones[nombre] <= min(MAX_ENTERO, metricas[nombre] + tolerancia))
            _corte(modelo, datos, por_celda, hallada.elegidas, control)
        except _Interrumpida as error:
            if error.motivo == "CANCEL":
                raise
            motivo = error.motivo
            break
    return resultado, principal_optima, motivo


def resolver(datos: Objeto, digest: str, cancelar: Event | None = None) -> dict:
    """Resuelve una solicitud estructuralmente validada y correlaciona sus bytes."""
    opciones = datos["options"]
    control = _Control(opciones["timeLimitMs"], cancelar)
    salida = {
        "schemaVersion": "1.0", "messageType": "RESPONSE", "requestId": datos["requestId"],
        "snapshotToken": datos["snapshotToken"], "inputSha256": digest,
        "engineVersion": "horarios-cpsat-1", "solverVersion": VERSION_ORTOOLS,
        "capabilities": sorted(CAPACIDADES), "proposals": [], "conditionalPlans": [], "diagnostics": [],
        "searchMetadata": {"seed": opciones["seed"], "threads": opciones["threads"], "elapsedMs": 0},
    }
    completo = datos["model"]["candidateDomainComplete"]
    try:
        verificar_solicitud(datos, CAPACIDADES)
        control.revisar()
        if opciones["threads"] > MAX_HILOS:
            raise _Interrumpida("RESOURCE_LIMIT")
        if opciones["seed"] > 2**31 - 1:
            raise ErrorContrato("INVALID_MODEL", "La semilla excede el rango admitido por CP-SAT.")
        modelo = cp.CpModel()
        roles = {p["id"]: p["role"] for p in datos["model"]["people"]}
        por_celda, por_persona = _opciones(modelo, datos, roles, control)
        _orden_y_descanso(modelo, datos["model"]["rest"], por_persona, control)
        _descanso_en_ventanas(modelo, datos["model"]["rest"], por_persona, control)
        variables = {o.clave: o.variable for lista in por_celda.values() for o in lista}
        expresiones = _expresiones(modelo, datos, por_celda, por_persona, variables, roles, control)
        planes, optima, motivo = _buscar(modelo, datos, expresiones, por_celda, control)
        if cancelar is not None and cancelar.is_set():
            raise _Interrumpida("CANCEL")
        if planes:
            clave = "conditionalPlans" if datos["scenario"] == "IF_SUPPORT_COMMITS" else "proposals"
            salida[clave] = planes
            estado = "OPTIMAL" if optima and completo and motivo == "COMPLETED" else "FEASIBLE"
            if not completo:
                salida["diagnostics"].append(_diagnostico("TRUNCATED_DOMAIN", "SEARCH_LIMIT"))
        elif motivo == "COMPLETED" and completo:
            estado = "INFEASIBLE"
            salida["diagnostics"].append(_diagnostico("INFEASIBLE_MODEL", "SUFFICIENT_CORE"))
        else:
            estado = "UNKNOWN"
            if motivo == "COMPLETED":
                motivo = "RESOURCE_LIMIT"
            salida["diagnostics"].append(_diagnostico(motivo, "SEARCH_LIMIT"))
    except _Contradiccion as error:
        estado, motivo = ("INFEASIBLE", "COMPLETED") if completo else ("UNKNOWN", "RESOURCE_LIMIT")
        diagnostico = error.diagnostico if completo else _diagnostico("TRUNCATED_DOMAIN", "SEARCH_LIMIT")
        salida["diagnostics"].append(diagnostico)
    except _Interrumpida as error:
        motivo = error.motivo
        estado = "CANCELLED" if motivo == "CANCEL" else "UNKNOWN"
        salida["diagnostics"].append(_diagnostico(motivo, "CANCEL" if motivo == "CANCEL" else "SEARCH_LIMIT"))
    except ErrorContrato as error:
        interno = error.codigo.startswith("ENGINE_") or error.codigo == "INVALID_SELECTION"
        estado = motivo = "ENGINE_ERROR" if interno else "INVALID_INPUT"
        salida["diagnostics"].append(_diagnostico(error.codigo, "INTERNAL" if interno else "INPUT"))
    salida["status"], salida["stopReason"] = estado, motivo
    salida["searchMetadata"]["elapsedMs"] = int((monotonic() - control.inicio) * 1000)
    return salida
