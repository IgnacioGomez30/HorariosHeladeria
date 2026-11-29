"""Validación independiente del calendario resultante de una edición manual."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import combinations

from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol, catalogo_personal
from heladeria.dominio.tiempo import Intervalo, Jornada, dia_civil, fecha_hora_local

from .autorizaciones import Autorizaciones, comprobar_autorizaciones
from .cobertura import Cobertura, comprobar_cobertura
from .descansos import DescansoMinimo, comprobar_descansos
from .informe import Estado, Hallazgo, Informe
from .limites import LimitePeriodo, comprobar_limites


@dataclass(frozen=True)
class ReglasValidacion:
    """Políticas aplicables al período y a las ventanas de cálculo afectadas."""

    descansos: tuple[DescansoMinimo, ...] = ()
    autorizaciones: Autorizaciones = Autorizaciones()
    limites: tuple[LimitePeriodo, ...] = ()
    cobertura: tuple[Cobertura, ...] = ()


type Clave = tuple[str, date]


def _combinar(desde: date, hasta: date, conservadas: Iterable[Casilla],
              propuestas: Iterable[Casilla], hallazgos: list[Hallazgo]) -> dict[Clave, Casilla]:
    capas = []
    for fuente, editable in ((conservadas, False), (propuestas, True)):
        capa: dict[Clave, Casilla | None] = {}
        for casilla in fuente:
            fecha = casilla.fecha_operativa
            clave = casilla.persona_id, fecha
            if editable and not desde <= fecha < hasta:
                hallazgos.append(Hallazgo(Estado.INCUMPLE, "alcance",
                                          "El cambio está fuera de las fechas autorizadas.", *clave))
                continue
            capa[clave] = None if clave in capa else casilla
        capas.append(capa)

    efectivas = {}
    for clave, casilla in (capas[0] | capas[1]).items():
        if casilla is None:
            hallazgos.append(Hallazgo(Estado.INCUMPLE, "casilla.duplicada",
                                      "La misma fuente contiene dos casillas para esta clave.", *clave))
        else:
            efectivas[clave] = casilla
    return efectivas


def _comprobar_casillas(efectivas, personal, desde, hasta, ventana):
    for (persona_id, fecha), casilla in efectivas.items():
        en_periodo = desde <= fecha < hasta
        if not en_periodo and not (casilla.jornada and
                                  any(ventana.interseccion(b) for b in casilla.jornada.bloques)):
            continue
        persona = personal.get(persona_id)
        if persona is None:
            yield Hallazgo(Estado.FALTAN_DATOS, "persona", "Falta la ficha de la persona.",
                           persona_id, fecha)
        elif not persona.activa(fecha):
            yield Hallazgo(Estado.INCUMPLE, "persona.actividad",
                           "La casilla está fuera del período de actividad de la persona.", persona_id, fecha)

    for persona in personal.values():
        dia = max(desde, persona.desde)
        fin = min(hasta, persona.hasta or hasta)
        while dia < fin:
            casilla = efectivas.get((persona.id, dia))
            if casilla is None or (casilla.estado is EstadoCasilla.SIN_ASIGNAR and persona.rol is Rol.EMPLEADO):
                yield Hallazgo(Estado.FALTAN_DATOS, "casilla.pendiente",
                               "Falta definir la asignación de esta fecha operativa.", persona.id, dia)
            dia += timedelta(days=1)


def _conflicto_jornadas(primera, segunda, recorte) -> Iterator[Hallazgo]:
    if primera.fin <= segunda.inicio:
        return
    detalle = f"Conflicto entre las jornadas operativas del {primera.fecha_operativa} y del {segunda.fecha_operativa}."
    solape_real = False
    for bloque in primera.bloques:
        for otro in segunda.bloques:
            comun = bloque.interseccion(otro)
            if comun is None:
                continue
            solape_real = True
            tramo = comun if recorte is None else comun.interseccion(recorte)
            if tramo:
                yield Hallazgo(Estado.INCUMPLE, "solapamiento", detalle, primera.persona_id,
                               fecha_hora_local(tramo.inicio).date(), tramo)
    if not solape_real:
        # También es incompatible ubicar una jornada en la pausa de otra, o
        # invertir el orden físico de dos fechas operativas.
        tramo = Intervalo(segunda.inicio, min(primera.fin, segunda.fin))
        if recorte is not None:
            tramo = tramo.interseccion(recorte)
        if tramo:
            yield Hallazgo(Estado.INCUMPLE, "orden.jornadas", detalle, primera.persona_id,
                           fecha_hora_local(tramo.inicio).date(), tramo)


def _comprobar_orden(casillas, desde, hasta, ventana):
    por_persona: dict[str, list[Jornada]] = defaultdict(list)
    for casilla in casillas:
        if casilla.jornada:
            por_persona[casilla.persona_id].append(casilla.jornada)
    for jornadas in por_persona.values():
        for primera, segunda in combinations(sorted(jornadas, key=lambda j: j.fecha_operativa), 2):
            interior = any(desde <= j.fecha_operativa < hasta for j in (primera, segunda))
            yield from _conflicto_jornadas(primera, segunda, None if interior else ventana)


def validar(
    desde: date, hasta: date, *, personas: Iterable[Persona], conservadas: Iterable[Casilla],
    propuestas: Iterable[Casilla], reglas: ReglasValidacion | None, vecinos_completos: bool,
) -> Informe:
    """Revisa [desde, hasta). Las propuestas reemplazan casillas completas por persona y fecha.

    Las conservadas incluyen los vecinos físicos, las fechas de los ciclos y las
    jornadas adyacentes. vecinos_completos acredita la carga de los bloques que
    pueden tocar las ventanas físicas. El reposo requiere además evidencia de
    las jornadas consecutivas o de la inactividad en sus bordes.
    """
    if type(desde) is not date or type(hasta) is not date or hasta <= desde:
        raise ValueError("El alcance debe ser un período de fechas operativas no vacío.")
    if type(vecinos_completos) is not bool:
        raise ValueError("Indicá si se conocen los vecinos de las ventanas físicas.")
    personal = catalogo_personal(personas)
    ventana = Intervalo(dia_civil(desde).inicio, dia_civil(hasta - timedelta(days=1)).fin)
    hallazgos: list[Hallazgo] = []
    efectivas = _combinar(desde, hasta, conservadas, propuestas, hallazgos)
    casillas = tuple(efectivas[k] for k in sorted(efectivas))
    hallazgos.extend(_comprobar_casillas(efectivas, personal, desde, hasta, ventana))
    hallazgos.extend(_comprobar_orden(casillas, desde, hasta, ventana))
    if not vecinos_completos:
        hallazgos.append(Hallazgo(Estado.FALTAN_DATOS, "contexto.fisico",
                                  "Faltan turnos vecinos que podrían tocar el período.", fecha=desde, franja=ventana))
    if reglas is None:
        hallazgos.append(Hallazgo(Estado.FALTAN_DATOS, "reglas",
                                  "Falta identificar las políticas aplicables.", fecha=desde))
    else:
        calendario_completo = vecinos_completos and not any(
            h.regla in {"casilla.pendiente", "casilla.duplicada"} for h in hallazgos
        )
        hallazgos.extend(comprobar_descansos(casillas, personal, reglas.descansos, desde, hasta))
        hallazgos.extend(comprobar_autorizaciones(casillas, personal, reglas.autorizaciones))
        hallazgos.extend(comprobar_limites(casillas, personal, reglas.limites))
        for politica in reglas.cobertura:
            if not calendario_completo:
                politica = replace(politica, horario_completo=False)
            hallazgos.extend(comprobar_cobertura(casillas, personal, politica))
    return Informe(tuple(dict.fromkeys(hallazgos)))
