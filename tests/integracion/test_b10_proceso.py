"""T16, T20, T24 y T32. Proceso real y dobles sobre los mismos bytes de contrato."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from threading import Event
from time import monotonic, sleep

import pytest

from heladeria.optimizador.contrato.codec import (
    codificar_cancelacion, codificar_respuesta, codificar_solicitud, leer_solicitud,
)
from heladeria.optimizador.contrato.errores import ErrorContrato
from heladeria.optimizador.contrato.respuesta import verificar_respuesta
from heladeria.optimizador.proceso import Motor, MotorProceso
from heladeria.optimizador.worker import servir

CONTRATOS = Path(__file__).parents[2] / "docs" / "contracts"


def entrada(nombre="generate", limite=10_000):
    modelo = json.loads((CONTRATOS / f"{nombre}.request.json").read_bytes())
    modelo["options"]["timeLimitMs"] = limite
    return codificar_solicitud(modelo)


def _resultado(motor: Motor, solicitud: bytes, cancelacion=None):
    respuesta = motor.resolver(solicitud, cancelacion or Event())
    return verificar_respuesta(solicitud, respuesta)


def respuesta_valida(datos):
    resultado = json.loads((CONTRATOS / "generate.response.json").read_bytes())
    resultado["inputSha256"] = sha256(datos).hexdigest()
    return resultado


class Doble:
    def __init__(self, alterar=False):
        self.alterar = alterar

    def resolver(self, solicitud: bytes, cancelacion: Event) -> bytes:
        resultado = respuesta_valida(solicitud)
        if self.alterar:
            resultado["proposals"][0]["assignments"][0]["selection"]["blocks"][0]["end"] = (
                "2027-02-02T03:59:00Z"
            )
        return codificar_respuesta(resultado)


def test_sustituir_por_doble_sin_conexion_ni_modelo_cp():
    datos = entrada()
    resultado = _resultado(Doble(), datos)
    assert resultado.status == "FEASIBLE" and resultado.stopReason == "TIME_LIMIT"
    assert resultado.proposals[0].assignments[0].selection.blocks[0].end == "2027-02-02T04:00:00Z"
    with pytest.raises(ErrorContrato):
        _resultado(Doble(alterar=True), datos)


@pytest.mark.parametrize("caso,estado", [
    ("generate", "OPTIMAL"), ("repair", "OPTIMAL"), ("shortfall", "INFEASIBLE"),
])
def test_motor_real_en_otro_proceso_aislado(caso, estado):
    datos = entrada(caso)
    resultado = _resultado(MotorProceso(), datos)
    assert resultado.status == estado
    assert resultado.inputSha256 == sha256(datos).hexdigest()
    assert resultado.stopReason == "COMPLETED"


def test_entrada_incompleta_no_se_envia_al_ejecutable(monkeypatch):
    motor = MotorProceso()
    monkeypatch.setattr(motor, "_comando", lambda: pytest.fail("No debe inicializar el proceso"))
    datos = json.loads(entrada())
    datos["model"]["boundaryComplete"] = False
    resultado = _resultado(motor, codificar_solicitud(datos))
    assert resultado.status == "INVALID_INPUT"
    assert resultado.diagnostics[0].code == "INCOMPLETE_CONTEXT"


def test_rechaza_solicitud_multilinea_y_no_hay_lectura_ejecutable():
    with pytest.raises(ErrorContrato):
        MotorProceso().resolver((CONTRATOS / "generate.request.json").read_bytes(), Event())
    salida = BytesIO()
    assert servir(BytesIO(b"{}\n"), salida) == 2
    assert salida.getvalue() == b""


def test_fallo_de_arranque_preserva_el_intento_y_permite_reintentar(monkeypatch, tmp_path):
    motor = MotorProceso()
    datos = entrada()
    with monkeypatch.context() as parche:
        parche.setattr(motor, "_comando", lambda: (str(tmp_path / "ausente.exe"),))
        resultado = _resultado(motor, datos)
        assert resultado.status == "ENGINE_ERROR" and not resultado.proposals
    assert _resultado(motor, datos).status == "OPTIMAL"


def test_cancelar_antes_de_arrancar_es_inocuo(monkeypatch):
    motor = MotorProceso()
    monkeypatch.setattr(motor, "_comando", lambda: pytest.fail("Solicitud ya cancelada"))
    marca = Event()
    marca.set()
    marca.set()
    resultado = _resultado(motor, entrada(), marca)
    assert resultado.status == "CANCELLED" and not resultado.proposals


class HijoControlado(MotorProceso):
    """El código de proceso sólo proviene de las constantes de esta prueba."""

    def __init__(self, codigo, *argumentos):
        self.codigo = codigo
        self.argumentos = tuple(map(str, argumentos))

    def _comando(self):
        return (sys.executable, "-I", "-c", "import sys, os, time, pathlib, json\n" + self.codigo,
                *self.argumentos)


@pytest.mark.parametrize("accion", [
    "os._exit(41)",
    "print('texto sin protocolo')",
    "print('{}'); print('{}')",
    "sys.stdout.buffer.write(b'[]')",
    "sys.stdout.buffer.write(b'x' * (4 * 1024 * 1024 + 1))",
    "sys.stdout.buffer.write(b'{}\\n{}\\n'); sys.stdout.flush(); time.sleep(5)",
])
def test_caida_salida_invalida_o_duplicada_no_es_timeout_ni_inviabilidad(accion):
    motor = HijoControlado(accion)
    motor.margen_transporte = 2
    resultado = _resultado(motor, entrada(limite=100))
    assert resultado.status == "ENGINE_ERROR" and resultado.stopReason == "ENGINE_ERROR"
    assert resultado.proposals == resultado.conditionalPlans == ()


def test_presupuesto_agotado_no_demuestra_inviabilidad():
    motor = HijoControlado("time.sleep(30)")
    motor.margen_transporte = 0
    resultado = _resultado(motor, entrada(limite=100))
    assert resultado.status == "UNKNOWN" and resultado.stopReason == "TIME_LIMIT"
    assert not resultado.proposals


@pytest.mark.parametrize("ignorar", (True, False))
def test_cancelar_en_ejecucion_tiene_gracia_acotada_y_descarta_exito_tardio(ignorar, tmp_path):
    listo = tmp_path / "listo"
    marca = tmp_path / "recibido"
    datos = entrada()
    tardia = codificar_respuesta(respuesta_valida(datos))
    codigo = """
