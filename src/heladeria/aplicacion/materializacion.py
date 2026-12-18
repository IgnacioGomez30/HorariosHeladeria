"""Proyección finita de las reglas y celdas capturadas al contrato 1.0."""

from datetime import UTC, datetime, timedelta

from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.patrones import materializar
from heladeria.dominio.personas import Rol
from heladeria.dominio.reglas import DatoPendiente, resolver_regla
from heladeria.dominio.tiempo import VERSION_IANA, ZONA_LOCAL, dia_civil
from heladeria.validacion.descansos import _acredita
from heladeria.validacion.autorizaciones import comprobar_autorizaciones

from .busqueda import ErrorPreparacion, _id, _periodo_fisico
from .horarios import CambioProtegido, Fijacion, comprobar_transicion
from .proyeccion_reglas import compilar_reglas


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_CELDAS = 30_000
_MAX_PROPUESTAS_LOCALES = 100_000


def instante(minuto):
    try:
        return (_EPOCH + timedelta(minutes=minuto)).isoformat(timespec="seconds").replace("+00:00", "Z")
    except OverflowError as error:
        raise ErrorPreparacion("UNSUPPORTED_RULE", "Un intervalo excede la escala temporal del contrato.") from error


def franja(intervalo):
    return {"start": instante(intervalo.inicio), "end": instante(intervalo.fin)}


class _Fuentes:
    def __init__(self, sal, revision):
        self.sal = sal
        self.revision = revision
        self.filas = {}

    def agregar(self, clase, clave, version=None):
        revision = self.revision if version is None else version
        fuente = _id(self.sal, clase, clave, revision)
        self.filas[fuente] = {"id": fuente, "revisionId": _id(self.sal, revision), "kind": clase}
        return fuente


def _comprometido(bloque, persona, reglas):
    # Una ventana puede estar respaldada por varios compromisos adyacentes.
    return any(_acredita(bloque, tuple(sorted(c.compromisos.get(persona.id, ()))))
               for c in reglas.cobertura)


def _bloque(bloque, persona, reglas):
    soporte = "NONE"
    if persona.rol is Rol.PROPIETARIO:
        soporte = "COMMITTED" if _comprometido(bloque, persona, reglas) else "TO_COMMIT"
    return dict(franja(bloque), support=soporte)


def _seleccion(casilla, persona, reglas):
    if casilla is None:
        return None
    return {
        "kind": casilla.estado.value,
        "blocks": [_bloque(b, persona, reglas) for b in casilla.jornada.bloques] if casilla.jornada else [],
    }


def _permisos(reglas, clave):
    encontrados = [r for r in reglas.autorizaciones.estados if (r.persona_id, r.fecha) == clave]
    if not encontrados:
        raise ErrorPreparacion("INCOMPLETE_CONTEXT", f"Faltan los estados permitidos para {clave[1]}.")
    return set.intersection(*(set(r.permitidos) for r in encontrados))


def _opciones(persona, fecha, base, insumos, fuentes, presupuesto):
    reglas = insumos.reglas
    clave = persona.id, fecha
    permitidos = _permisos(reglas, clave)
    if persona.rol is Rol.EMPLEADO:
        permitidos.discard(EstadoCasilla.SIN_ASIGNAR)
    fuente_persona = fuentes.agregar("PERSON", persona.id)
    variantes = {Casilla(*clave, estado): {fuente_persona}
                 for estado in sorted(permitidos - {EstadoCasilla.TRABAJO})}
    if EstadoCasilla.TRABAJO in permitidos:
        patrones = [p for p in reglas.autorizaciones.patrones if (p.persona_id, p.fecha) == clave]
        if not patrones or any(p.claves is None for p in patrones):
            raise ErrorPreparacion("INCOMPLETE_CONTEXT", f"Faltan patrones autorizados para {fecha}.")
        for politica in patrones:
            for nombre in politica.claves:
                try:
                    fuente = resolver_regla(politica.versiones, nombre, fecha)
                    patron = fuente.valor
                    if clave[0] not in patron.personas or fecha.weekday() not in patron.dias:
                        continue
                    inicio, fin = patron.desplazamiento_min, patron.desplazamiento_max
                    intentos = (fin - inicio) // insumos.paso + 1
                    presupuesto[0] -= intentos
                    if presupuesto[0] < 0:
                        raise ErrorPreparacion("RESOURCE_LIMIT", "El dominio excede el límite de materialización.")
                    origen = fuentes.agregar("PATTERN", fuente.clave, fuente.version)
                    calendarios = {
                        fuentes.agregar("CALENDAR", clave_cal, version)
                        for clave_cal, version in (politica.dia_local.fuentes if politica.dia_local else ())
                    }
                    for ajuste in range(inicio, fin + 1, insumos.paso):
                        jornada = materializar(fuente, persona, fecha, politica.dia_local, desplazamiento=ajuste)
                        casilla = Casilla(*clave, EstadoCasilla.TRABAJO, jornada)
                        variantes.setdefault(casilla, set()).update({origen, *calendarios})
                except DatoPendiente as error:
                    raise ErrorPreparacion("INCOMPLETE_CONTEXT", str(error)) from error
        # Una jornada manual exacta puede estar fuera del paso de generación.
        if base is not None and base.jornada is not None:
            variantes.setdefault(base, {fuente_persona})
    return {casilla: origen for casilla, origen in variantes.items()
            if _autorizada(casilla, persona, reglas)}


