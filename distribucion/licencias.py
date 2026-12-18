"""Reúne las licencias incluidas en los wheels distribuidos."""

from importlib.metadata import distributions
from pathlib import Path
import shutil
import sys


def copiar_licencias(destino: Path) -> None:
    desarrollo = {"pytest", "pygments", "pluggy", "iniconfig"}
    for paquete in distributions():
        nombre = paquete.metadata["Name"]
        if nombre.casefold() in desarrollo:
            continue
        for ruta in paquete.files or ():
            if ruta.is_absolute() or ".." in ruta.parts:
                continue
            if any(p.casefold() == "licenses" for p in ruta.parts) or ruta.name.upper().startswith(
                ("LICENSE", "LICENCE", "COPYING", "NOTICE")
            ):
                origen = Path(paquete.locate_file(ruta))
                if origen.is_file():
                    sin_metadatos = [p for p in ruta.parts if not p.endswith(".dist-info")]
                    archivo = destino.joinpath(nombre, *sin_metadatos)
                    archivo.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(origen, archivo)


if __name__ == "__main__":
    copiar_licencias(Path(sys.argv[1]))
