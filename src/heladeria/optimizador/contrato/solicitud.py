"""Invariantes cruzadas de una solicitud ya validada contra el esquema 1.0."""

import re
from collections import defaultdict
from collections.abc import Collection, Mapping
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Any

from heladeria.dominio.tiempo import Intervalo

from .errores import ErrorContrato

CAPACIDADES = frozenset({
    "cells-v1", "bounds-v1", "real-rest-v1", "coverage-v1", "locks-v1", "owners-v1",
    "fairness-v1", "preferences-v1", "repair-v1", "diversity-v1",
})
EPOCA = datetime(1970, 1, 1, tzinfo=UTC)
MAX_ENTERO = 2**62 - 1  # Reserva margen para las cotas y diferencias de CP-SAT.
_UTC_MINUTO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:00Z")
_DIAS_FIN_DE_SEMANA = {"FRI": -1, "SAT": 0, "SUN": 1}

type Objeto = Mapping[str, Any]
type Bloque = tuple[int, int, str]
type ClaveSeleccion = tuple[str, tuple[Bloque, ...]]


def _exigir(condicion: bool, detalle: str, codigo: str = "INVALID_MODEL") -> None:
    if not condicion:
        raise ErrorContrato(codigo, detalle)


def instante_utc(texto: str) -> int:
    """Lee exclusivamente el formato UTC al minuto y devuelve minutos Unix."""
    if not _UTC_MINUTO.fullmatch(texto):
        raise ErrorContrato("INVALID_MODEL", "El instante debe expresarse en UTC al minuto.")
    try:
        lapso = datetime.fromisoformat(texto) - EPOCA
    except ValueError as exc:
        raise ErrorContrato("INVALID_MODEL", "Instante UTC inexistente.") from exc
    return lapso.days * 1440 + lapso.seconds // 60


def intervalo(valor: Objeto) -> Intervalo:
    inicio, fin = instante_utc(valor["start"]), instante_utc(valor["end"])
    _exigir(inicio < fin, "El intervalo debe tener duración positiva.")
    return Intervalo(inicio, fin)


def _bloque(valor: Objeto) -> Bloque:
    tramo = intervalo(valor)
    return tramo.inicio, tramo.fin, valor["support"]


def clave_seleccion(seleccion: Objeto) -> ClaveSeleccion:
    """Identidad semántica de una jornada, con extremos y apoyo por bloque."""
    bloques = tuple(map(_bloque, seleccion["blocks"]))
    return seleccion["kind"], bloques


def _seleccion(seleccion: Objeto, rol: str) -> ClaveSeleccion:
    estado, bloques = clave_seleccion(seleccion)
    _exigir((estado == "WORK") == bool(bloques), "El estado y los bloques de la selección difieren.")
    _exigir(all(a[1] <= b[0] for a, b in pairwise(bloques)),
            "La selección contiene bloques superpuestos o desordenados.")
    _exigir(all((apoyo == "NONE") == (rol == "EMPLOYEE") for _, _, apoyo in bloques),
            "El apoyo por bloque es incompatible con el rol.")
    return estado, bloques


def _dia(texto: str) -> date:
    try:
        dia = date.fromisoformat(texto)
    except ValueError as exc:
        raise ErrorContrato("INVALID_MODEL", "La fecha operativa no existe.") from exc
    _exigir(dia.isoformat() == texto, "La fecha operativa requiere formato ISO completo.")
    return dia


def _periodo(valor: Objeto) -> tuple[date, date]:
    inicio, fin = _dia(valor["start"]), _dia(valor["endExclusive"])
    _exigir(inicio < fin, "El período requiere inicio anterior al fin exclusivo.")
    return inicio, fin


def _indice(filas, campo: str, familia: str) -> dict[str, Objeto]:
    valores = {fila[campo]: fila for fila in filas}
    _exigir(len(valores) == len(filas), f"Hay identificadores duplicados en {familia}.")
    return valores


def _referencias(ids, disponibles, familia: str) -> None:
    unicas = set(ids)
    _exigir(len(unicas) == len(ids), f"Hay referencias duplicadas en {familia}.")
    _exigir(unicas <= disponibles.keys(), f"Hay una referencia inexistente en {familia}.")


def _regla(fila: Objeto, fuentes, familia: str) -> None:
    _exigir(fila["ruleId"] in fuentes, f"Falta la regla fuente de {familia}.")


