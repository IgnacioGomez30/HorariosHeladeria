"""Salida oficial de una proyección pública, sin capturas ni acceso al almacén."""

import os
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QMarginsF, QRect, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QImage, QImageWriter, QPageLayout, QPageSize,
    QPainter, QPdfWriter, QTextLayout, QTextOption,
)

from heladeria.aplicacion.archivos import SemanaPublica


_ANCHO = 1000
_DIAS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
_TINTA = "#162e46"
_VERDE = "#00655e"


@dataclass(frozen=True)
class _Fila:
    dia: str
    nombre: list[str]
    bloques: list[str]
    alto: int


def _fuente(tamano: int, negrita=False):
    fuente = QFont()
    fuente.setPixelSize(tamano)
    fuente.setBold(negrita)
    return fuente


def _lineas(texto, fuente, ancho):
    texto = " ".join(texto.split())
    caja = QTextLayout(texto, fuente)
    opcion = QTextOption()
    opcion.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    caja.setTextOption(opcion)
    caja.beginLayout()
    salida = []
    while (linea := caja.createLine()).isValid():
        linea.setLineWidth(ancho)
        # Los índices de Qt se expresan en UTF-16. Evitar perder letras tras un emoji.
        inicio = linea.textStart() * 2
        fin = inicio + linea.textLength() * 2
        salida.append(texto.encode("utf-16-le")[inicio:fin].decode("utf-16-le").strip())
    caja.endLayout()
    return salida


def _distribuir(semana, movil):
    fuente = _fuente(32 if movil else 21)
    paso = QFontMetrics(fuente).height() + 4
    filas = []
    for fila in semana.filas:
        nombre = _lineas(fila.persona, fuente, 386)
        bloques = [linea for bloque in fila.detalle for linea in _lineas(bloque, fuente, 394)]
        dia = f"{_DIAS[fila.dia.weekday()]} {fila.dia:%d}"
        filas.append(_Fila(dia, nombre, bloques, max(len(nombre), len(bloques), 1) * paso + 20))
    if not filas:
        raise ValueError("Se requieren casillas confirmadas para exportar.")
    return fuente, paso, filas


def _dibujar(p, semana, filas, fuente, paso, alto, pagina, cantidad, movil):
    def texto(x, y, cadena, tipografia, color=_TINTA):
        p.setFont(tipografia)
        p.setPen(QColor(color))
        p.drawText(x, y, cadena)

    p.fillRect(0, 0, _ANCHO, alto, QColor("white"))
    p.fillRect(0, 0, _ANCHO, 10, QColor(_VERDE))
    titulo = "Horario confirmado" + ("  ·  DEMOSTRACIÓN" if semana.modo == "DEMO" else "")
    texto(16, 64, titulo, _fuente(40 if movil else 36, True))
    fin = semana.lunes + timedelta(days=6)
    texto(16, 110, f"{semana.lunes:%d/%m/%Y}  al  {fin:%d/%m/%Y}   ·   Mendoza",
          _fuente(33 if movil else 29, True), _VERDE)
    pub = semana.publicacion
    texto(16, 151, f"Confirmado el {pub.fecha:%d/%m/%Y a las %H:%M}   ·   Página {pagina} de {cantidad}",
          _fuente(27 if movil else 22))
    referencia = f"Revisión {pub.revision}"
    tamano = 26 if movil else 20
    while QFontMetrics(_fuente(tamano)).horizontalAdvance(referencia) > 960 and tamano > 17:
        tamano -= 1
    texto(16, 189, referencia, _fuente(tamano))
    p.fillRect(0, 210, _ANCHO, 56, QColor(_TINTA))
    for x, nombre in ((16, "Día"), (178, "Persona"), (592, "Horario o estado")):
        texto(x, 248, nombre, _fuente(29 if movil else 23, True), "#ffffff")
    y = 266
    for fila in filas:
        fondo = "#edf5f4" if _DIAS.index(fila.dia[:3]) % 2 == 0 else "#ffffff"
        p.fillRect(0, y, _ANCHO, fila.alto - 1, QColor(fondo))
        p.fillRect(0, y + fila.alto - 1, _ANCHO, 1, QColor("#bdced3"))
        base = y + 10 + QFontMetrics(fuente).ascent()
        texto(16, base, fila.dia, _fuente(fuente.pixelSize() - 1, True), _VERDE)
        for x, lineas in ((178, fila.nombre), (592, fila.bloques)):
            for i, linea in enumerate(lineas):
                texto(x, base + i * paso, linea, fuente)
        y += fila.alto
    texto(16, alto - 53, "Día operativo  ·  +1 día indica la fecha siguiente.",
          _fuente(26 if movil else 19, True), _VERDE)
    texto(16, alto - 16, "Solo casillas confirmadas. Un día sin datos no implica franco.",
          _fuente(25 if movil else 19))


