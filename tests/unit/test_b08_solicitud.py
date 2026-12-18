"""Conformidad semántica y casos adversariales de entrada del contrato 1.0."""

from copy import deepcopy
from json import loads
from pathlib import Path

import pytest

from heladeria.optimizador.contrato.errores import ErrorContrato
from heladeria.optimizador.contrato.solicitud import CAPACIDADES, instante_utc, verificar_solicitud

CONTRATOS = Path(__file__).parents[2] / "docs" / "contracts"


def solicitud(nombre="generate"):
    return loads((CONTRATOS / f"{nombre}.request.json").read_bytes())


@pytest.mark.parametrize("nombre", ["generate", "shortfall", "repair"])
def test_T24_vectores_normativos_son_solicitudes_validas(nombre):
    verificar_solicitud(solicitud(nombre), CAPACIDADES)


def test_T24_capacidad_omitida_y_motor_incompatible_dan_diagnostico():
    datos = solicitud()
    with pytest.raises(ErrorContrato, match="real-rest-v1") as error:
        verificar_solicitud(datos, CAPACIDADES - {"real-rest-v1"})
    assert error.value.codigo == "UNSUPPORTED_RULE"
    datos["requires"].remove("real-rest-v1")
    with pytest.raises(ErrorContrato, match="real-rest-v1"):
        verificar_solicitud(datos)


@pytest.mark.parametrize(
    ("campo", "valor", "diagnostico"),
    [
        ("editPeriod", {"start": "2027-02-30", "endExclusive": "2027-03-02"}, "no existe"),
        ("editPeriod", {"start": "2027-02-01", "endExclusive": "2027-02-01"}, "fin exclusivo"),
        ("contextPeriod", {"start": "2027-02-02", "endExclusive": "2027-02-03"}, "contenidos"),
        ("boundaryComplete", False, "contexto obligatorio"),
    ],
)
def test_T28_periodos_inconsistentes_y_bordes_incompletos(campo, valor, diagnostico):
    datos = solicitud()
    datos["model"][campo] = valor
    with pytest.raises(ErrorContrato, match=diagnostico) as error:
        verificar_solicitud(datos)
    assert error.value.codigo == ("INCOMPLETE_CONTEXT" if campo == "boundaryComplete" else "INVALID_MODEL")


def test_T33_dominio_truncado_es_distinto_de_contexto_incompleto():
    datos = solicitud()
    datos["model"]["candidateDomainComplete"] = False
    datos["model"]["cells"][0]["choices"] = []
    verificar_solicitud(datos)


def test_T29_fijacion_parcial_compara_extremos_y_apoyo_sin_redondear():
    datos = solicitud()
    datos["requires"].append("locks-v1")
    modelo = datos["model"]
    modelo["sources"].append({"id": "lock", "kind": "LOCK", "revisionId": "r1"})
    celda = modelo["cells"][0]
    bloque = celda["choices"][0]["selection"]["blocks"][0]
    celda["locks"].append({"mode": "BLOCK", "sourceId": "lock", "value": deepcopy(bloque)})
    verificar_solicitud(datos)
    bloque["end"] = "2027-02-02T04:01:00Z"
    with pytest.raises(ErrorContrato) as error:
        verificar_solicitud(datos)
    assert error.value.codigo == "LOCK_CONFLICT"


def test_T32_rechaza_opcion_semanticamente_identica_bajo_otro_id():
    datos = solicitud()
    opciones = datos["model"]["cells"][0]["choices"]
    opciones.append({**opciones[0], "id": "bajo-otro-id"})
    with pytest.raises(ErrorContrato, match="semánticamente equivalentes"):
        verificar_solicitud(datos)


def test_T32_rechaza_clave_operativa_duplicada_bajo_otro_id():
    datos = solicitud()
    celdas = datos["model"]["cells"]
    celdas.append({**celdas[0], "id": "celda-duplicada"})
    with pytest.raises(ErrorContrato, match="misma persona y fecha"):
        verificar_solicitud(datos)


def test_T32_rechaza_referencia_inexistente_en_padrón_o_coeficiente():
    datos = solicitud()
    cobertura = datos["model"]["coverage"][0]
    cobertura["eligiblePersonIds"].append("persona-ajena")
    with pytest.raises(ErrorContrato, match="padrón de cobertura"):
        verificar_solicitud(datos)
    cobertura["eligiblePersonIds"].remove("persona-ajena")
    datos["requires"].append("bounds-v1")
    datos["model"]["bounds"].append({
        "ruleId": "gap", "measure": "OP_MINUTES", "constant": 0, "min": 0,
        "terms": [{"cellId": "A-mon", "choiceId": "ausente", "coefficient": 1}],
    })
    with pytest.raises(ErrorContrato, match="término inexistente"):
        verificar_solicitud(datos)


@pytest.mark.parametrize("texto", [
    "2027-02-29T18:00:00Z", "2028-02-29T24:00:00Z", "2027-02-02T03:00:01Z",
    "2027-02-02T03:00:00-03:00", "2027-02-02T03:00:00.000Z",
])
def test_T27_rechaza_instantes_fuera_del_formato_utc_al_minuto(texto):
    with pytest.raises(ErrorContrato):
        instante_utc(texto)


def test_T05_medianoche_y_partida_con_minutos_enteros_y_orden():
    datos = solicitud()
    bloques = datos["model"]["cells"][0]["choices"][0]["selection"]["blocks"]
    bloques[:] = [
        {"start": "2027-02-01T22:00:00Z", "end": "2027-02-02T00:07:00Z", "support": "NONE"},
        {"start": "2027-02-02T01:03:00Z", "end": "2027-02-02T04:00:00Z", "support": "NONE"},
    ]
    verificar_solicitud(datos)
    assert sum(instante_utc(b["end"]) - instante_utc(b["start"]) for b in bloques) == 304
    bloques.reverse()
    with pytest.raises(ErrorContrato, match="desordenados"):
        verificar_solicitud(datos)


def test_T24_rechaza_desbordamiento_de_una_expresion_valida_por_campo():
    datos = solicitud()
    datos["requires"].append("bounds-v1")
    datos["model"]["bounds"].append({
        "ruleId": "gap", "measure": "OP_MINUTES", "constant": 2**61, "max": 0,
        "terms": [{"cellId": "A-mon", "choiceId": "permitted", "coefficient": 2**61}],
    })
    with pytest.raises(ErrorContrato, match="rango entero"):
        verificar_solicitud(datos)


def test_T32_celdas_fijas_no_aceptan_base_distinta_y_reparacion_exige_base():
    datos = solicitud("repair")
    celda = datos["model"]["cells"][0]
    celda["scope"] = "FIXED"
    with pytest.raises(ErrorContrato, match="única opción idéntica"):
        verificar_solicitud(datos)
    celda["scope"] = "EDIT"
    celda["baseline"] = None
    with pytest.raises(ErrorContrato, match="necesita la base"):
        verificar_solicitud(datos)
