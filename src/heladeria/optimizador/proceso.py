"""Adaptador local sustituible. El llamador ejecuta la espera fuera de la interfaz."""

from __future__ import annotations

import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from typing import Protocol

from .contrato.codec import (
    LectorLineas, Solicitud, a_objeto, codificar_cancelacion, codificar_respuesta, escribir_linea,
    leer_respuesta, leer_solicitud,
)
from .contrato.errores import ErrorContrato
from .contrato.solicitud import verificar_solicitud


class Motor(Protocol):
    def resolver(self, solicitud: bytes, cancelacion: Event) -> bytes: ...


def respuesta_terminal(
    solicitud: Solicitud, digest: str, estado: str, motivo: str, codigo: str,
    evidencia: str, inicio: float,
) -> bytes:
    """Resultado del adaptador cuando el proceso no entrega evidencia utilizable."""
    return codificar_respuesta({
        "schemaVersion": "1.0",
        "messageType": "RESPONSE",
        "requestId": solicitud.requestId,
        "snapshotToken": solicitud.snapshotToken,
        "inputSha256": digest,
        "engineVersion": "adaptador-proceso-1.0",
        "capabilities": [],
        "solverVersion": "no-ejecutado",
        "status": estado,
        "stopReason": motivo,
        "proposals": [],
        "conditionalPlans": [],
        "diagnostics": [{"code": codigo, "ruleIds": [], "cellIds": [], "evidence": evidencia}],
        "searchMetadata": {
            "elapsedMs": max(0, int((monotonic() - inicio) * 1000)),
            "seed": solicitud.options.seed,
            "threads": solicitud.options.threads,
        },
    })


def _comando_local() -> tuple[str, ...]:
    ejecutable = Path(sys.executable).absolute()
    if getattr(sys, "frozen", False):
        return (str(ejecutable.parent / "motor" / "HorariosHeladeriaWorker.exe"),)
    return (str(ejecutable), "-I", "-m", "heladeria.optimizador.worker")


def _entorno_local() -> dict[str, str]:
    variables = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR")
    entorno = {clave: os.environ[clave] for clave in variables if clave in os.environ}
    if getattr(sys, "frozen", False):
        entorno["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return entorno


def _enviar(proceso, datos: bytes, cancelar: Event, terminado: Event, solicitud: Solicitud) -> None:
    try:
        escribir_linea(proceso.stdin, datos)
        while not terminado.is_set():
            if cancelar.wait(0.02):
                mensaje = codificar_cancelacion({
                    "schemaVersion": "1.0", "messageType": "CANCEL",
                    "requestId": solicitud.requestId,
                })
                escribir_linea(proceso.stdin, mensaje)
                return
    except (OSError, ErrorContrato):
        # El receptor observa el cierre, el estado del proceso o el vencimiento.
        return


def _recibir(proceso, resultados: Queue[bytes | None]) -> None:
    try:
        lector = LectorLineas(proceso.stdout)
        datos = lector.leer()
        if datos is not None and lector.leer() is None:
            resultados.put(datos)
            return
    except (OSError, ErrorContrato):
        pass
    resultados.put(None)


class MotorProceso:
    """Un ejecutable conocido y una búsqueda por invocación."""

    # El margen de transporte cubre la carga del intérprete y la salida del proceso.
    margen_transporte = 5.0
    gracia_cancelacion = 0.5

    def _comando(self) -> tuple[str, ...]:
        return _comando_local()

    def resolver(self, solicitud: bytes, cancelacion: Event) -> bytes:
        inicio = monotonic()
        mensaje = leer_solicitud(solicitud)
        digest = sha256(solicitud).hexdigest()
        if b"\r" in solicitud or b"\n" in solicitud:
            raise ErrorContrato("INVALID_JSON", "El proceso requiere una solicitud compacta.")

        def cancelado() -> bytes:
            return respuesta_terminal(mensaje, digest, "CANCELLED", "CANCEL", "CANCELLED",
                                      "CANCEL", inicio)

        if cancelacion.is_set():
            return cancelado()
        try:
            verificar_solicitud(a_objeto(mensaje))
        except ErrorContrato as error:
            return respuesta_terminal(mensaje, digest, "INVALID_INPUT", "INVALID_INPUT",
                                      error.codigo, "INPUT", inicio)
        if cancelacion.is_set():
            return cancelado()
        resultado: bytes | None = None
        limite = inicio + mensaje.options.timeLimitMs / 1000 + self.margen_transporte
        vencido = False
        try:
            with TemporaryDirectory(prefix="horarios-motor-") as carpeta:
                resultado, vencido = self._ejecutar(solicitud, mensaje, cancelacion, carpeta, limite)
        except (OSError, RuntimeError):
            # Ejecutable, temporales o recursos de hilos no disponibles.
            pass
        if cancelacion.is_set():
            return cancelado()
        if vencido:
            return respuesta_terminal(mensaje, digest, "UNKNOWN", "TIME_LIMIT", "TIME_LIMIT",
                                      "SEARCH_LIMIT", inicio)
        if resultado is not None:
            try:
                respuesta = leer_respuesta(resultado)
                if cancelacion.is_set():
                    return cancelado()
                if (respuesta.requestId == mensaje.requestId
                        and respuesta.snapshotToken == mensaje.snapshotToken
                        and respuesta.inputSha256 == digest):
                    return resultado
            except ErrorContrato:
                pass
        return respuesta_terminal(mensaje, digest, "ENGINE_ERROR", "ENGINE_ERROR", "ENGINE_ERROR",
                                  "INTERNAL", inicio)

    def _ejecutar(
        self, datos: bytes, mensaje: Solicitud, cancelar: Event, carpeta: str, limite: float,
    ) -> tuple[bytes | None, bool]:
        proceso = subprocess.Popen(
            self._comando(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0, cwd=carpeta, env=_entorno_local(),
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        resultados: Queue[bytes | None] = Queue(maxsize=1)
        terminado = Event()
        emisora = Thread(target=_enviar, args=(proceso, datos, cancelar, terminado, mensaje), daemon=True)
        receptora = Thread(target=_recibir, args=(proceso, resultados), daemon=True)
        cancelar_hasta = None
        respuesta = None
        try:
            emisora.start()
            receptora.start()
            while True:
                ahora = monotonic()
                if cancelar.is_set() and cancelar_hasta is None:
                    cancelar_hasta = ahora + self.gracia_cancelacion
                plazo = cancelar_hasta if cancelar_hasta is not None else limite
                restante = plazo - ahora
                if restante <= 0:
                    return None, cancelar_hasta is None
                if respuesta is None:
                    try:
                        respuesta = resultados.get(timeout=min(restante, 0.02))
                    except Empty:
                        continue
                    if respuesta is None:
                        # Salida inválida, repetida o truncada. Ya no hay una
                        # respuesta admisible aunque el hijo quede bloqueado.
                        return None, False
                try:
                    estado = proceso.wait(timeout=min(restante, 0.02))
                except subprocess.TimeoutExpired:
                    continue
                return respuesta if estado == 0 else None, False
        finally:
            terminado.set()
            if proceso.poll() is None:
                proceso.kill()
            proceso.wait()
            for hilo in (emisora, receptora):
                if hilo.ident is not None:
                    hilo.join(timeout=1)
            proceso.stdin.close()
            proceso.stdout.close()
