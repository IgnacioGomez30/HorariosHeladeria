"""Validación de archivos no confiables y restauración transaccional por SQLite."""

import hashlib
import json
import shutil
import sqlite3
import stat
import time
import zlib
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from heladeria.dominio.personas import catalogo_personal

from .asignaciones import asignacion_por_id
from .esquema import MIGRACIONES, ErrorBase, Modo, verificar_base
from .ficheros import cargar, leer_json, publicar, sincronizar
from .horarios import HorariosSQLite, _leer_edicion
from .repositorios import personas_en_revision, reglas_de_persona
from .respaldo import _estado, _lectura


LIMITE_BASE = 256 * 1024**2
LIMITE_MANIFIESTO = 16 * 1024
MARCA = "restauracion-pendiente.json"


def _catalogo(con):
    return list(con.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
    ))


def _comprobar_catalogo(con, version):
    if type(version) is not int or not 1 <= version <= len(MIGRACIONES):
        raise ValueError("La versión del esquema no está soportada.")
    with closing(sqlite3.connect(":memory:")) as modelo:
        for migrar in MIGRACIONES[:version]:
            migrar(modelo)
        if _catalogo(con) != _catalogo(modelo):
            raise ValueError("El catálogo SQLite difiere del esquema conocido.")


def huella(con: sqlite3.Connection) -> str:
    """Orden total por valores, independiente de rowid, VACUUM y páginas libres."""
    digest = hashlib.sha256()
    for tipo, nombre, _, _ in _catalogo(con):
        if tipo != "table":
            continue
        digest.update(nombre.encode())
        tabla = '"' + nombre.replace('"', '""') + '"'
        columnas = con.execute(f"SELECT * FROM {tabla} LIMIT 0").description
        orden = ",".join(str(i + 1) for i in range(len(columnas)))
        for fila in con.execute(f"SELECT * FROM {tabla} ORDER BY {orden}"):
            digest.update(json.dumps(fila, allow_nan=False).encode())
    return digest.hexdigest()


def _historial(con, tabla, cabeza):
    padres = dict(con.execute(f"SELECT id, parent_id FROM {tabla}"))
    while cabeza is not None:
        if cabeza not in padres:
            raise ValueError("La cadena de revisiones contiene un ciclo o una referencia inválida.")
        cabeza = padres.pop(cabeza)
    if padres:
        raise ValueError("Hay revisiones sin vínculo con la cabeza.")


def _verificar_datos(con, modo, version):
    _comprobar_catalogo(con, version)
    verificar_base(con, modo, version)
    estado = _estado(con)
    _historial(con, "config_revision", estado["configHeadId"])
    for revision, in con.execute("SELECT id FROM config_revision"):
        fichas = catalogo_personal(personas_en_revision(con, revision))
        for persona, clave in con.execute(
            "SELECT DISTINCT v.scope_id, v.item_id FROM config_member m JOIN config_item_version v "
            "ON v.id=m.item_version_id WHERE m.config_revision_id=? AND v.kind<>'PERSON'", (revision,)
        ):
            if persona not in fichas:
                raise ValueError("Falta una persona referenciada por una regla.")
            reglas_de_persona(con, persona, clave, revision)
        if version >= 4:
            from .configuracion import exportar_perfil, validar_perfil
            validar_perfil(exportar_perfil(con, revision), set(fichas))
    if version < 2:
        return
    for identificador, in con.execute("SELECT id FROM day_assignment"):
        asignacion = asignacion_por_id(con, identificador)
        if not asignacion.etiqueta_visible.strip() or any(
            type(minutos) is not int or abs(minutos) >= 1440
            for par in asignacion.desfases for minutos in par
        ):
            raise ValueError("Hay una asignación sin rótulo o con un desfase inválido.")
    if version < 3:
        return
    _historial(con, "schedule_revision", estado["scheduleHeadId"])
    almacen = HorariosSQLite(con)
    for revision, captura, digest, fecha, evento in con.execute(
        "SELECT r.id, r.snapshot_json, r.digest, r.created_at, e.revision_id FROM schedule_revision r "
        "LEFT JOIN schedule_event e ON r.change_id=e.change_id"
    ):
        if (evento != revision or datetime.fromisoformat(fecha).tzinfo is None
                or hashlib.sha256(captura.encode()).hexdigest() != digest):
            raise ValueError("No se pudo verificar una publicación.")
        json.loads(captura)
        almacen.calendario(revision)
    if con.execute(
        "SELECT 1 FROM revision_cell c LEFT JOIN revision_cell o ON o.revision_id=c.origin_revision_id "
        "AND o.assignment_id=c.assignment_id WHERE o.assignment_id IS NULL LIMIT 1"
    ).fetchone():
        raise ValueError("No coincide la procedencia de una casilla.")
    for identificador, in con.execute("SELECT id FROM draft"):
        borrador = almacen.borrador(identificador)
        if not almacen.tiene_paso(borrador, borrador.cursor):
            raise ValueError("El cursor del borrador carece de edición.")
    for fila in con.execute("SELECT person_id, op_date, kind, value_json FROM draft_change"):
        _leer_edicion(*fila)  # incluye los pasos deshechos, sin exigir factibilidad.