def _fijaciones(fijaciones, rol, fuente, base, elecciones, alcance) -> None:
    bloqueos = set()
    for fijacion in fijaciones:
        id_fuente = fijacion["sourceId"]
        _exigir(id_fuente in fuente, "Falta la fuente de una fijación.")
        if fijacion["mode"] == "DAY":
            valor = _seleccion(fijacion["value"], rol)
            _exigir(alcance == "FIXED", "Una fijación de día requiere una celda fija.")
            _exigir(valor == base, "La fijación de día difiere de la base.")
        else:
            valor = _bloque(fijacion["value"])
            _exigir((valor[2] == "NONE") == (rol == "EMPLOYEE"),
                    "Una fijación de bloque contiene apoyo incompatible con el rol.")
            _exigir(all(valor in jornada[1] for jornada in elecciones),
                    "Un candidato cambia los extremos o el apoyo de un bloque fijado.", "LOCK_CONFLICT")
        clave = fijacion["mode"], valor
        _exigir(clave not in bloqueos, "La celda contiene una fijación duplicada.")
        bloqueos.add(clave)


def _celdas(datos, personas, fuentes, contexto, editable):
    celdas = _indice(datos["model"]["cells"], "id", "celdas")
    por_fecha = {}
    por_eleccion = {}
    for identificador, celda in celdas.items():
        persona = celda["personId"]
        _exigir(persona in personas, "Una celda refiere a una persona inexistente.")
        fecha = _dia(celda["day"])
        clave = persona, fecha
        _exigir(clave not in por_fecha, "Hay más de una celda para la misma persona y fecha.")
        _exigir(contexto[0] <= fecha < contexto[1], "La celda queda fuera del contexto.")
        alcance = celda["scope"]
        if alcance == "EDIT":
            _exigir(editable[0] <= fecha < editable[1], "Una celda editable queda fuera del alcance.")
        rol = personas[persona]["role"]
        opciones = _indice(celda["choices"], "id", "opciones de una celda")
        elecciones = set()
        firmas = set()
        for opcion in opciones.values():
            seleccion = _seleccion(opcion["selection"], rol)
            firma = seleccion, frozenset(opcion["sourceIds"]), opcion["preferencePenalty"]
            _exigir(firma not in firmas, "Una celda tiene candidatos semánticamente equivalentes.")
            firmas.add(firma)
            elecciones.add(seleccion)
            _referencias(opcion["sourceIds"], fuentes, "fuentes de una opción")
            por_eleccion[identificador, opcion["id"]] = opcion
        base = _seleccion(celda["baseline"], rol) if celda["baseline"] is not None else None
        if alcance == "FIXED":
            _exigir(base is not None and len(opciones) == 1 and elecciones == {base},
                    "Una celda fija requiere una única opción idéntica a la base.")
        if datos["operation"] == "REPAIR":
            _exigir(alcance != "WITNESS", "Una reparación no admite testigos provisionales.")
            _exigir(base is not None, "Una reparación necesita la base de cada celda editable.")
        _fijaciones(celda["locks"], rol, fuentes, base, elecciones, alcance)
        por_fecha[clave] = celda, base
    _exigir(sum(o["preferencePenalty"] for o in por_eleccion.values()) <= MAX_ENTERO,
            "La penalización excede el rango entero admitido.")
    return por_fecha, por_eleccion


def _historia(modelo, celdas, personas):
    historia = {}
    for fila in modelo["history"]:
        persona = fila["personId"]
        _exigir(persona in personas, "El historial refiere a una persona inexistente.")
        clave = persona, _dia(fila["day"])
        _exigir(clave not in historia, "Hay revisiones efectivas duplicadas en el historial.")
        seleccion = _seleccion(fila["selection"], personas[persona]["role"])
        if clave in celdas:
            celda, base = celdas[clave]
            _exigir(celda["scope"] == "FIXED" and base == seleccion,
                    "La celda y el historial deben contener el mismo hecho fijo.")
        historia[clave] = seleccion
    return historia