def _autorizada(casilla, persona, reglas):
    hallazgos = tuple(comprobar_autorizaciones((casilla,), {persona.id: persona}, reglas.autorizaciones))
    if any(h.estado.value == "faltan datos" for h in hallazgos):
        raise ErrorPreparacion("INCOMPLETE_CONTEXT", f"Falta una autorización efectiva del {casilla.fecha_operativa}.")
    if persona.rol is Rol.PROPIETARIO and casilla.jornada:
        if not all(_comprometido(b, persona, reglas) for b in casilla.jornada.bloques):
            return False
    return not hallazgos


def _fijaciones(clave, base, calendario, corte):
    fijadas = {f: valor for f, valor in calendario.fijaciones.items() if f.clave == clave}
    if base and base.jornada:
        for bloque in base.jornada.bloques:
            if bloque.inicio <= corte:
                fijadas[Fijacion(clave, bloque)] = bloque
    return fijadas


def _comprobable(base, nueva, fijadas, corte):
    if any(valor != (nueva if f.bloque is None else (f.bloque if nueva.jornada and
                    f.bloque in nueva.jornada.bloques else None)) for f, valor in fijadas.items()):
        return False
    try:
        comprobar_transicion((nueva.persona_id, nueva.fecha_operativa), base, nueva, corte)
    except CambioProtegido:
        return False
    return True


