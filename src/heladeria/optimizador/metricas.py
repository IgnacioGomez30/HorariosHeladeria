"""Evaluación sin solver. Se reconstruyen duraciones y cobertura desde las selecciones."""

from collections import defaultdict
from collections.abc import Mapping
from itertools import pairwise

from .contrato.errores import ErrorContrato
from .contrato.solicitud import instante_utc
from .equidad import saldos

F = ("WORST_DEBT", "TOTAL_DEBT", "MONTH_DEFICIT")
CAMBIOS = ("CHANGED_PEOPLE", "CHANGED_CELLS", "CHANGED_MINUTES")
UNIDADES = {
    **dict.fromkeys(F, "FAIRNESS_UNITS"),
    "IDEAL_SHORTFALL": "PERSON_MINUTES", "OWNER_MINUTES": "MINUTES",
    "HOURS_DEVIATION": "MINUTES", "PREFERENCE_PENALTY": "POINTS",
    "REPEATED_CATEGORY": "EVENTS", "REPEATED_WEEKDAY": "EVENTS",
    "CHANGED_PEOPLE": "PEOPLE", "CHANGED_CELLS": "CELLS", "CHANGED_MINUTES": "MINUTES",
}


def prioridades(operacion: str, perfil: str) -> tuple[str, ...]:
    cobertura, apoyo = "IDEAL_SHORTFALL", "OWNER_MINUTES"
    inicial = {
        "BALANCED": (*F, cobertura, apoyo),
        "IDEAL_COVERAGE": (cobertura, *F, apoyo),
        "LESS_OWNER": (apoyo, *F, cobertura),
    }
    cambios = CAMBIOS if operacion == "REPAIR" else ()
    return cambios + inicial[perfil] + (
        "HOURS_DEVIATION", "PREFERENCE_PENALTY", "REPEATED_CATEGORY", "REPEATED_WEEKDAY",
    )


def intervalo(bloque: Mapping) -> tuple[int, int]:
    return instante_utc(bloque["start"]), instante_utc(bloque["end"])


def diferencia(a: Mapping, b: Mapping) -> int:
    x, y = (list(map(intervalo, s["blocks"])) for s in (a, b))
    comun = sum(max(0, min(j, l) - max(i, k)) for i, j in x for k, l in y)
    return sum(j - i for i, j in x + y) - 2 * comun


def cambia(a: Mapping, b: Mapping) -> bool:
    return a["kind"] != b["kind"] or a["blocks"] != b["blocks"]


def material(a: Mapping, b: Mapping, umbral: int) -> bool:
    def apoyo(s):
        return [k for k in s["blocks"] if k["support"] != "NONE"]
    return a["kind"] != b["kind"] or apoyo(a) != apoyo(b) or diferencia(a, b) >= umbral


def minutos_apoyo(celda: Mapping, seleccion: Mapping) -> int:
    if celda["scope"] == "FIXED" or any(f["mode"] == "DAY" for f in celda["locks"]):
        return 0
    fijos = [f["value"] for f in celda["locks"]]
    return sum(j - i for b in seleccion["blocks"] if b not in fijos for i, j in [intervalo(b)])


def _validar(condicion, codigo):
    if not condicion:
        raise ErrorContrato(codigo, "La selección no satisface las reglas de la solicitud.")


def _descanso(reglas, jornadas, presencia):
    for filas in jornadas.values():
        filas.sort()
        for (_, _, salida), (_, entrada, _) in pairwise(filas):
            _validar(salida <= entrada, "INTERLEAVED_DUTIES")
    for regla in reglas:
        persona = regla["personId"]
        if regla["type"] == "BETWEEN_DUTIES":
            periodo = regla["arrivalDates"]
            for (_, _, salida), (dia, entrada, _) in pairwise(jornadas[persona]):
                if periodo["start"] <= dia < periodo["endExclusive"]:
                    _validar(entrada - salida >= regla["minMinutes"], "BETWEEN_DUTIES")
        else:
            cursor, fin = intervalo(regla["window"])
            mayor = 0
            for i, j in sorted(presencia[persona]):
                if i >= fin:
                    break
                mayor = max(mayor, i - cursor)
                cursor = max(cursor, j)
            _validar(max(mayor, fin - cursor) >= regla["minMinutes"], "UNINTERRUPTED_IN_WINDOW")