def _limites(modelo, fuentes, opciones):
    max_desviacion = 0
    for fila in modelo["bounds"]:
        _regla(fila, fuentes, "límite")
        _exigir(any(campo in fila for campo in ("min", "max", "targetMinutes")),
                "El límite requiere al menos una cota o una meta.")
        _exigir(all(abs(fila.get(cota, 0)) <= MAX_ENTERO for cota in ("min", "max")),
                "Una cota excede el rango entero admitido.")
        _exigir(fila.get("min", -MAX_ENTERO) <= fila.get("max", MAX_ENTERO),
                "El mínimo del límite supera al máximo.")
        if "targetMinutes" in fila:
            _exigir(fila["measure"] in {"OP_MINUTES", "REAL_MINUTES"},
                    "Una meta en minutos requiere una medida de duración.")
        vistos = set()
        amplitud = abs(fila["constant"])
        for termino in fila["terms"]:
            clave = termino["cellId"], termino["choiceId"]
            _exigir(clave in opciones and clave not in vistos,
                    "Un límite tiene un término inexistente o duplicado.")
            vistos.add(clave)
            amplitud += abs(termino["coefficient"])
        _exigir(amplitud <= MAX_ENTERO, "La expresión del límite excede el rango entero admitido.")
        if "targetMinutes" in fila:
            max_desviacion += amplitud + fila["targetMinutes"]
    _exigir(max_desviacion <= MAX_ENTERO,
            "La suma de las desviaciones excede el rango entero admitido.")


def _restricciones_fisicas(modelo, contexto, personas, fuentes):
    _exigir(modelo["coverage"], "Falta declarar la cobertura, incluso si el mínimo es cero.",
            "INCOMPLETE_CONTEXT")
    franjas = defaultdict(list)
    maximo = 0
    for fila in modelo["coverage"]:
        _regla(fila, fuentes, "cobertura")
        tramo = intervalo(fila["window"])
        elegibles = fila["eligiblePersonIds"]
        _referencias(elegibles, personas, "padrón de cobertura")
        _exigir(fila["idealTotal"] >= max(fila["minEmployees"], fila["minTotal"]),
                "El ideal de cobertura es menor que un mínimo.")
        maximo += fila["idealTotal"] * (tramo.fin - tramo.inicio)
        _exigir(maximo <= MAX_ENTERO, "El déficit ideal excede el rango entero admitido.")
        franjas[frozenset(elegibles)].append(tramo)
    for grupo in franjas.values():
        _exigir(all(a.fin <= b.inicio for a, b in pairwise(sorted(grupo))),
                "Las franjas de cobertura del mismo padrón se solapan.")
    for fila in modelo["rest"]:
        _regla(fila, fuentes, "descanso")
        _exigir(fila["personId"] in personas, "El descanso refiere a una persona inexistente.")
        if fila["type"] == "BETWEEN_DUTIES":
            inicio, fin = _periodo(fila["arrivalDates"])
            _exigir(contexto[0] <= inicio < fin <= contexto[1],
                    "Las fechas de control del descanso quedan fuera del contexto.", "INCOMPLETE_CONTEXT")
        else:
            intervalo(fila["window"])


def _mes(valor: str) -> date:
    return _dia(valor + "-01")


def _fin_de_semana(sabado, offsets):
    try:
        return {sabado + timedelta(days=dia) for dia in offsets}
    except OverflowError as exc:
        raise ErrorContrato("INVALID_MODEL", "El fin de semana excede el calendario.") from exc


