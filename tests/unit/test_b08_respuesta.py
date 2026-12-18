"""T16, T24 y T32. El motor es un productor de datos sin autoridad de publicación."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from heladeria.optimizador.contrato.errores import ErrorContrato
from heladeria.optimizador.contrato.respuesta import verificar_respuesta


def vector(nombre):
    base = Path(__file__).parents[2] / "docs" / "contracts"
    return tuple((base / f"{nombre}.{tipo}.json").read_bytes() for tipo in ("request", "response"))


def volcar(obj):
    return json.dumps(obj).encode()


@pytest.mark.parametrize("nombre", ("generate", "shortfall", "repair"))
def test_vectores_contractuales(nombre):
    entrada, salida = vector(nombre)
    assert verificar_respuesta(entrada, salida).requestId == json.loads(entrada)["requestId"]
    with pytest.raises(ErrorContrato):
        verificar_respuesta(entrada + b" ", salida)


@pytest.mark.parametrize("cambio", [
    lambda r: r.update(requestId="otro"),
    lambda r: r.update(snapshotToken="otra-revision"),
    lambda r: r.update(capabilities=[]),
    lambda r: r.update(status="OPTIMAL", stopReason="COMPLETED"),
    lambda r: r.update(status="INFEASIBLE", proposals=[]),
    lambda r: r.update(status="UNKNOWN"),
    lambda r: r["searchMetadata"].update(seed=2),
    lambda r: r["proposals"][0]["assignments"].pop(),
    lambda r: r["proposals"][0]["assignments"].__setitem__(1,r["proposals"][0]["assignments"][0]),
    lambda r: r["proposals"][0]["assignments"][0].update(choiceId="inventada"),
    lambda r: r["proposals"][0]["assignments"][1]["selection"]["blocks"][0].update(end="2027-02-03T00:01:00Z"),
    lambda r: r["proposals"][0]["metrics"][2].update(value=1),
    lambda r: r["proposals"][0]["metrics"][3].update(unit="EVENTS"),
    lambda r: r["proposals"][0]["metrics"].pop(),
    lambda r: r["proposals"][0]["changes"].pop(),
    lambda r: r["proposals"][0].update(pendingSupportCells=["A-tue"]),
    lambda r: r["proposals"][0].update(levels=[dict(level="CHANGED_PEOPLE",incumbent=2,proven=True,lowerBound=1)]),
])
def test_rechaza_mutaciones_de_motor(cambio):
    entrada, salida = vector("repair")
    respuesta = json.loads(salida)
    cambio(respuesta)
    with pytest.raises(ErrorContrato):
        verificar_respuesta(entrada, volcar(respuesta))


def test_no_es_diversidad_cambiar_el_id():
    solicitud, respuesta = map(json.loads, vector("generate"))
    solicitud["requires"].append("diversity-v1")
    solicitud["options"].update(maxProposals=2, profiles=["BALANCED", "LESS_OWNER"])
    respuesta["capabilities"].append("diversity-v1")
    otra = deepcopy(respuesta["proposals"][0])
    otra.update(id="otra",profile="LESS_OWNER")
    respuesta["proposals"].append(otra)
    entrada = volcar(solicitud)
    respuesta["inputSha256"] = sha256(entrada).hexdigest()
    with pytest.raises(ErrorContrato):
        verificar_respuesta(entrada, volcar(respuesta))


@pytest.mark.parametrize("campo", ["rest","coverage"])
def test_recalcula_obligaciones_aun_con_digest_correcto(campo):
    solicitud, respuesta = map(json.loads, vector("generate"))
    if campo == "rest":
        solicitud["model"]["rest"][0]["minMinutes"] = 1021
    else:
        solicitud["model"]["coverage"][0].update(minTotal=2,idealTotal=2)
    entrada = volcar(solicitud)
    respuesta["inputSha256"] = sha256(entrada).hexdigest()
    with pytest.raises(ErrorContrato):
        verificar_respuesta(entrada, volcar(respuesta))