def _extraer(ruta, destino, modo):
    if not ruta.is_file() or ruta.stat().st_size > LIMITE_BASE + 1024**2:
        raise ValueError("El contenedor falta o supera el límite de tamaño.")
    with ZipFile(ruta) as paquete:
        if sorted(paquete.namelist()) != ["manifest.json", "schedule.sqlite"]:
            raise ValueError("Se requieren únicamente manifest.json y schedule.sqlite en la raíz.")
        for miembro in paquete.infolist():
            if (miembro.orig_filename != miembro.filename or miembro.flag_bits & 1
                    or stat.S_IFMT(miembro.external_attr >> 16) not in (0, stat.S_IFREG)
                    or miembro.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                raise ValueError("Se detectó un enlace, cifrado o tipo de entrada no permitido.")
        if paquete.getinfo("manifest.json").file_size > LIMITE_MANIFIESTO:
            raise ValueError("El manifiesto es demasiado grande.")
        datos = leer_json(paquete.read("manifest.json"), LIMITE_MANIFIESTO)
        campos = {"format", "formatVersion", "createdAt", "appVersion", "sizeBytes", "sha256",
                  "schemaVersion", "inputEpoch", "datasetId", "mode", "scheduleHeadId", "configHeadId"}
        if (set(datos) != campos or datos["format"] != "heladeria-horarios.backup"
                or datos["formatVersion"] != "1.0" or type(datos["inputEpoch"]) is not int
                or not isinstance(datos["appVersion"], str) or not datos["appVersion"]
                or datetime.fromisoformat(datos["createdAt"]).tzinfo is None):
            raise ValueError("El formato o la versión del respaldo es incompatible.")
        if datos["mode"] != modo.value:
            raise ValueError("El modo de la copia difiere del modo activo.")
        cantidad = datos["sizeBytes"]
        if (type(cantidad) is not int or not 0 < cantidad <= LIMITE_BASE
                or paquete.getinfo("schedule.sqlite").file_size != cantidad):
            raise ValueError("El tamaño de la base supera el límite o difiere del manifiesto.")
        digest = hashlib.sha256()
        with paquete.open("schedule.sqlite") as fuente, destino.open("xb") as salida:
            while segmento := fuente.read(65536):
                cantidad -= len(segmento)
                if cantidad < 0:
                    raise ValueError("El archivo descomprimido supera el límite.")
                digest.update(segmento)
                salida.write(segmento)
        if cantidad or digest.hexdigest() != datos["sha256"]:
            raise ValueError("No coincide el SHA-256 de la base.")
        return datos


@contextmanager
def _privada(ruta):
    with closing(_lectura(ruta)) as con:
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA cell_size_check=ON")
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 32 * 1024**2)
        con.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 128)
        con.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        limite = time.monotonic() + 60
        con.set_progress_handler(lambda: time.monotonic() > limite, 10000)
        yield con


