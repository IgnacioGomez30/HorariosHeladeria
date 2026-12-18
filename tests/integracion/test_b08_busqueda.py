"""T11, T17, T20, T24, T28, T29 y T32 con el circuito transaccional real."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json

import pytest

from heladeria.aplicacion.busqueda import (
    AlcanceBusqueda, ErrorPreparacion, Periodo, PropuestaRechazada, aplicar_propuesta,
    comprobar_vigencia, preparar_busqueda, verificar_propuesta,
)
from heladeria.aplicacion.horarios import ConflictoRevision, Edicion, Fijacion, SolicitudConfirmacion
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.infraestructura.agenda import abrir_agenda
from heladeria.optimizador.contrato.codec import a_objeto, codificar_respuesta
from heladeria.optimizador.contrato.respuesta import verificar_respuesta

DIA = timedelta(days=1)
LUNES = date(2030, 4, 1)
SEMANA = Periodo(LUNES, LUNES + 7 * DIA)
AHORA = datetime(2030, 3, 20, tzinfo=UTC)
OPCIONES = dict(profiles=["BALANCED"], timeLimitMs=10_000, seed=1, threads=1,
                minMaterialMinutes=60, fairnessToleranceUnits=[0, 0, 0], maxProposals=1)


@pytest.fixture
def agenda(tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: AHORA) as sesion:
        sesion.configuracion.cargar_ejemplo(LUNES)
        yield sesion


def capturar(agenda, borrador=None, editable=SEMANA, operacion="GENERATE", resolver=None):
    alcance = AlcanceBusqueda(editable, SEMANA, SEMANA, operacion)
    return preparar_busqueda(agenda, resolver or agenda.configuracion.resolver_busqueda,
                             alcance, OPCIONES, sesion="prueba", borrador=borrador)


def resolver(captura):
    from heladeria.optimizador.motor import resolver as motor
    respuesta = motor(a_objeto(captura.peticion), captura.digest)
    assert respuesta["status"] in ("FEASIBLE", "OPTIMAL"), respuesta["diagnostics"]
    return verificar_respuesta(captura.bytes, codificar_respuesta(respuesta))


def verificar(agenda, captura):
    respuesta = resolver(captura)
    return verificar_propuesta(agenda, agenda.configuracion.resolver_busqueda, captura,
                              respuesta.proposals[0], respuesta=respuesta)


def aplicar(agenda, captura, sello):
    return aplicar_propuesta(agenda, agenda.configuracion.resolver_busqueda, captura, sello)


def confirmar(agenda, borrador):
    return agenda.confirmar(SolicitudConfirmacion("demo", borrador.id, borrador.generacion,
                                               SEMANA.desde, SEMANA.hasta))


def test_captura_inmutable_anonima_efectiva_y_sin_efectos(agenda):
    captura, otra = capturar(agenda), capturar(agenda)
    entrada = captura.peticion
    assert entrada.snapshotToken == otra.token and entrada.requestId != otra.peticion.requestId
    assert sha256(captura.bytes).hexdigest() == captura.digest
    assert all(p.nombre.encode() not in captura.bytes and p.id.encode() not in captura.bytes
               for p in captura.personas)
    with pytest.raises(FrozenInstanceError):
        entrada.model.cells[0].day = "2031-04-01"
    with pytest.raises(TypeError):
        captura.opciones["id", "op"] = None
    assert len(entrada.model.cells) == 42 and len(entrada.model.fairness[0].members) == 4
    assert not entrada.model.history
    assert agenda.vigente()[0] is None and not agenda.borradores()
    propietarios = {p.id for p in entrada.model.people if p.role == "OWNER"}
    apoyos = [(c.day, b.support) for c in entrada.model.cells if c.personId in propietarios
              for o in c.choices for b in o.selection.blocks]
    assert apoyos == [("2030-04-06", "COMMITTED")]


def test_elegir_crea_un_solo_borrador_con_evidencia_y_no_publica(agenda):
    captura = capturar(agenda)
    sello = verificar(agenda, captura)
    assert not agenda.borradores()
    borrador = aplicar(agenda, captura, sello)
    assert agenda.vigente()[0] is None and len(agenda.borradores()) == 1
    with pytest.raises(ConflictoRevision):
        aplicar(agenda, captura, sello)
    fila = agenda.almacen.con.execute(
        "SELECT input_bytes,digest,result_json FROM accepted_search WHERE draft_id=?", (borrador.id,),
    ).fetchone()
    assert fila[:2] == (captura.bytes, captura.digest)
    assert json.loads(fila[2])["solverVersion"]
    revertido = agenda.deshacer(borrador.id, borrador.generacion)
    assert not agenda.recuperar(borrador.id)[1].casillas
    recuperado = agenda.rehacer(borrador.id, revertido.generacion)
    assert confirmar(agenda, recuperado) == agenda.vigente()[0]


def test_rechaza_resultado_obsoleto_sin_publicar(agenda):
    borrador = agenda.abrir_borrador()
    captura = capturar(agenda, borrador)
    sello = verificar(agenda, captura)
    persona = captura.personas[0]
    edicion = Edicion.casilla(Casilla(persona.id, LUNES, EstadoCasilla.FRANCO_ROTATIVO))
    actual = agenda.autosalvar(borrador.id, 0, edicion)
    with pytest.raises(ConflictoRevision):
        aplicar(agenda, captura, sello)
    assert agenda.recuperar(actual.id)[1].casillas == {edicion.clave: edicion.valor}
    captura = capturar(agenda)
    sello = verificar(agenda, captura)
    agenda.configuracion.ausencia(persona.id, LUNES, captura.estado)
    with pytest.raises(ConflictoRevision):
        aplicar(agenda, captura, sello)
    assert agenda.vigente()[0] is None and agenda.borradores() == (actual,)


def test_aplica_solo_alcance_no_los_testigos(agenda):
    captura = capturar(agenda, editable=Periodo(LUNES, LUNES + DIA))
    assert {c.scope for c in captura.peticion.model.cells} == {"EDIT", "WITNESS"}
    borrador = aplicar(agenda, captura, verificar(agenda, captura))
    assert {d for _, d in agenda.recuperar(borrador.id)[1].casillas} == {LUNES}
    solicitud = SolicitudConfirmacion("parcial", borrador.id, borrador.generacion, LUNES, LUNES + DIA)
    assert agenda.previsualizar(solicitud).estado.value == "faltan datos"


def test_motor_alterado_falla_por_b05_y_por_integridad(agenda):
    captura = capturar(agenda)
    celdas = a_objeto(captura.peticion)["model"]["cells"]
    propuesta = {"assignments": [
        {"cellId": c["id"], "choiceId": c["choices"][0]["id"], "selection": c["choices"][0]["selection"]}
        for c in celdas
    ], "pendingSupportCells": []}
    for c, e in zip(celdas, propuesta["assignments"], strict=True):
        for o in c["choices"]:
            if o["selection"]["kind"] == "ROTATING_OFF":
                e.update(choiceId=o["id"], selection=o["selection"])
    with pytest.raises(PropuestaRechazada) as error:
        verificar_propuesta(agenda, agenda.configuracion.resolver_busqueda, captura, propuesta)
    assert any(h.regla == "francos" for h in error.value.informe.hallazgos)
    propuesta["assignments"][0]["selection"] = {"kind": "ABSENCE", "blocks": []}
    with pytest.raises(ErrorPreparacion):
        verificar_propuesta(agenda, agenda.configuracion.resolver_busqueda, captura, propuesta)
    assert not agenda.borradores()