pedido = json.loads(sys.stdin.buffer.readline())
pathlib.Path(sys.argv[1]).touch()
mensaje = sys.stdin.buffer.readline()
assert json.loads(mensaje) == dict(schemaVersion='1.0', requestId=pedido['requestId'], messageType='CANCEL')
pathlib.Path(sys.argv[2]).touch()
"""
    codigo += ("time.sleep(30)" if ignorar else f"sys.stdout.buffer.write({tardia!r} + b'\\n')")
    motor = HijoControlado(codigo, listo, marca)
    cancelacion = Event()
    with ThreadPoolExecutor(1) as pool:
        busqueda = pool.submit(_resultado, motor, datos, cancelacion)
        try:
            plazo = monotonic() + 5
            while not listo.exists() and monotonic() < plazo:
                sleep(0.01)
            assert listo.exists()
        finally:
            cancelacion.set()
        cancelacion.set()
        resultado = busqueda.result(timeout=4)
    assert marca.exists()
    assert resultado.status == "CANCELLED"
    assert not resultado.proposals


def test_worker_escucha_cancelacion_del_intento_mientras_resuelve(monkeypatch):
    from heladeria.optimizador import motor

    datos = entrada()
    mensaje = codificar_cancelacion(dict(
        schemaVersion="1.0", messageType="CANCEL", requestId=leer_solicitud(datos).requestId,
    ))
    confirmado = Event()
    real = motor.resolver

    def con_barrera(objeto, digest, cancelar):
        if cancelar.wait(2):
            confirmado.set()
        return real(objeto, digest, cancelar)

    monkeypatch.setattr(motor, "resolver", con_barrera)
    salida = BytesIO()
    assert servir(BytesIO(datos + b"\n" + mensaje + b"\n"), salida) == 0
    assert confirmado.is_set()
    assert verificar_respuesta(datos, salida.getvalue().rstrip(b"\n")).status == "CANCELLED"


def test_worker_contiene_excepcion_sin_exponer_informacion(monkeypatch, capsys):
    from heladeria.optimizador import motor

    def fallo(*args):
        raise RuntimeError("PRIVADO")

    monkeypatch.setattr(motor, "resolver", fallo)
    salida = BytesIO()
    datos = entrada()
    assert servir(BytesIO(datos + b"\n"), salida) == 0
    assert verificar_respuesta(datos, salida.getvalue().rstrip(b"\n")).status == "ENGINE_ERROR"
    assert b"PRIVADO" not in salida.getvalue() and "PRIVADO" not in repr(capsys.readouterr())
