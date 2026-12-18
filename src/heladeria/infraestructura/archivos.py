"""Adaptador local para copias, intercambio y lectura de publicaciones."""

import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

from heladeria.aplicacion.agenda import AgendaSemanal, ErrorPersistencia, fechas_de_semana
from heladeria.aplicacion.archivos import Publicacion, SemanaPublica, VistaCopia, fila_publica
from heladeria.dominio.tiempo import fecha_hora_local

from .base import ErrorBase, Modo, ruta_base
from .ficheros import cargar, publicar
from .intercambio import Intercambio
from .recuperacion import LIMITE_BASE, activar, huella, inspeccionar
from .respaldo import crear_respaldo
from .transacciones import escritura


def _local(fecha):
    return fecha_hora_local(int(datetime.fromisoformat(fecha).timestamp() // 60))


def _frecuencia(dias, conservar):
    if (type(dias) is not int or type(conservar) is not int
            or not 0 <= dias <= 365 or not 1 <= conservar <= 90):
        raise ValueError("Revisá el intervalo (0 a 365 días) y la retención (1 a 90 copias).")
    return dias, conservar


class ArchivosSQLite(Intercambio):
    def __init__(self, agenda: AgendaSemanal, raiz: Path, con: sqlite3.Connection):
        self.agenda = agenda
        self.con = con
        self.modo = Modo(agenda.modo)
        self.ruta = ruta_base(raiz, self.modo)
        self.directorio = self.ruta.parent / "respaldos"
        self.preferencias = self.ruta.parent / "copias.json"
        self.sesion = str(uuid4())

    def publicaciones(self):
        return tuple(Publicacion(revision, _local(fecha)) for revision, fecha in self.con.execute(
            "SELECT id, created_at FROM schedule_revision ORDER BY rowid DESC"
        ))

    def semana(self, revision, fecha):
        fechas = fechas_de_semana(fecha)
        with escritura(self.con):
            publicacion = next((p for p in self.publicaciones() if p.revision == revision), None)
            if not publicacion:
                raise ValueError("Elegí una revisión confirmada.")
            filas = tuple(
                fila_publica(self.agenda.almacen.presentacion(revision, (persona, date.fromisoformat(dia))))
                for persona, dia in self.con.execute(
                    "SELECT c.person_id,c.op_date FROM revision_cell c "
                    "JOIN day_assignment a ON c.assignment_id=a.id "
                    "WHERE c.revision_id=? AND c.op_date BETWEEN ? AND ? "
                    "ORDER BY c.op_date, a.display_label, c.person_id",
                    (revision, fechas[0].isoformat(), fechas[-1].isoformat()),
                )
            )
            if not filas:
                raise ValueError("La semana elegida no tiene casillas confirmadas.")
            return SemanaPublica(fechas[0], publicacion, self.modo.value, filas)

    def _opciones(self):
        return cargar(self.preferencias, 65536) if self.preferencias.exists() else {}

    def _recordar(self, **cambios):
        with publicar(self.preferencias, reemplazar=True) as ruta:
            ruta.write_text(json.dumps({**self._opciones(), **cambios}), encoding="utf-8")

    def frecuencia(self):
        opciones = self._opciones()
        return _frecuencia(opciones.get("dias", 1), opciones.get("conservar", 7))

    def programar(self, dias, conservar):
        _frecuencia(dias, conservar)
        self._recordar(dias=dias, conservar=conservar)

    def ultima_copia(self):
        ultima = self._opciones().get("ultima")
        return _local(ultima) if ultima else None

    def _respaldo(self, directorio, motivo):
        if self.ruta.stat().st_size > LIMITE_BASE:
            raise ValueError("La base excede el límite del formato de respaldo (256 MiB).")
        ruta = crear_respaldo(self.ruta, directorio, motivo=motivo)
        with inspeccionar(ruta, self.modo, self.ruta.parent) as (datos, copia):
            if huella(self.con) != huella(copia):
                raise ValueError("La huella del archivo no coincide con el estado de origen.")
            self._recordar(ultima=datos["createdAt"])
        return ruta

    def respaldar(self, directorio):
        with escritura(self.con):
            return self._respaldo(directorio, "manual")

    def respaldar_si_corresponde(self):
        try:
            dias, conservar = self.frecuencia()
            if not dias:
                return None
            hoy = self.agenda.hoy()
            opciones = self._opciones()
            previas = opciones.get("diarias", [])
            with escritura(self.con):
                digest = huella(self.con)
                if previas and isinstance(previas[0], str) and Path(previas[0]).name == previas[0]:
                    ultima = self.directorio / previas[0]
                    if ultima.is_file() and (digest == opciones.get("huella")
                            or (hoy - date.fromisoformat(opciones["dia"])).days < dias):
                        try:
                            with inspeccionar(ultima, self.modo, self.ruta.parent):
                                return None
                        except (ValueError, OSError):
                            pass
                nueva = self._respaldo(self.directorio, "diaria")
            guardadas = [nueva.name]
            for nombre in previas:
                if (not isinstance(nombre, str) or Path(nombre).name != nombre
                        or not nombre.startswith("diaria-v") or not nombre.endswith(".hhbackup")):
                    continue
                ruta = self.directorio / nombre
                try:
                    with inspeccionar(ruta, self.modo, self.ruta.parent):
                        if len(guardadas) < conservar:
                            guardadas.append(nombre)
                        else:
                            ruta.unlink()
                except (OSError, ValueError):
                    continue  # Nunca purgar una copia que no se pudo verificar.
            self._recordar(diarias=guardadas, dia=hoy.isoformat(), huella=digest)
            return nueva
        except (OSError, sqlite3.Error, ErrorBase, KeyError, TypeError, ValueError) as exc:
            raise ErrorPersistencia("No se pudo verificar la copia automática. Guardá una copia "
                                    "manual en otra ubicación y revisá el espacio disponible.") from exc

    def _vista(self, archivo, datos):
        return VistaCopia(archivo, _local(datos["createdAt"]), datos["mode"], datos["datasetId"],
                          datos["scheduleHeadId"], datos["schemaVersion"], datos["sha256"],
                          huella(self.con), self.sesion)

    def previsualizar_copia(self, archivo):
        with inspeccionar(archivo, self.modo, self.ruta.parent) as (datos, _):
            return self._vista(archivo, datos)

    def restaurar(self, vista):
        if self.con.in_transaction:
            raise ErrorPersistencia("Hay una edición en curso. Esperá a que termine.")
        with inspeccionar(vista.archivo, self.modo, self.ruta.parent) as (datos, copia):
            with escritura(self.con):
                if vista != self._vista(vista.archivo, datos):
                    raise ValueError("La vista previa quedó obsoleta. Volvé a revisar la copia.")
                previa = self._respaldo(self.directorio, "pre-restauracion")
            self.sesion = str(uuid4())
            activar(self.ruta, self.modo, self.con, copia, datos, previa)
            return previa