def materializar_modelo(estado, vigente, calendario, personas, insumos, alcance, corte, sal):
    from .equidad_busqueda import compilar_equidad

    contexto, editable = alcance.contexto, alcance.editable
    reglas = insumos.reglas
    if (contexto.hasta - contexto.desde).days * max(1, len(personas)) > _MAX_CELDAS:
        raise ErrorPreparacion("RESOURCE_LIMIT", "El período y padrón exceden el límite de materialización.")
    fuentes = _Fuentes(sal, insumos.version)
    ids = {p.id: _id(sal, "persona", p.id) for p in personas}
    visibles = tuple(sorted(personas, key=lambda p: p.id))
    por_persona = {p.id: p for p in visibles}
    ventana = _periodo_fisico(contexto)
    for clave, casilla in vigente.casillas.items():
        if casilla.jornada and any(ventana.interseccion(b) for b in casilla.jornada.bloques):
            if not contexto.contiene(clave[1]) or clave[0] not in por_persona:
                raise ErrorPreparacion("INCOMPLETE_CONTEXT", "Una jornada real de borde quedó fuera del contexto.")
    celdas, candidatos = {}, {}
    capacidades = {"cells-v1"}
    presupuesto = [_MAX_PROPUESTAS_LOCALES]
    for persona in visibles:
        for fecha in contexto.dias():
            if not persona.activa(fecha):
                if (persona.id, fecha) in vigente.casillas:
                    raise ErrorPreparacion("UNSUPPORTED_RULE", "El padrón difiere de una asignación conservada.")
                continue
            clave = persona.id, fecha
            base = calendario.casillas.get(clave)
            oficial = vigente.casillas.get(clave)
            fuera = not editable.contiene(fecha)
            if fuera:
                base = oficial
            fijadas = _fijaciones(clave, base, calendario, corte)
            futura = base is not None and base.jornada is not None and any(
                b.inicio > corte for b in base.jornada.bloques
            )
            fija = (Fijacion(clave) in fijadas
                    or fuera and (oficial is not None or alcance.operacion == "REPAIR")
                    or dia_civil(fecha).fin <= corte and not futura)
            if fija and (base is None or (persona.rol is Rol.EMPLEADO and base.estado is EstadoCasilla.SIN_ASIGNAR)):
                raise ErrorPreparacion("INCOMPLETE_CONTEXT", f"Falta la asignación fija de {fecha}.")
            if alcance.operacion == "REPAIR" and not fija and oficial is None:
                raise ErrorPreparacion("INCOMPLETE_CONTEXT", f"Falta la asignación de base para reparar el {fecha}.")
            if fija:
                if base.estado not in _permisos(reglas, clave) or not _autorizada(base, persona, reglas):
                    raise ErrorPreparacion("LOCK_CONFLICT", f"La asignación de {fecha} contradice las reglas actuales.")
                opciones = {base: {fuentes.agregar("HISTORY", clave, estado.vigente)}}
            else:
                opciones = _opciones(persona, fecha, base, insumos, fuentes, presupuesto)
                opciones = {c: f for c, f in opciones.items() if _comprobable(base, c, fijadas, corte)}
                if fijadas and not opciones:
                    raise ErrorPreparacion("LOCK_CONFLICT", f"Ninguna opción conserva lo fijado el {fecha}.")
            celda = _id(sal, *clave)
            choices = []
            preferencia = int(clave in insumos.preferencias)
            for casilla, origen in opciones.items():
                if preferencia:
                    origen.add(fuentes.agregar("PREFERENCE", clave))
                if casilla.jornada:
                    origen.add(fuentes.agregar("AVAILABILITY", clave))
                    if persona.rol is Rol.PROPIETARIO:
                        origen.add(fuentes.agregar("SUPPORT", clave))
                elif casilla.estado is EstadoCasilla.AUSENCIA:
                    origen.add(fuentes.agregar("EXCEPTION", clave))
                valor = _seleccion(casilla, persona, reglas)
                opcion = _id(sal, celda, valor)
                candidatos[celda, opcion] = casilla
                choices.append({
                    "id": opcion, "selection": valor, "sourceIds": sorted(origen),
                    "preferencePenalty": preferencia if casilla.jornada else 0,
                })
            baseline = base if fija or alcance.operacion == "GENERATE" else oficial
            locks = [{
                "mode": "DAY" if fijacion.bloque is None else "BLOCK",
                "value": (_seleccion(valor, persona, reglas) if fijacion.bloque is None
                          else _bloque(valor, persona, reglas)),
                "sourceId": fuentes.agregar("LOCK", (clave, fijacion.alcance)),
            } for fijacion, valor in sorted(fijadas.items(), key=lambda item: item[0].alcance)]
            celdas[clave] = {
                "id": celda, "personId": ids[persona.id], "day": fecha.isoformat(),
                "scope": "FIXED" if fija else "WITNESS" if fuera else "EDIT",
                "choices": sorted(choices, key=lambda o: o["id"]),
                "baseline": _seleccion(baseline, persona, reglas), "locks": locks,
            }
    bounds, rest, coverage = compilar_reglas(reglas, celdas, candidatos, por_persona, alcance, ids, fuentes)
    historicas, equidad = compilar_equidad(insumos, vigente, celdas, por_persona, fuentes, ids, estado, alcance)
    for dato, capacidad in (
        (bounds, "bounds-v1"), (rest, "real-rest-v1"), (coverage, "coverage-v1"),
        (any(c["locks"] for c in celdas.values()), "locks-v1"),
        (any(p.rol is Rol.PROPIETARIO for p in visibles), "owners-v1"),
        (any(o["preferencePenalty"] for c in celdas.values() for o in c["choices"]), "preferences-v1"),
        (alcance.operacion == "REPAIR", "repair-v1"), (equidad, "fairness-v1"),
    ):
        if dato:
            capacidades.add(capacidad)
    modelo = {
        "timeZone": ZONA_LOCAL, "tzdataVersion": VERSION_IANA, "editPeriod": editable.a_objeto(),
        "visiblePeriod": alcance.visible.a_objeto(), "contextPeriod": contexto.a_objeto(),
        "people": [{"id": ids[p.id], "role": p.rol.value} for p in visibles],
        "sources": list(fuentes.filas.values()), "cells": list(celdas.values()), "bounds": bounds,
        "rest": rest, "coverage": coverage, "history": historicas, "fairness": equidad,
        "candidateDomainComplete": insumos.paso == 1, "boundaryComplete": True,
    }
    return modelo, candidatos, capacidades