def _equidad(modelo, personas, fuentes, celdas, historia):
    meses_objetivo = {_mes(fila["targetMonth"]) for fila in modelo["fairness"]}
    _exigir(len(meses_objetivo) <= 1, "Las reglas de equidad requieren un mes objetivo común.")
    miembros = set()
    oportunidades = set()
    maximo = 0
    todas = celdas.keys() | historia.keys()
    for fila in modelo["fairness"]:
        _regla(fila, fuentes, "equidad")
        objetivo = _mes(fila["targetMonth"])
        objetivo_indice = objetivo.year * 12 + objetivo.month
        offsets = [_DIAS_FIN_DE_SEMANA[dia] for dia in fila["weekendDays"]]
        _exigir(fila["windowMonths"] < objetivo_indice - 12,
                "La ventana histórica excede el calendario.")
        _exigir(fila["monthlyGoal"] * 20 <= MAX_ENTERO and fila["debtCapUnits"] <= MAX_ENTERO,
                "La política de equidad excede el rango entero admitido.")
        _exigir("ROTATING_OFF" in fila["creditKinds"], "El crédito de equidad requiere un franco rotativo.")
        for miembro in fila["members"]:
            persona = miembro["personId"]
            mes = _mes(miembro["month"])
            meses_atras = objetivo_indice - (mes.year * 12 + mes.month)
            clave = persona, mes, miembro["group"]
            _exigir(persona in personas and personas[persona]["role"] == "EMPLOYEE"
                    and clave not in miembros,
                    "La membresía de equidad requiere un empleado único para cada mes y grupo.")
            _exigir(0 <= meses_atras <= fila["windowMonths"],
                    "La membresía de equidad queda fuera de la ventana histórica.")
            miembros.add(clave)
            if not meses_atras and miembro["eligible"]:
                maximo += fila["monthlyGoal"] * 20 + fila["debtCapUnits"]
                _exigir(maximo <= MAX_ENTERO, "La suma de deudas excede el rango entero admitido.")
            for oportunidad in miembro["eligible"]:
                sabado = _dia(oportunidad["saturday"])
                clave_oportunidad = persona, sabado
                _exigir(sabado.weekday() == 5 and sabado.replace(day=1) == mes
                        and clave_oportunidad not in oportunidades,
                        "Una oportunidad requiere un sábado único por persona en el mes indicado.")
                oportunidades.add(clave_oportunidad)
                fechas = tuple(map(_dia, oportunidad["eligibleDays"]))
                fin_de_semana = _fin_de_semana(sabado, offsets)
                _exigir(len(set(fechas)) == len(fechas) and set(fechas) <= fin_de_semana,
                        "Las fechas elegibles deben ser únicas y pertenecer al fin de semana.")
                if fila["creditMode"] == "ALL":
                    _exigir(set(fechas) == fin_de_semana,
                            "El modo ALL requiere todos los días del fin de semana.")
                conocidas = historia.keys() if meses_atras else todas
                _exigir(all((persona, fecha) in conocidas for fecha in fechas),
                        "Falta evidencia de los días declarados elegibles.", "INCOMPLETE_CONTEXT")


def _capacidades(datos, requeridas_disponibles):
    modelo = datos["model"]
    declaradas = set(datos["requires"])
    _exigir(len(declaradas) == len(datos["requires"]), "La solicitud declara capacidades duplicadas.")
    necesarias = {"cells-v1"}
    for campo, capacidad in (
        ("bounds", "bounds-v1"), ("rest", "real-rest-v1"), ("coverage", "coverage-v1"),
        ("fairness", "fairness-v1"), ("history", "fairness-v1"),
    ):
        if modelo[campo]:
            necesarias.add(capacidad)
    if datos["operation"] == "REPAIR":
        necesarias.add("repair-v1")
    if datos["options"]["maxProposals"] > 1:
        necesarias.add("diversity-v1")
    if datos["scenario"] == "IF_SUPPORT_COMMITS" or any(p["role"] == "OWNER" for p in modelo["people"]):
        necesarias.add("owners-v1")
    if any(celda["locks"] for celda in modelo["cells"]):
        necesarias.add("locks-v1")
    if any(opcion["preferencePenalty"] for celda in modelo["cells"] for opcion in celda["choices"]):
        necesarias.add("preferences-v1")
    disponibles = CAPACIDADES if requeridas_disponibles is None else CAPACIDADES.intersection(
        requeridas_disponibles
    )
    faltan = (necesarias - declaradas) | (declaradas - disponibles)
    _exigir(not faltan, f"Capacidades omitidas o incompatibles: {', '.join(sorted(faltan))}.", "UNSUPPORTED_RULE")


def verificar_solicitud(datos: Objeto, capacidades: Collection[str] | None = None) -> None:
    """Verifica referencias, alcances, formatos y capacidades después del esquema."""
    _capacidades(datos, capacidades)
    modelo = datos["model"]
    contexto = _periodo(modelo["contextPeriod"])
    editable = _periodo(modelo["editPeriod"])
    visible = _periodo(modelo["visiblePeriod"])
    _exigir(all(contexto[0] <= inicio < fin <= contexto[1] for inicio, fin in (editable, visible)),
            "Los períodos editable y visible deben estar contenidos en el contexto.")
    personas = _indice(modelo["people"], "id", "personas")
    fuentes = _indice(modelo["sources"], "id", "fuentes")
    celdas, opciones = _celdas(datos, personas, fuentes, contexto, editable)
    historia = _historia(modelo, celdas, personas)
    _limites(modelo, fuentes, opciones)
    _restricciones_fisicas(modelo, contexto, personas, fuentes)
    _equidad(modelo, personas, fuentes, celdas, historia)
    _exigir(modelo["boundaryComplete"], "Falta contexto obligatorio en los bordes.", "INCOMPLETE_CONTEXT")
