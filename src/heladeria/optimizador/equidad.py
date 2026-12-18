"""Política 08. La unión por persona y fecha sustituye revisiones, nunca acumula saldos."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from .contrato.solicitud import instante_utc

DIAS = {"FRI": 4, "SAT": 5, "SUN": 6}


def meta(regla, miembro):
    anio, mes = map(int, miembro["month"].split("-"))
    primero, dias = monthrange(anio, mes)
    sabados = (dias + (primero + 1) % 7) // 7
    return 20 * regla["monthlyGoal"] * len(miembro["eligible"]) // sabados


def invade(seleccion, dia, zona):
    fecha = date.fromisoformat(dia)
    inicio = datetime.combine(fecha, time.min, ZoneInfo(zona))
    i = int(inicio.timestamp()) // 60
    j = int((inicio + timedelta(days=1)).timestamp()) // 60
    return any(instante_utc(b["start"]) < j and i < instante_utc(b["end"]) for b in seleccion["blocks"])


def _creditos(regla, miembro, hechos, zona):
    p = miembro["personId"]
    creditos = []
    for oportunidad in miembro["eligible"]:
        estados = []
        for d in oportunidad["eligibleDays"]:
            estado = hechos[p, d]["kind"]
            if regla["calendarDayFree"] and any(
                invade(s, d, zona) for (persona, _), s in hechos.items() if p == persona and s["blocks"]
            ):
                estado = None
            estados.append(estado)
        if "ROTATING_OFF" in estados and (
            regla["creditMode"] == "ANY" or all(e in regla["creditKinds"] for e in estados)
        ):
            creditos.append(oportunidad["saturday"])
    return sorted(creditos)


def historia(modelo):
    return {(h["personId"], h["day"]): h["selection"] for h in modelo["history"]}


def cohortes(modelo):
    """La deuda previa sólo puede ser función de hechos efectivos, nunca de opciones."""
    pasado = historia(modelo)
    for regla in modelo["fairness"]:
        saldo = defaultdict(int)
        tope = regla["debtCapUnits"]
        for m in regla["members"]:
            if m["month"] < regla["targetMonth"]:
                fechas = _creditos(regla, m, pasado, modelo["timeZone"])
                saldo[m["personId"], m["group"]] += meta(regla, m) - 20 * len(fechas)
        for m in regla["members"]:
            if m["month"] == regla["targetMonth"] and m["eligible"]:
                previo = saldo[m["personId"], m["group"]]
                yield regla, m, max(-tope, min(tope, previo))


def rotaciones(modelo, candidatas):
    """Serie ordenada por persona con último rotativo conocido anterior al contexto."""
    dias = {m["personId"]: {DIAS[d] for d in r["weekendDays"]}
            for r in modelo["fairness"] for m in r["members"] if m["month"] == r["targetMonth"]}
    inicio = modelo["contextPeriod"]["start"]
    por_persona = defaultdict(list)
    for (p, dia), valor in candidatas.items():
        if p in dias:
            por_persona[p].append((dia, valor))
    for p, filas in por_persona.items():
        anteriores = [d for (persona, d), s in historia(modelo).items()
                      if p == persona and d < inicio and s["kind"] == "ROTATING_OFF"]
        if anteriores:
            filas.append((max(anteriores), 1))
        serie = []
        for d, valor in sorted(filas):
            numero = date.fromisoformat(d).weekday()
            serie.append((numero in dias[p], numero, valor))
        yield serie


def saldos(modelo, seleccion):
    hechos = historia(modelo) | seleccion
    detalles = []
    maximos = defaultdict(int)
    for regla, m, previo in cohortes(modelo):
        sabados = _creditos(regla, m, hechos, modelo["timeZone"])
        objetivo, credito = meta(regla, m), 20 * len(sabados)
        deuda = max(0, previo + objetivo - credito)
        grupo = regla["ruleId"], m["group"]
        maximos[grupo] = max(maximos[grupo], deuda)
        detalles.append(dict(
            personId=m["personId"], group=m["group"], ruleId=regla["ruleId"],
            targetUnits=objetivo, creditUnits=credito, priorUnits=previo, debtUnits=deuda,
            monthDeficitUnits=max(0, objetivo - credito), creditedSaturdays=sabados,
        ))
    categoria = dia = 0
    for serie in rotaciones(modelo, {k: 1 for k, s in seleccion.items() if s["kind"] == "ROTATING_OFF"}):
        for a, b in pairwise(serie):
            categoria += a[0] == b[0]
            dia += a[1] == b[1]
    return dict(
        WORST_DEBT=sum(maximos.values()), TOTAL_DEBT=sum(m["debtUnits"] for m in detalles),
        MONTH_DEFICIT=sum(m["monthDeficitUnits"] for m in detalles),
        REPEATED_CATEGORY=categoria, REPEATED_WEEKDAY=dia,
    ), detalles
