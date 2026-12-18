"""Un trabajo JSON por proceso hijo. La planificación se comunica por tuberías."""

from hashlib import sha256
import sys
from threading import Event, Thread
from time import monotonic
from typing import BinaryIO

from heladeria.optimizador.contrato.codec import (
    LectorLineas, a_objeto, codificar_respuesta, escribir_linea, leer_cancelacion, leer_solicitud,
)
from heladeria.optimizador.contrato.errores import ErrorContrato
from heladeria.optimizador.proceso import respuesta_terminal


def _escuchar_cancelacion(lector: LectorLineas, request_id: str, cancelado: Event) -> None:
    try:
        while (datos := lector.leer()) is not None:
            if leer_cancelacion(datos).requestId == request_id:
                cancelado.set()
                return
    except (ErrorContrato, OSError):
        cancelado.set()


def servir(entrada: BinaryIO, salida: BinaryIO) -> int:
    lector = LectorLineas(entrada)
    inicio = monotonic()
    try:
        datos = lector.leer()
        if datos is None:
            return 2
        solicitud = leer_solicitud(datos)
    except (ErrorContrato, OSError):
        return 2

    digest = sha256(datos).hexdigest()
    cancelado = Event()
    Thread(target=_escuchar_cancelacion, args=(lector, solicitud.requestId, cancelado),
           daemon=True).start()
    try:
        from heladeria.optimizador.motor import resolver

        resultado = codificar_respuesta(resolver(a_objeto(solicitud), digest, cancelado))
    except Exception:
        resultado = respuesta_terminal(solicitud, digest, "ENGINE_ERROR", "ENGINE_ERROR",
                                       "ENGINE_ERROR", "INTERNAL", inicio)
    try:
        escribir_linea(salida, resultado)
    except (ErrorContrato, OSError):
        return 2
    return 0


def main() -> int:
    # El lector de cancelación queda en una tubería sin el bloqueo de BufferedReader.
    return servir(sys.stdin.buffer.raw, sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())
