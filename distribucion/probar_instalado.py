"""Ensayo de los ejecutables instalados en Windows, con datos sintéticos."""

import argparse
import ctypes
from ctypes import wintypes
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from zipfile import ZipFile

from heladeria.infraestructura.esquema import MIGRACIONES


def entorno_aislado() -> dict[str, str]:
    ambiente = {
        nombre: valor for nombre, valor in os.environ.items()
        if not nombre.startswith(("PYTHON", "UV_", "QT_")) and nombre != "VIRTUAL_ENV"
    }
    ambiente["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    return ambiente


def revisar_base(datos: Path, esperada: str, version_requerida: int) -> None:
    ruta = datos / "demo" / "schedule.sqlite"
    with closing(sqlite3.connect(f"{ruta.as_uri()}?mode=ro", uri=True)) as con:
        version, = con.execute("PRAGMA user_version").fetchone()
        assert version == version_requerida, (version, version_requerida)
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert con.execute("SELECT mode, schedule_head_id FROM app_state").fetchone() == ("DEMO", esperada)
        assert con.execute("""
            SELECT b.end_min - b.start_min
            FROM revision_cell r JOIN work_block b ON r.assignment_id = b.assignment_id
            WHERE r.revision_id = ?
        """, (esperada,)).fetchall() == [(360,)]


def ventana_aplicacion(pid: int) -> int | None:
    user32 = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    resultados = []

    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.EnumWindows.argtypes = (callback, wintypes.LPARAM)

    @callback
    def registrar(ventana, _parametro):
        identidad = wintypes.DWORD()
        user32.GetWindowThreadProcessId(ventana, ctypes.byref(identidad))
        if identidad.value != pid or not user32.IsWindowVisible(ventana):
            return True
        texto = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(ventana, texto, len(texto))
        if "Horarios de la heladería" in texto.value:
            resultados.append(ventana)
        return True

    user32.EnumWindows(registrar, 0)
    return resultados[0] if resultados else None


def arrancar(aplicacion: Path, datos: Path) -> float:
    inicio = time.monotonic()
    with subprocess.Popen([aplicacion, "--demo", "--datos", datos], env=entorno_aislado(),
                          cwd=datos, stdin=subprocess.DEVNULL) as proceso:
        try:
            while time.monotonic() - inicio < 35:
                codigo = proceso.poll()
                if codigo is not None:
                    raise RuntimeError(f"La aplicación salió sin mostrar la semana. Código {codigo}.")
                ventana = ventana_aplicacion(proceso.pid)
                if ventana is not None:
                    milisegundos = (time.monotonic() - inicio) * 1000
                    user32 = ctypes.windll.user32
                    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
                    if not user32.PostMessageW(ventana, 0x0010, 0, 0):
                        raise OSError("No se pudo cerrar la ventana del ensayo.")
                    assert proceso.wait(timeout=12) == 0
                    return milisegundos
                time.sleep(0.1)
            raise TimeoutError("La aplicación no abrió la ventana de Horarios en 35 segundos.")
        finally:
            if proceso.poll() is None:
                proceso.kill()


def probar_motor(motor: Path, fuente: Path, datos: Path) -> None:
    solicitud = json.loads(fuente.read_text(encoding="utf-8"))
    entrada = json.dumps(solicitud, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    inicio = time.monotonic()
    resultado = subprocess.run(
        [motor], input=entrada + b"\n", capture_output=True, check=True, timeout=30,
        cwd=datos, env=entorno_aislado(), creationflags=subprocess.CREATE_NO_WINDOW,
    )
    [mensaje] = resultado.stdout.splitlines()
    respuesta = json.loads(mensaje)
    assert respuesta["status"] in ("FEASIBLE", "OPTIMAL"), respuesta
    assert respuesta["schemaVersion"] == solicitud["schemaVersion"]
    assert respuesta["requestId"] == solicitud["requestId"]
    assert respuesta["snapshotToken"] == solicitud["snapshotToken"]
    assert respuesta["inputSha256"] == hashlib.sha256(entrada).hexdigest()
    assert respuesta["solverVersion"] and respuesta["solverVersion"] != "synthetic"
    [propuesta] = respuesta["proposals"]
    elecciones = {a["cellId"]: a["selection"] for a in propuesta["assignments"]}
    esperadas = {c["id"]: c["choices"][0]["selection"] for c in solicitud["model"]["cells"]}
    assert elecciones == esperadas, elecciones
    print(f"Motor instalado {respuesta['solverVersion']} {respuesta['status']}, "
          f"{len(elecciones)} jornadas nocturnas de 360 min, {(time.monotonic() - inicio) * 1000:.0f} ms.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("instalacion", type=Path)
    parser.add_argument("datos", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--actual", action="store_true")
    argumentos = parser.parse_args()
    instalacion = argumentos.instalacion.resolve()
    datos = argumentos.datos.resolve()
    app = instalacion / "HorariosHeladeria.exe"
    esquema = len(MIGRACIONES) if argumentos.actual else 3
    print(f"Arranque Qt instalado en {arrancar(app, datos):.0f} ms.")
    revisar_base(datos, argumentos.revision, esquema)
    if argumentos.actual:
        [copia] = (datos / "demo" / "respaldos").glob("pre-migracion-v3-*.hhbackup")
        with ZipFile(copia) as paquete:
            manifiesto = json.loads(paquete.read("manifest.json"))
            assert manifiesto["schemaVersion"] == 3
            assert manifiesto["scheduleHeadId"] == argumentos.revision
            assert manifiesto["sha256"] == hashlib.sha256(paquete.read("schedule.sqlite")).hexdigest()
        print(f"Migración v3 a v{esquema} completada con copia previa verificada.")
        motor = instalacion / "motor" / "HorariosHeladeriaWorker.exe"
        fuente = Path(__file__).resolve().parent.parent / "docs" / "contracts" / "generate.request.json"
        probar_motor(motor, fuente, datos)
        fuente_contraria = fuente.with_name("shortfall.request.json")
        respuesta = json.loads(fuente_contraria.read_text(encoding="utf-8"))
        entrada = json.dumps(respuesta, separators=(",", ":")).encode()
        resultado = subprocess.run(
            [motor], input=entrada + b"\n", capture_output=True, check=True, timeout=30,
            cwd=datos, env=entorno_aislado(), creationflags=subprocess.CREATE_NO_WINDOW,
        )
        comprobacion = json.loads(resultado.stdout)
        assert comprobacion["status"] == "INFEASIBLE", comprobacion
        assert not comprobacion["proposals"]
        print("El motor instalado demuestra inviabilidad para el vector de cobertura insuficiente.")

        reparacion = json.loads(fuente.with_name("repair.request.json").read_text(encoding="utf-8"))
        entrada = json.dumps(reparacion, separators=(",", ":")).encode()
        salida = subprocess.run(
            [motor], input=entrada + b"\n", capture_output=True, check=True, timeout=30,
            cwd=datos, env=entorno_aislado(), creationflags=subprocess.CREATE_NO_WINDOW,
        )
        reparada = json.loads(salida.stdout)
        assert reparada["status"] == "OPTIMAL", reparada
        [propuesta] = reparada["proposals"]
        metricas = {m["id"]: m["value"] for m in propuesta["metrics"]}
        assert [metricas[k] for k in ("CHANGED_PEOPLE", "CHANGED_CELLS", "CHANGED_MINUTES")] == [2, 2, 420]
        print("El motor instalado demuestra la reparación mínima de dos personas, dos celdas y 420 minutos.")

        apartado = motor.with_suffix(".apartado")
        motor.rename(apartado)
        try:
            print(f"Arranque manual con el motor retirado en {arrancar(app, datos):.0f} ms.")
            revisar_base(datos, argumentos.revision, esquema)
        finally:
            apartado.rename(motor)


if __name__ == "__main__":
    main()
