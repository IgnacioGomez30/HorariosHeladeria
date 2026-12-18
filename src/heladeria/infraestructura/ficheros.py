"""Límites de entrada y publicación local sin truncar archivos existentes."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def _objeto(pares):
    objeto = dict(pares)
    if len(objeto) != len(pares):
        raise ValueError("Hay una clave JSON duplicada.")
    return objeto


def _rechazar(_):
    raise ValueError("Se requieren valores JSON finitos y números enteros.")


def leer_json(datos: bytes, limite: int) -> dict:
    if len(datos) > limite:
        raise ValueError("El archivo supera el límite de tamaño admitido.")
    texto = datos.decode("utf-8")
    profundidad = 0
    cadena = escape = False
    for c in texto:
        if escape:
            escape = False
        elif c == '"':
            cadena = not cadena
        elif cadena:
            escape = c == "\\"
        elif c in "[{":
            profundidad += 1
            if profundidad > 40:
                raise ValueError("El documento tiene demasiados niveles.")
        elif c in "]}":
            profundidad -= 1
    objeto = json.loads(texto, object_pairs_hook=_objeto, parse_constant=_rechazar,
                        parse_float=_rechazar)
    if not isinstance(objeto, dict):
        raise ValueError("Se esperaba un objeto JSON.")
    # Rechaza sustitutos Unicode aislados antes de llegar a SQLite o a Qt.
    json.dumps(objeto, ensure_ascii=False).encode()
    return objeto


def cargar(ruta: Path, limite: int) -> dict:
    if not ruta.is_file():
        raise ValueError("Elegí un archivo local y regular.")
    with ruta.open("rb") as entrada:
        return leer_json(entrada.read(limite + 1), limite)


def sincronizar(carpeta: Path) -> None:
    if hasattr(os, "O_DIRECTORY"):
        descriptor = os.open(carpeta, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


@contextmanager
def publicar(destino: Path, *, reemplazar: bool = False) -> Iterator[Path]:
    """La opción de reemplazo se reserva para metadatos internos del servicio."""
    with TemporaryDirectory(dir=destino.parent, prefix=".horarios-") as carpeta:
        temporal = Path(carpeta) / "resultado"
        temporal.touch(mode=0o600, exist_ok=False)
        yield temporal
        if not temporal.stat().st_size:
            raise OSError("El archivo generado está vacío.")
        with temporal.open("r+b") as fichero:
            os.fsync(fichero.fileno())
        if reemplazar or os.name == "nt":
            # En Windows rename, a diferencia de replace, falla si el destino existe.
            (os.replace if reemplazar else os.rename)(temporal, destino)
        else:
            os.link(temporal, destino)
        sincronizar(destino.parent)
