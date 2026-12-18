"""Admisión en el proceso padre. El resultado todavía no autoriza una edición."""
from hashlib import sha256

from ..metricas import F, evaluar, material, prioridades
from .codec import Respuesta, a_objeto, leer_respuesta, leer_solicitud
from .errores import ErrorContrato
from .solicitud import intervalo, verificar_solicitud

_LIMITES = ("TIME_LIMIT", "RESOURCE_LIMIT", "NO_PROOF")
_MOTIVOS = {
    "FEASIBLE": ("COMPLETED", *_LIMITES), "OPTIMAL": ("COMPLETED",),
    "INFEASIBLE": ("COMPLETED",), "UNKNOWN": _LIMITES,
    "CANCELLED": ("CANCEL",), "INVALID_INPUT": ("INVALID_INPUT",), "ENGINE_ERROR": ("ENGINE_ERROR",),
}


def _exigir(valor, codigo="INVALID_RESPONSE"):
    if not valor:
        raise ErrorContrato(codigo, "El resultado del motor no coincide con la solicitud o sus reglas.")


def _indexar(filas, *claves):
    resultado = {tuple(f[k] for k in claves): f for f in filas}
    _exigir(len(resultado) == len(filas))
    return resultado


def _evidencia(modelo, diagnósticos):
    fuentes = {r["id"] for r in modelo["sources"]}
    celdas = {c["id"] for c in modelo["cells"]}
    for d in diagnósticos:
        for k, ids in (("cellIds", celdas), ("ruleIds", fuentes)):
            _exigir(len(set(d[k])) == len(d[k]) and set(d[k]) <= ids)
        if "window" in d:
            intervalo(d["window"])


def _plan(entrada, plan, optimo):
    opciones = entrada["options"]
    _exigir(plan["profile"] in opciones["profiles"])
    calculado = evaluar(entrada, {a["cellId"]: a["choiceId"] for a in plan["assignments"]})
    for campo, claves in (("assignments", ("cellId",)), ("metrics", ("id",)),
                          ("fairnessByMember", ("ruleId", "personId", "group"))):
        _exigir(_indexar(plan[campo], *claves) == _indexar(calculado[campo], *claves), "ALTERED_PLAN")
    for k in ("changes", "pendingSupportCells"):
        _exigir(sorted(plan[k]) == sorted(calculado[k]))
    _exigir(bool(plan["pendingSupportCells"]) == (entrada["scenario"] == "IF_SUPPORT_COMMITS"))
    niveles = plan["levels"]
    orden = prioridades(entrada["operation"], plan["profile"])
    valores = {m["id"]: m["value"] for m in calculado["metrics"]}
    _exigir(len(niveles) <= len(orden))
    if optimo:
        _exigir(len(niveles) == len(orden) and all(n["proven"] for n in niveles))
    for i, n in enumerate(niveles):
        _exigir(n["level"] == orden[i] and n["incumbent"] == valores[orden[i]])
        if "lowerBound" in n:
            _exigir(n["lowerBound"] <= n["incumbent"])
            if n["proven"]:
                _exigir(n["lowerBound"] == n["incumbent"])
        _exigir(n["proven"] or i == len(niveles) - 1)
    return valores, {a["cellId"]: a["selection"] for a in calculado["assignments"]}


def _alternativas(entrada, planes, estado):
    opciones, modelo = entrada["options"], entrada["model"]
    _exigir(len(planes) <= opciones["maxProposals"])
    _indexar(planes, "id")
    periodo = modelo["visiblePeriod"]
    visibles = [c["id"] for c in modelo["cells"] if c["scope"] == "EDIT"
                and periodo["start"] <= c["day"] < periodo["endExclusive"]]
    previas = []
    for i, plan in enumerate(planes):
        valores, selecciones = _plan(entrada, plan, i == 0 and estado == "OPTIMAL")
        if i == 0:
            _exigir(plan["profile"] == ("BALANCED" if "BALANCED" in opciones["profiles"] else opciones["profiles"][0]))
            referencia = valores
        else:
            for k, tolerancia in zip(F, opciones["fairnessToleranceUnits"], strict=True):
                _exigir(valores[k] <= referencia[k] + tolerancia)
        for otras, anterior in previas:
            diferencias = {k for k in valores if valores[k] != otras[k]}
            if diferencias:
                _exigir(any(valores[k] < otras[k] for k in diferencias)
                        and any(valores[k] > otras[k] for k in diferencias), "DOMINATED_PLAN")
            _exigir(any(material(anterior[c], selecciones[c], opciones["minMaterialMinutes"])
                        for c in visibles), "DUPLICATE_PLAN")
        previas.append((valores, selecciones))


def verificar_respuesta(solicitud: bytes, respuesta: bytes) -> Respuesta:
    entrada = a_objeto(leer_solicitud(solicitud))
    recibida = leer_respuesta(respuesta)
    salida = a_objeto(recibida)
    _exigir(salida["inputSha256"] == sha256(solicitud).hexdigest() and
            all(entrada[k] == salida[k] for k in ("requestId", "snapshotToken")), "STALE_RESPONSE")
    estado = salida["status"]
    _exigir(salida["stopReason"] in _MOTIVOS[estado])
    _exigir(all(salida["searchMetadata"][k] == entrada["options"][k] for k in ("seed", "threads")))
    _exigir(len(set(salida["capabilities"])) == len(salida["capabilities"]))
    if estado in ("OPTIMAL", "FEASIBLE", "INFEASIBLE"):
        verificar_solicitud(entrada, salida["capabilities"])
    if estado in ("OPTIMAL", "INFEASIBLE"):
        _exigir(entrada["model"]["candidateDomainComplete"])
    _evidencia(entrada["model"], salida["diagnostics"])
    clave = "proposals" if entrada["scenario"] == "GUARANTEED" else "conditionalPlans"
    planes = salida[clave]
    _exigir(bool(planes) == (estado in ("OPTIMAL", "FEASIBLE")))
    _exigir(len(planes) == len(salida["proposals"]) + len(salida["conditionalPlans"]))
    _alternativas(entrada, planes, estado)
    return recibida
