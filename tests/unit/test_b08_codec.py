"""ADR-004. Conformidad del artefacto empaquetado y rechazo antes del solver."""

from dataclasses import FrozenInstanceError
from importlib.resources import files
from io import BytesIO
import json
from pathlib import Path
import socket

from jsonschema import Draft202012Validator
import pytest

from heladeria.optimizador.contrato.codec import (
    MAX_BYTES, MAX_ELEMENTOS, MAX_PROFUNDIDAD, LectorLineas, a_objeto,
    codificar_cancelacion, codificar_respuesta, codificar_solicitud, escribir_linea,
    leer_cancelacion, leer_respuesta, leer_solicitud,
)
from heladeria.optimizador.contrato.errores import ErrorContrato


CONTRATOS = Path(__file__).parents[2] / "docs" / "contracts"
CANCELAR = {"schemaVersion": "1.0", "messageType": "CANCEL", "requestId": "demo-night"}


def solicitud():
    return json.loads((CONTRATOS / "generate.request.json").read_bytes())


def test_esquema_autocontenido_del_paquete_tiene_el_mismo_contenido_que_el_normativo(monkeypatch):
    def prohibido(*args, **kwargs):
        pytest.fail("La validación de mensajes intentó acceder a la red")

    monkeypatch.setattr(socket, "socket", prohibido)
    nombre = "optimizer-1.0.schema.json"
    datos = files("heladeria.optimizador.contrato").joinpath(nombre).read_bytes()
    assert datos == (CONTRATOS / nombre).read_bytes()
    esquema = json.loads(datos)
    Draft202012Validator.check_schema(esquema)
    validador = Draft202012Validator(esquema)
    for archivo in CONTRATOS.glob("*.json"):
        if archivo.name != nombre:
            validador.validate(json.loads(archivo.read_bytes()))
    validador.validate(CANCELAR)
    assert a_objeto(leer_cancelacion(codificar_cancelacion(CANCELAR))) == CANCELAR


@pytest.mark.parametrize("nombre", ("generate", "shortfall", "repair"))
@pytest.mark.parametrize("tipo,leer,codificar", [
    ("request", leer_solicitud, codificar_solicitud),
    ("response", leer_respuesta, codificar_respuesta),
])
def test_lectura_inmutable_y_reemision_compacta_sin_perdidas(nombre, tipo, leer, codificar):
    datos = (CONTRATOS / f"{nombre}.{tipo}.json").read_bytes()
    mensaje = leer(datos)
    compacto = codificar(mensaje)
    assert b"\n" not in compacto and b"\r" not in compacto
    assert compacto == codificar(json.loads(datos))
    assert leer(compacto) == mensaje and a_objeto(mensaje) == json.loads(datos)
    with pytest.raises(FrozenInstanceError):
        mensaje.requestId = "otro"


def test_tampoco_hay_referencias_mutables_anidadas():
    entrada = leer_solicitud(codificar_solicitud(solicitud()))
    separado = a_objeto(entrada)
    separado["model"]["cells"].clear()
    assert len(entrada.model.cells) == 2
    with pytest.raises(FrozenInstanceError):
        entrada.model.cells[0].choices[0].selection.blocks[0].end = "2030-01-01T00:00:00Z"
    with pytest.raises(TypeError):
        entrada.model.cells[0].choices[0] = None


@pytest.mark.parametrize("mutar", [
    lambda d: d.update(schemaVersion="1.1"),
    lambda d: d.update(messageType="RESPONSE"),
    lambda d: d["model"]["people"][0].update(name="PRIVADO"),
    lambda d: d["model"]["cells"][0].pop("baseline"),
    lambda d: d["model"]["cells"][0].update(day="2027-02-29"),
    lambda d: d["model"]["rest"][0]["arrivalDates"].update(start="2027-12-32"),
    lambda d: d["model"]["coverage"][0]["window"].update(start="2027-02-02T24:00:00Z"),
    lambda d: d["model"]["coverage"][0]["window"].update(end="2027-02-02T03:00:01Z"),
    lambda d: d["model"]["coverage"][0]["window"].update(start="2027-02-02T03:00:00+00:00"),
    lambda d: d.update(requestId="..\\ruta"),
    lambda d: d.update(requestId="id\n"),
    lambda d: d["options"].update(timeLimitMs=False),
    lambda d: d["options"].update(seed=2**63),
    lambda d: d["options"].update(seed=1.0),
])
def test_rechazo_estructural_simetrico(mutar):
    datos = solicitud()
    mutar(datos)
    with pytest.raises(ErrorContrato):
        codificar_solicitud(datos)
    with pytest.raises(ErrorContrato):
        leer_solicitud(json.dumps(datos).encode("utf-8"))


@pytest.mark.parametrize("entrada", [
    b'{"schemaVersion":"1.0","messageType":"CANCEL","requestId":"x","requestId":"y"}',
    b'{"schemaVersion":"1.0","messageType":"CANCEL","requestId":"x","requestI\\u0064":"y"}',
    b'{"id":NaN}', b'{"id":Infinity}', b'{"id":1e400}', b'{"id":-1.2}', b"\xff",
    b'{"requestId":"\\udfff"}', b"null", b"{}", b"{}{}", b'{"n":' + b"1" * 5000 + b"}",
])
def test_entrada_no_interpretable_no_se_normaliza(entrada):
    with pytest.raises(ErrorContrato):
        leer_cancelacion(entrada)


@pytest.mark.parametrize("entrada", [
    b"x" * (MAX_BYTES + 1),
    b"[" * (MAX_PROFUNDIDAD + 1) + b"]" * (MAX_PROFUNDIDAD + 1),
    b"[0" + b",0" * MAX_ELEMENTOS + b"]",
])
def test_limites_se_distinguen_de_error_de_esquema(entrada):
    with pytest.raises(ErrorContrato) as error:
        leer_solicitud(entrada)
    assert error.value.codigo == "RESOURCE_LIMIT"


class TuberiaCorta(BytesIO):
    def read(self, limite):
        return super().read(min(3, limite))

    def write(self, datos):
        return super().write(datos[:5])


@pytest.mark.parametrize("clase", [BytesIO, TuberiaCorta])
def test_encuadre_lf_sin_perdida_de_la_segunda_linea(clase):
    datos = codificar_solicitud(solicitud())
    cancelar = codificar_cancelacion(CANCELAR)
    salida = clase()
    escribir_linea(salida, datos)
    escribir_linea(salida, cancelar)
    assert salida.getvalue() == datos + b"\n" + cancelar + b"\n"
    lector = LectorLineas(clase(salida.getvalue()))
    assert lector.leer() == datos
    assert lector.leer() == cancelar
    assert lector.leer() is None


def test_tuberia_sin_fin_de_linea_con_crlf_o_con_desborde():
    for contenido in (b"{}", b"{}\r\n", b"x" * (MAX_BYTES + 1) + b"\n"):
        with pytest.raises(ErrorContrato):
            LectorLineas(BytesIO(contenido)).leer()
    with pytest.raises(ErrorContrato):
        escribir_linea(BytesIO(), b"{}\n{}")
