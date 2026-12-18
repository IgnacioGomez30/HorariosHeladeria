"""Resuelve el perfil fechado a las políticas de B05, compartidas con el capturador de B08."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import pairwise

from heladeria.dominio.configuracion import Individual, Perfil, TipoSolicitud, hora, selector
from heladeria.dominio.disponibilidad import Disponibilidad, Indisponibilidad
from heladeria.dominio.francos import CupoFrancos, EstadoCasilla as E
from heladeria.dominio.patrones import BloquePatron, Patron, ReglaCalendario, resolver_dia
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.reglas import DatoPendiente, MetaMinutos, Regla, Vigencia
from heladeria.dominio.tiempo import Intervalo, dia_civil
from heladeria.validacion import DescansoMinimo, ReglasValidacion
from heladeria.validacion.autorizaciones import (
    Autorizaciones, EstadosAutorizados, PatronesAutorizados, ReglaFisica,
)
from heladeria.validacion.cobertura import Cobertura, Demanda
from heladeria.validacion.limites import LimitePeriodo, RangoMinutos

from .configuracion import DatosLocales, VersionPerfil


_DIA = timedelta(days=1)


@dataclass(frozen=True)
class Resuelto:
    reglas: ReglasValidacion
    preferencias: tuple[tuple[str, date], ...]
    grupos: tuple[tuple[str, str], ...]


def _version(datos: DatosLocales, fecha: date, demo: bool) -> VersionPerfil:
    actual = datos.version(fecha)
    if actual is None:
        raise DatoPendiente(f"Falta el perfil del {fecha}. Cargá el local y revisá las reglas individuales.")
    if not demo:
        if actual.revision is None:
            raise DatoPendiente(f"Falta definir una condición laboral en el perfil del {fecha}. Revisá el encuadre.")
        if actual.revision.obligaciones_sin_soporte:
            raise DatoPendiente(f"Esta regla todavía no se puede validar. Revisá el encuadre del {fecha}.")
    return actual


def _local(fecha: date, perfil: Perfil):
    vigencia = Vigencia(fecha, fecha + _DIA)
    horarios = tuple(
        ReglaCalendario(Regla(a.dia, 1, vigencia, a.horario()), selector(a.dia), a.prioridad)
        for a in perfil.aperturas
    )
    dia = resolver_dia(fecha, horarios, perfil.feriados)
    aplicables = []
    for clave, _ in dia.fuentes:
        franjas = tuple(n for n in perfil.cobertura if n.dia == clave)
        aplicables.append(sorted(franjas, key=lambda n: n.tramo.extremos))
    demanda = aplicables[0]
    if any([(n.tramo, n.empleados, n.total, n.ideal_empleados, n.ideal_total) for n in otras] !=
           [(n.tramo, n.empleados, n.total, n.ideal_empleados, n.ideal_total) for n in demanda]
           for otras in aplicables[1:]):
        raise DatoPendiente(f"Feriado y víspera tienen distinta cobertura el {fecha}. Elegí la prioridad.")
    tramos = tuple(Demanda(f"cobertura.{n.dia}.{i}", fecha, n.tramo.en(fecha), n.empleados,
                           n.total, n.ideal_empleados, n.ideal_total) for i, n in enumerate(demanda))
    if dia.publico:
        cursor = dia.publico.inicio
        for n in tramos:
            if n.franja.inicio <= cursor:
                cursor = max(cursor, n.franja.fin)
        if cursor < dia.publico.fin:
            raise DatoPendiente(f"Falta definir la cobertura del {fecha}. Completá toda la atención, incluso ceros.")
    return dia, tramos


def _cobertura(desde: date, hasta: date, demandas, compromisos) -> Cobertura:
    inicio = dia_civil(desde).inicio
    fin = max([dia_civil(hasta).inicio, *(d.franja.fin for d in demandas)])
    # Cada selector declara todas sus franjas de servicio, incluidos preparación y cierre.
    # Fuera de ellas no se exige presencia. Un hueco con público ya se rechazó en _local.
    bordes = sorted({inicio, fin, *(v for d in demandas for v in (d.franja.inicio, d.franja.fin))})
    segmentos = []
    for ini, final in pairwise(bordes):
        valores = [n for n in demandas if n.franja.contiene(ini)]
        if not valores:
            segmentos.append(Demanda("fuera de servicio", desde, Intervalo(ini, final), 0, 0))
        elif len(valores) > 1:
            raise DatoPendiente(f"Se superponen las demandas operativas del {valores[0].fecha} y {valores[1].fecha}.")
        else:
            n = valores[0]
            segmentos.append(Demanda(n.regla, n.fecha, Intervalo(ini, final), n.minimo_empleados,
                                     n.minimo_total, n.ideal_empleados, n.ideal_total))
    return Cobertura(Intervalo(inicio, fin), tuple(segmentos), True, compromisos)


def _individual(version: VersionPerfil, persona: Persona, fecha: date, demo: bool) -> Individual:
    if not demo and persona.id not in version.revision.personas:
        raise DatoPendiente(f"El perfil laboral no incluye a {persona.distintivo} el {fecha}. Revisá el alcance.")
    ficha = version.perfil.individual(persona.id)
    if not ficha or ficha.descanso is None or ficha.fijos is None or ficha.rotativos is None:
        raise DatoPendiente(f"Faltan reglas individuales de {persona.distintivo} para {fecha}. Abrí Personal.")
    if not ficha.disponibilidad or not ficha.variantes:
        raise DatoPendiente(f"Faltan jornadas o disponibilidad de {persona.distintivo} para {fecha}. Abrí Personal.")
    return ficha


def _patrones(persona, fecha, ficha, dia):
    vigencia = Vigencia(fecha, fecha + _DIA)
    reglas = []
    for i, variante in enumerate(ficha.variantes):
        if fecha.weekday() in variante.dias:
            bloques = tuple(BloquePatron(hora(t.inicio), hora(t.fin)) for t in variante.bloques)
            patron = Patron(frozenset({persona.id}), frozenset(variante.dias), bloques,
                            -variante.antes, variante.despues)
            reglas.append(Regla(f"variante.{persona.id}.{i}", 1, vigencia, patron))
    return PatronesAutorizados("jornadas", persona.id, fecha, tuple(r.clave for r in reglas), tuple(reglas), dia)


def _estados(persona, fecha, ficha, solicitudes, permite_trabajar):
    if TipoSolicitud.AUSENCIA in solicitudes:
        if TipoSolicitud.FRANCO in solicitudes or fecha.weekday() in ficha.fijos:
            raise DatoPendiente(f"Revisá la coincidencia de licencia y franco de {persona.distintivo} el {fecha}.")
        return (E.AUSENCIA,)
    if fecha.weekday() in ficha.fijos:
        return (E.FRANCO_FIJO,)
    if TipoSolicitud.FRANCO in solicitudes:
        if not ficha.rotativos:
            raise DatoPendiente(f"El franco del {fecha} no está previsto en el cupo de {persona.distintivo}.")
        return (E.FRANCO_ROTATIVO,)
    opciones = []
    if permite_trabajar:
        opciones.append(E.TRABAJO)
    if ficha.rotativos:
        opciones.append(E.FRANCO_ROTATIVO)
    if persona.rol is Rol.PROPIETARIO:
        opciones.append(E.SIN_ASIGNAR)
    if not opciones:
        raise DatoPendiente(f"Falta acordar el estado de {persona.distintivo} para el cierre del {fecha}.")
    return tuple(opciones)


def _limites_semana(datos, persona, lunes, demo):
    fin = lunes + 7 * _DIA
    fichas = [_individual(_version(datos, lunes + i * _DIA, demo), persona, lunes + i * _DIA, demo)
              for i in range(7) if persona.activa(lunes + i * _DIA)]
    parametros = {(f.fijos, f.rotativos, f.minimo, f.maximo, f.meta, f.clase) for f in fichas}
    if len(parametros) != 1:
        raise DatoPendiente(f"Los límites de {persona.distintivo} cambian en la semana del {lunes}. "
                            "Falta resolver la transición de ese ciclo.")
    f = fichas[0]
    periodo = Vigencia(lunes, fin)
    valores = [("francos", CupoFrancos(frozenset(f.fijos), f.rotativos))]
    if f.minimo is not None or f.maximo is not None:
        valores.append(("minutos.semana", RangoMinutos(f.minimo, f.maximo)))
    if f.meta is not None:
        valores.append(("meta.semana", MetaMinutos(f.meta, f.clase)))
    for clave, valor in valores:
        yield LimitePeriodo(persona.id, clave, lunes, fin, (Regla(clave, 1, periodo, valor),))


def resolver(datos: DatosLocales, personas: tuple[Persona, ...], desde: date, hasta: date, demo: bool) -> Resuelto:
    if not 0 < (hasta - desde).days <= 366:
        raise DatoPendiente("Revisá un período entre un día y un año.")
    dias = tuple(desde + i * _DIA for i in range((hasta - desde).days))
    fisicas, patrones, estados, descansos, limites, demandas, preferencias = [], [], [], [], [], [], []
    compromisos, inactividad, solicitudes = defaultdict(list), defaultdict(list), defaultdict(set)
    versiones = {d: _version(datos, d, demo) for d in dias}
    if not any(p.activa(d) for p in personas for d in dias):
        raise DatoPendiente("Agregá personal activo para el período.")
    fechas = {}
    for d, v in versiones.items():
        local, necesidades = _local(d, v.perfil)
        fechas[d] = local, bool(local.publico or necesidades)
        demandas.extend(necesidades)
    for s in datos.solicitudes:
        if not desde - _DIA <= s.fecha <= hasta:
            continue
        solicitudes[s.persona_id, s.fecha].add(s.tipo)
        if s.tipo == TipoSolicitud.PREFERENCIA:
            if desde <= s.fecha < hasta:
                preferencias.append((s.persona_id, s.fecha))
        elif s.tipo == TipoSolicitud.COMPROMISO:
            compromisos[s.persona_id].append(s.tramo.en(s.fecha))
        elif s.tipo in (TipoSolicitud.IMPEDIMENTO, TipoSolicitud.DIA_CIVIL, TipoSolicitud.INACTIVIDAD):
            tramo = s.tramo.en(s.fecha) if s.tramo else dia_civil(s.fecha)
            fisicas.append(ReglaFisica.indisponible(s.tipo.value, Indisponibilidad(s.persona_id, tramo)))
            if s.tipo == TipoSolicitud.INACTIVIDAD:
                inactividad[s.persona_id].append(tramo)

    grupos = []
    for p in personas:
        activos = [d for d in dias if p.activa(d)]
        if not activos:
            continue
        descansos_persona, disponibilidad, rotativos = set(), [], set()
        for d in activos:
            ficha = _individual(versiones[d], p, d, demo)
            descansos_persona.add(ficha.descanso)
            rotativos.add(ficha.rotativos)
            dia, trabajo = fechas[d]
            patrones.append(_patrones(p, d, ficha, dia))
            permitidos = _estados(p, d, ficha, solicitudes[p.id, d], trabajo)
            estados.append(EstadosAutorizados(p.id, d, permitidos))
            if ficha.maximo_diario is not None:
                limite = Regla("minutos.dia", 1, Vigencia(d, d + _DIA), RangoMinutos(maximo=ficha.maximo_diario))
                limites.append(LimitePeriodo(p.id, limite.clave, d, d + _DIA, (limite,)))
        if len(descansos_persona) != 1:
            raise DatoPendiente(f"Cambia el descanso de {p.distintivo}. Esta transición todavía no se puede validar.")
        descansos.append(DescansoMinimo("descanso", p.id, descansos_persona.pop(), tuple(inactividad[p.id])))
        for lunes in sorted({d - d.weekday() * _DIA for d in activos}):
            limites.extend(_limites_semana(datos, p, lunes, demo))
        for d in (desde - _DIA, *dias, hasta):
            v = datos.version(d)
            ficha = v.perfil.individual(p.id) if v else None
            if ficha and p.activa(d):
                disponibilidad.extend(t.tramo.en(d) for t in ficha.disponibilidad if d.weekday() in t.dias)
        # La ventana incluye la posible cola del último día operativo. La disponibilidad
        # semanal se une físicamente, también con permisos iniciados la víspera.
        ventana = Intervalo(dia_civil(desde).inicio, dia_civil(hasta).fin)
        fisicas.append(ReglaFisica("disponibilidad", p.id, ventana, Disponibilidad(p.id, tuple(disponibilidad))))
        if p.rol == Rol.EMPLEADO and len(rotativos) == 1 and min(rotativos) > 0 and all(
            versiones[d].perfil.equidad for d in activos
        ):
            grupos.append((p.id, f"rotativos-{min(rotativos)}"))
    reglas = ReglasValidacion(tuple(descansos), Autorizaciones(tuple(fisicas), tuple(patrones), tuple(estados)),
                              tuple(limites), (_cobertura(desde, hasta, demandas, compromisos),))
    return Resuelto(reglas, tuple(preferencias), tuple(grupos))