def imagen(semana: SemanaPublica) -> QImage:
    fuente, paso, filas = _distribuir(semana, True)
    alto = 366 + sum(f.alto for f in filas)
    if alto > 30000:
        raise ValueError("La semana excede el alto seguro de PNG. Elegí PDF paginado.")
    resultado = QImage(_ANCHO, alto, QImage.Format.Format_RGB32)
    if resultado.isNull():
        raise OSError("No hay memoria suficiente para la imagen.")
    pincel = QPainter(resultado)
    try:
        _dibujar(pincel, semana, filas, fuente, paso, alto, 1, 1, True)
    finally:
        pincel.end()
    return resultado


def _pdf(semana, destino):
    writer = QPdfWriter(str(destino))
    writer.setResolution(144)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter)
    writer.setTitle("Horario confirmado")
    writer.setCreator("Horarios Heladería")
    alto = writer.height() * _ANCHO // writer.width()
    fuente, paso, filas = _distribuir(semana, False)
    paginas = [[]]
    ocupado = 0
    for fila in filas:
        if fila.alto > alto - 366:
            raise ValueError("Una casilla es demasiado alta para una página de papel.")
        if ocupado + fila.alto > alto - 366:
            paginas.append([])
            ocupado = 0
        paginas[-1].append(fila)
        ocupado += fila.alto
    pincel = QPainter(writer)
    if not pincel.isActive():
        raise OSError("No se pudo abrir el PDF.")
    try:
        for indice, pagina in enumerate(paginas, 1):
            if indice > 1 and not writer.newPage():
                raise OSError("No se pudo agregar una página.")
            pincel.setWindow(QRect(0, 0, _ANCHO, alto))
            _dibujar(pincel, semana, pagina, fuente, paso, alto, indice, len(paginas), False)
    finally:
        cerrado = pincel.end()
    if not cerrado:
        raise OSError("No se pudo finalizar el PDF.")


def exportar(semana: SemanaPublica, destino: Path) -> Path:
    """Publicación sin reemplazo. Solo el archivo final se anuncia al operador."""
    if not isinstance(semana, SemanaPublica):
        raise ValueError("Elegí una revisión confirmada.")
    with TemporaryDirectory(prefix=".horario-", dir=destino.parent) as carpeta:
        temporal = Path(carpeta) / "horario"
        temporal.touch(mode=0o600, exist_ok=False)
        if destino.suffix.lower() == ".pdf":
            _pdf(semana, temporal)
            with temporal.open("rb") as archivo:
                archivo.seek(-16, os.SEEK_END)
                if b"%%EOF" not in archivo.read():
                    raise OSError("El PDF quedó incompleto.")
        elif destino.suffix.lower() == ".png":
            escritor = QImageWriter(str(temporal), b"png")
            if not escritor.write(imagen(semana)):
                raise OSError("No se pudo guardar la imagen PNG.")
            del escritor
        else:
            raise ValueError("Elegí un nombre con extensión PDF o PNG.")
        with temporal.open("r+b") as archivo:
            os.fsync(archivo.fileno())
        if os.name == "nt":
            os.rename(temporal, destino)
        else:
            os.link(temporal, destino)
    return destino
