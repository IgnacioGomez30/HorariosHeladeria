"""Genera los metadatos de versión PE que se ven en el Explorador."""

import argparse
from pathlib import Path
from re import fullmatch


def version_windows(version: str, ejecutable: str) -> str:
    coincidencia = fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if coincidencia is None:
        raise ValueError("La versión de distribución debe tener tres componentes numéricos.")
    numeros = tuple(map(int, coincidencia.groups())) + (0,)
    if any(n > 65535 for n in numeros):
        raise ValueError("Cada componente PE debe caber en un entero de 16 bits.")
    return f"""
VSVersionInfo(
    ffi=FixedFileInfo(
        filevers={numeros}, prodvers={numeros}, mask=0x3F, flags=0,
        OS=0x40004, fileType=1, subtype=0, date=(0, 0),
    ),
    kids=[
        StringFileInfo([StringTable('0c0a04b0', [
            StringStruct('CompanyName', 'Proyecto HorariosHeladeria'),
            StringStruct('FileDescription', {ejecutable!r}),
            StringStruct('FileVersion', {version!r}),
            StringStruct('ProductName', 'Horarios de la heladería'),
            StringStruct('ProductVersion', {version!r}),
        ])]),
        VarFileInfo([VarStruct('Translation', [3082, 1200])]),
    ],
)
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    parser.add_argument("ejecutable")
    parser.add_argument("destino", type=Path)
    parametros = parser.parse_args()
    parametros.destino.write_text(version_windows(parametros.version, parametros.ejecutable), encoding="utf-8")
