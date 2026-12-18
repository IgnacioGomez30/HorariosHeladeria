"""Proyección exacta en CP-SAT de los créditos enteros y transiciones de 08."""
from collections import defaultdict

from .equidad import cohortes, historia, invade, meta, rotaciones


def compilar_equidad(modelo, datos, variables):
    entrada = datos["model"]

    def maximo(terminos, tope=1):
        if not terminos:
            return 0
        valor = modelo.new_int_var(0, tope, "")
        modelo.add_max_equality(valor, terminos)
        return valor

    def todos(terminos):
        return 1 - maximo([1 - t for t in terminos])

    elecciones = {(p, d): [(s, 1)] for (p, d), s in historia(entrada).items()}
    rotativos = {}
    for celda in entrada["cells"]:
        clave = celda["personId"], celda["day"]
        lista = [(o["selection"], variables[celda["id"], o["id"]]) for o in celda["choices"]]
        elecciones[clave] = lista
        posibles = [x for s, x in lista if s["kind"] == "ROTATING_OFF"]
        if posibles:
            rotativos[clave] = sum(posibles)

    def beneficio(regla, persona, oportunidad):
        libres, rotan = [], []
        for fecha in oportunidad["eligibleDays"]:
            civil = 1
            if regla["calendarDayFree"]:
                civil = 1 - maximo([
                    x for (p, _), opciones in elecciones.items() if p == persona
                    for s, x in opciones if s["blocks"] and invade(s, fecha, entrada["timeZone"])
                ])
            opciones = elecciones[persona, fecha]
            libre = sum(x for s, x in opciones if s["kind"] in regla["creditKinds"])
            rotativo = sum(x for s, x in opciones if s["kind"] == "ROTATING_OFF")
            libres.append(todos([libre, civil]))
            rotan.append(todos([rotativo, civil]))
        alguno = maximo(rotan)
        return alguno if regla["creditMode"] == "ANY" else todos([alguno, *libres])

    deudas, mes = defaultdict(list), []
    tope = 0
    for regla, m, anterior in cohortes(entrada):
        esperado = meta(regla, m)
        diferencia = esperado - 20 * sum(beneficio(regla, m["personId"], o) for o in m["eligible"])
        limite = max(0, esperado + anterior)
        tope = max(tope, limite)
        deudas[regla["ruleId"], m["group"]].append(maximo([0, diferencia + anterior], limite))
        mes.append(maximo([0, diferencia], esperado))

    # Dos autómatas pequeños conservan la última categoría y el último día.
    # La cantidad de transiciones crece linealmente con el horizonte.
    repeticiones = [[], []]
    for serie in rotaciones(entrada, rotativos):
        for indice, valores in enumerate(((False, True), range(7))):
            ultimo = dict.fromkeys(valores, 0)
            for fila in serie:
                valor, activo = fila[indice], fila[2]
                repeticiones[indice].append(todos([ultimo[valor], activo]))
                ultimo = {k: maximo([activo, v]) if k == valor else todos([v, 1 - activo])
                          for k, v in ultimo.items()}
    return dict(
        WORST_DEBT=sum(maximo(grupo, tope) for grupo in deudas.values()),
        TOTAL_DEBT=sum(sum(grupo) for grupo in deudas.values()), MONTH_DEFICIT=sum(mes),
        REPEATED_CATEGORY=sum(repeticiones[0]), REPEATED_WEEKDAY=sum(repeticiones[1]),
    )