@contextmanager
def inspeccionar(ruta: Path, modo: Modo, carpeta: Path) -> Iterator[tuple[dict, sqlite3.Connection]]:
    from .base import abrir_base, ruta_base

    with TemporaryDirectory(dir=carpeta, prefix=".verificacion-") as temporal:
        imagen = ruta_base(Path(temporal), modo)
        imagen.parent.mkdir(mode=0o700)
        try:
            datos = _extraer(ruta, imagen, modo)
            with _privada(imagen) as copia:
                _verificar_datos(copia, modo, datos["schemaVersion"])
                if not _estado(copia).items() <= datos.items():
                    raise ValueError("El manifiesto y la base interna no coinciden.")
            if datos["schemaVersion"] < len(MIGRACIONES):
                with abrir_base(Path(temporal), modo) as migrada:
                    _verificar_datos(migrada, modo, len(MIGRACIONES))
        except (BadZipFile, zlib.error, sqlite3.Error, ErrorBase, KeyError, TypeError,
                IndexError, AttributeError, OverflowError, RecursionError, EOFError) as exc:
            raise ValueError("El respaldo está dañado o no es compatible.") from exc
        with _privada(imagen) as copia:
            yield datos, copia


def _finalizar(ruta, con, modo):
    marca = ruta.parent / MARCA
    datos = cargar(marca, 32768)
    _verificar_datos(con, modo, con.execute("PRAGMA user_version").fetchone()[0])
    resultado = huella(con)
    if resultado not in (datos["nueva"], datos["previa"]):
        raise ErrorBase("Estado desconocido tras restaurar. Recuperá una copia en otra ubicación.")
    with publicar(ruta.parent / "ultima-restauracion.json", reemplazar=True) as destino:
        destino.write_text(json.dumps({
            "fecha": datetime.now(UTC).isoformat(),
            "resultado": "restaurada" if resultado == datos["nueva"] else "anterior",
            "copiaPrevia": datos["copiaPrevia"],
        }), encoding="utf-8")
    marca.unlink()
    sincronizar(ruta.parent)
    return resultado == datos["nueva"]


def resolver_interrupcion(ruta: Path, con: sqlite3.Connection, modo: Modo) -> bool:
    try:
        return _finalizar(ruta, con, modo)
    except Exception as exc:
        raise ErrorBase("Restauración pendiente. Conservá el almacén y abrí una copia verificada.") from exc


def activar(ruta, modo, con, copia, vista, previa):
    if shutil.disk_usage(ruta.parent).free < ruta.stat().st_size + vista["sizeBytes"] + 1024**2:
        raise OSError("Espacio insuficiente para restaurar de forma segura.")
    marca = ruta.parent / MARCA
    with publicar(marca) as destino:
        destino.write_text(json.dumps({
            "previa": huella(con), "nueva": huella(copia), "copiaPrevia": previa.name,
            "idAnterior": _estado(con)["scheduleHeadId"], "idNuevo": vista["scheduleHeadId"],
            "sha256": vista["sha256"],
        }), encoding="utf-8")

    def progreso(estado, pendientes, total):
        if estado in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ErrorBase("La base está en uso. Cerrá las otras conexiones y reintentá.")

    try:
        with closing(sqlite3.connect(ruta, timeout=3)) as destino:
            destino.execute("PRAGMA synchronous=FULL")
            copia.backup(destino, pages=128, progress=progreso)
    finally:
        try:
            with _privada(ruta) as reabierta:
                restaurada = resolver_interrupcion(ruta, reabierta, modo)
        except Exception:
            # Estado todavía no identificado. La sesión queda inhabilitada hasta reabrir.
            con.execute("PRAGMA query_only=ON")
            raise
    if not restaurada:
        raise ErrorBase("Se conservó el estado anterior. Reintentá la restauración.")