def _deficit(fila, roles, presencia):
    inicio, fin = intervalo(fila["window"])
    eventos = defaultdict(list)
    eventos[inicio], eventos[fin] = [], []
    for p in fila["eligiblePersonIds"]:
        for a, b in presencia[p]:
            if a < fin and inicio < b:
                eventos[max(inicio, a)].append((1, p))
                eventos[min(fin, b)].append((-1, p))
    activos = set()
    deficit = 0
    for i, j in pairwise(sorted(eventos)):
        for cambio, p in sorted(eventos[i]):
            if cambio == -1:
                activos.discard(p)
            else:
                activos.add(p)
        empleados = sum(roles[p] == "EMPLOYEE" for p in activos)
        _validar(empleados >= fila["minEmployees"] and len(activos) >= fila["minTotal"], "COVERAGE")
        deficit += (j - i) * max(0, fila["idealTotal"] - len(activos))
    return deficit


def evaluar(datos: Mapping, elegidas: Mapping[str, str]) -> dict:
    modelo = datos["model"]
    roles = {p["id"]: p["role"] for p in modelo["people"]}
    _validar(set(elegidas) == {c["id"] for c in modelo["cells"]}, "MISSING_ASSIGNMENT")
    jornadas, presencia = defaultdict(list), defaultdict(list)
    asignaciones, cambios, pendientes = [], [], []
    afectadas, selecciones = set(), {}
    valores = dict.fromkeys(prioridades(datos["operation"], "BALANCED"), 0)
    for c in modelo["cells"]:
        clave, p, dia = c["id"], c["personId"], c["day"]
        opcion = next((o for o in c["choices"] if o["id"] == elegidas[clave]), None)
        _validar(opcion is not None, "UNKNOWN_CHOICE")
        s = opcion["selection"]
        _validar(roles[p] != "EMPLOYEE" or s["kind"] != "UNASSIGNED", "UNASSIGNED_EMPLOYEE")
        for f in c["locks"]:
            _validar(f["value"] == s if f["mode"] == "DAY" else f["value"] in s["blocks"], "LOCK_CONFLICT")
        selecciones[p, dia] = s
        asignaciones.append(dict(cellId=clave, choiceId=opcion["id"], selection=s))
        if any(b["support"] == "TO_COMMIT" for b in s["blocks"]):
            _validar(datos["scenario"] == "IF_SUPPORT_COMMITS", "UNCOMMITTED_SUPPORT")
            pendientes.append(clave)
        if s["blocks"]:
            bloques = list(map(intervalo, s["blocks"]))
            jornadas[p].append((dia, bloques[0][0], bloques[-1][1]))
            presencia[p].extend(bloques)
        if roles[p] == "OWNER":
            valores["OWNER_MINUTES"] += minutos_apoyo(c, s)
        valores["PREFERENCE_PENALTY"] += opcion["preferencePenalty"]
        if c["scope"] == "EDIT" and c["baseline"] and cambia(c["baseline"], s):
            cambios.append(clave)
            afectadas.add(p)
            if datos["operation"] == "REPAIR":
                valores["CHANGED_MINUTES"] += diferencia(c["baseline"], s)
    if datos["operation"] == "REPAIR":
        valores.update(CHANGED_PEOPLE=len(afectadas), CHANGED_CELLS=len(cambios))
    _descanso(modelo["rest"], jornadas, presencia)
    valores["IDEAL_SHORTFALL"] = sum(_deficit(r, roles, presencia) for r in modelo["coverage"])
    for r in modelo["bounds"]:
        cantidad = r["constant"] + sum(t["coefficient"] for t in r["terms"]
                                       if elegidas[t["cellId"]] == t["choiceId"])
        _validar(r.get("min", cantidad) <= cantidad <= r.get("max", cantidad), "BOUND_VIOLATION")
        if "targetMinutes" in r:
            valores["HOURS_DEVIATION"] += abs(cantidad - r["targetMinutes"])
    equidad, detalles = saldos(modelo, selecciones)
    valores.update(equidad)
    return dict(assignments=asignaciones, changes=cambios, pendingSupportCells=pendientes,
                fairnessByMember=detalles,
                metrics=[dict(id=k, value=v, unit=UNIDADES[k]) for k, v in valores.items()])
