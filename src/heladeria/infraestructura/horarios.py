"""Adaptador SQLite del circuito manual y sus revisiones inmutables."""

import json
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import UTC, date, datetime, time
from enum import Enum
from hashlib import sha256
from importlib.metadata import version
from sqlite3 import Connection
from uuid import uuid4

from heladeria.aplicacion.horarios import (
    Borrador, Calendario, ConflictoRevision, ContextoManual, Edicion, EstadoAlmacen,
    Fijacion, SolicitudConfirmacion,
)
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.tiempo import Intervalo, Jornada

from .asignaciones import asignacion_por_id, guardar_asignacion
from .repositorios import personas_en_revision
from .transacciones import escritura


def _utc(instante: datetime) -> str:
    if instante.utcoffset() is None:
        raise ValueError("El reloj debe informar un instante con zona horaria.")
    return instante.astimezone(UTC).isoformat()


def _json(valor) -> str:
    def convertir(objeto):
        if is_dataclass(objeto):
            return {"tipo": type(objeto).__name__,
                    **{campo.name: getattr(objeto, campo.name) for campo in fields(objeto)}}
        if isinstance(objeto, Enum):
            return objeto.value
        if isinstance(objeto, Mapping):
            return dict(objeto)
        if isinstance(objeto, (date, time)):
            return objeto.isoformat()
        if isinstance(objeto, (set, frozenset)):
            return sorted(objeto)
        raise TypeError(f"Tipo sin representación persistente: {type(objeto).__name__}")

    return json.dumps(valor, default=convertir, sort_keys=True, separators=(",", ":"))


def _codificar_casilla(casilla: Casilla) -> dict:
    return {"estado": casilla.estado.value,
            "bloques": [[b.inicio, b.fin] for b in casilla.jornada.bloques] if casilla.jornada else []}


def _leer_casilla(persona: str, fecha: date, datos: dict) -> Casilla:
    bloques = tuple(Intervalo(*b) for b in datos["bloques"])
    jornada = Jornada(persona, fecha, bloques) if bloques else None
    return Casilla(persona, fecha, EstadoCasilla(datos["estado"]), jornada)


def _codificar_edicion(edicion: Edicion) -> tuple[str, str]:
    if isinstance(edicion.valor, Casilla):
        return "CELL", _json(_codificar_casilla(edicion.valor))
    bloque = edicion.valor.bloque
    return ("UNLOCK" if edicion.quitar else "LOCK",
            _json([bloque.inicio, bloque.fin] if bloque else None))


def _leer_edicion(persona: str, fecha: str, tipo: str, datos: str) -> Edicion:
    clave = persona, date.fromisoformat(fecha)
    valor = json.loads(datos)
    if tipo == "CELL":
        return Edicion.casilla(_leer_casilla(*clave, valor))
    return Edicion(clave, Fijacion(clave, Intervalo(*valor) if valor else None), tipo == "UNLOCK")


_CAMPOS_BORRADOR = "id, base_id, config_id, input_epoch, generation, cursor, updated_at, closed_by"


class HorariosSQLite:
    def __init__(self, con: Connection):
        self.con = con

    def transaccion(self):
        if self.con.in_transaction:
            raise RuntimeError("El caso de uso necesita controlar el commit de su transacción.")
        return escritura(self.con)

    def estado(self) -> EstadoAlmacen:
        return EstadoAlmacen(*self.con.execute(
            "SELECT dataset_id, schedule_head_id, config_head_id, input_epoch "
            "FROM app_state WHERE singleton = 1"
        ).fetchone())

    def personas(self, configuracion: str | None):
        return personas_en_revision(self.con, configuracion)

    def presentado(self, revision: str, persona: str, fecha: date):
        """Devuelve valor materializado y revisión de origen de una celda publicada."""
        fila = self.con.execute(
            "SELECT assignment_id, origin_revision_id FROM revision_cell "
            "WHERE revision_id = ? AND person_id = ? AND op_date = ?",
            (revision, persona, fecha.isoformat()),
        ).fetchone()
        if fila:
            return asignacion_por_id(self.con, fila[0]), fila[1]
        return None

    def calendario(self, revision: str | None) -> Calendario:
        if revision is None:
            return Calendario({}, {})
        if self.con.execute("SELECT 1 FROM schedule_revision WHERE id = ?", (revision,)).fetchone() is None:
            raise KeyError(revision)
        casillas = {}
        for asignacion, in self.con.execute(
            "SELECT assignment_id FROM revision_cell WHERE revision_id = ? ORDER BY person_id, op_date",
            (revision,),
        ):
            casilla = asignacion_por_id(self.con, asignacion).casilla
            casillas[casilla.persona_id, casilla.fecha_operativa] = casilla
        fijaciones = {}
        for persona, fecha, alcance, valor in self.con.execute(
            "SELECT person_id, op_date, scope, value_json FROM revision_lock WHERE revision_id = ?",
            (revision,),
        ):
            clave = persona, date.fromisoformat(fecha)
            datos = json.loads(valor)
            bloque = None if alcance == "CELL" else Intervalo(*datos)
            fijaciones[Fijacion(clave, bloque)] = bloque or _leer_casilla(*clave, datos)
        return Calendario(casillas, fijaciones)

    def abiertos(self) -> tuple[Borrador, ...]:
        return tuple(Borrador(*fila) for fila in self.con.execute(
            f"SELECT {_CAMPOS_BORRADOR} FROM draft WHERE closed_by IS NULL ORDER BY updated_at DESC, id"
        ))

    def borrador(self, identificador: str) -> Borrador:
        fila = self.con.execute(
            f"SELECT {_CAMPOS_BORRADOR} FROM draft WHERE id = ?", (identificador,)
        ).fetchone()
        if fila is None:
            raise KeyError(identificador)
        return Borrador(*fila)

    def crear(self, estado: EstadoAlmacen, ahora: datetime) -> Borrador:
        identificador = str(uuid4())
        self.con.execute(
            "INSERT INTO draft(id, base_id, config_id, input_epoch, updated_at) VALUES (?,?,?,?,?)",
            (identificador, estado.vigente, estado.configuracion, estado.epoca, _utc(ahora)),
        )
        return self.borrador(identificador)

    def cambios(self, borrador: Borrador) -> tuple[Edicion, ...]:
        return tuple(_leer_edicion(*fila) for fila in self.con.execute(
            "SELECT person_id, op_date, kind, value_json FROM draft_change "
            "WHERE draft_id = ? AND step <= ? ORDER BY seq", (borrador.id, borrador.cursor)
        ))

    def tiene_paso(self, borrador: Borrador, cursor: int) -> bool:
        return cursor == 0 or self.con.execute(
            "SELECT 1 FROM draft_change WHERE draft_id = ? AND step = ?", (borrador.id, cursor)
        ).fetchone() is not None

    def guardar(self, borrador: Borrador, ediciones: tuple[Edicion, ...], ahora: datetime) -> None:
        self.con.execute("DELETE FROM draft_change WHERE draft_id = ? AND step > ?",
                         (borrador.id, borrador.cursor))
        ultima, = self.con.execute(
            "SELECT coalesce(max(seq), 0) FROM draft_change WHERE draft_id = ?", (borrador.id,)
        ).fetchone()
        paso = borrador.cursor + 1
        self.con.executemany(
            "INSERT INTO draft_change (draft_id, seq, step, person_id, op_date, kind, value_json) "
            "VALUES (?,?,?,?,?,?,?)",
            ((borrador.id, seq, paso, e.clave[0], e.clave[1].isoformat(), *_codificar_edicion(e))
             for seq, e in enumerate(ediciones, ultima + 1)),
        )
        self.mover(borrador, paso, ahora)

    def mover(self, borrador: Borrador, cursor: int, ahora: datetime) -> None:
        filas = self.con.execute(
            "UPDATE draft SET cursor = ?, generation = generation + 1, updated_at = ? "
            "WHERE id = ? AND generation = ? AND closed_by IS NULL",
            (cursor, _utc(ahora), borrador.id, borrador.generacion),
        ).rowcount
        if filas != 1:
            raise ConflictoRevision("Cambió el borrador.")

    def actualizar_config(self, borrador: Borrador, estado: EstadoAlmacen, ahora: datetime) -> None:
        self.mover(borrador, borrador.cursor, ahora)
        self.con.execute("UPDATE draft SET config_id = ?, input_epoch = ? WHERE id = ?",
                         (estado.configuracion, estado.epoca, borrador.id))

    def confirmada(self, solicitud: SolicitudConfirmacion) -> str | None:
        fila = self.con.execute(
            "SELECT id, request_json FROM schedule_revision WHERE change_id = ?", (solicitud.intento,)
        ).fetchone()
        if fila:
            if fila[1] != _json(solicitud):
                raise ConflictoRevision("La clave de intento pertenece a otra confirmación.")
            return fila[0]
        return None

    def publicar(self, solicitud: SolicitudConfirmacion, borrador: Borrador,
                 estado: EstadoAlmacen, anterior: Calendario, nuevo: Calendario,
                 contexto: ContextoManual, ahora: datetime) -> str:
        revision = str(uuid4())
        instante = _utc(ahora)
        captura = _json({
            "formato": "manual-1", "validador": "B05-1", "tzdata": version("tzdata"),
            "configuracion": estado.configuracion, "epoca": estado.epoca, "base": estado.vigente,
            "desde": solicitud.desde, "hasta": solicitud.hasta, "corte": instante,
            "contexto": contexto,
        })
        self.con.execute("""
            INSERT INTO schedule_revision(id, parent_id, config_id, change_id, request_json,
                                          created_at, snapshot_json, digest)
            VALUES (?,?,?,?,?,?,?,?)
        """, (revision, estado.vigente, estado.configuracion, solicitud.intento, _json(solicitud),
              instante, captura, sha256(captura.encode()).hexdigest()))
        self.con.execute("""
            INSERT INTO revision_cell
            SELECT ?, person_id, op_date, assignment_id, origin_revision_id
            FROM revision_cell WHERE revision_id = ?
        """, (revision, estado.vigente))
        for clave, casilla in nuevo.casillas.items():
            if anterior.casillas.get(clave) == casilla:
                continue
            asignacion = guardar_asignacion(self.con, casilla)
            self.con.execute("""
                INSERT INTO revision_cell VALUES (?,?,?,?,?)
                ON CONFLICT(revision_id, person_id, op_date) DO UPDATE SET
                    assignment_id = excluded.assignment_id, origin_revision_id = excluded.origin_revision_id
            """, (revision, clave[0], clave[1].isoformat(), asignacion, revision))
        self.con.executemany(
            "INSERT INTO revision_lock VALUES (?,?,?,?,?)",
            ((revision, f.clave[0], f.clave[1].isoformat(), f.alcance,
              _json(_codificar_casilla(valor) if isinstance(valor, Casilla) else [valor.inicio, valor.fin]))
             for f, valor in nuevo.fijaciones.items()),
        )
        self.con.execute("INSERT INTO schedule_event VALUES (?,?,?)",
                         (solicitud.intento, revision, instante))
        actualizadas = self.con.execute(
            "UPDATE app_state SET schedule_head_id = ?, input_epoch = input_epoch + 1 "
            "WHERE singleton = 1 AND schedule_head_id IS ? AND config_head_id IS ? AND input_epoch = ?",
            (revision, estado.vigente, estado.configuracion, estado.epoca),
        ).rowcount
        if actualizadas != 1:
            raise ConflictoRevision("Cambió el horario vigente o la configuración.")
        cerradas = self.con.execute(
            "UPDATE draft SET closed_by = ?, updated_at = ? "
            "WHERE id = ? AND generation = ? AND closed_by IS NULL",
            (revision, instante, borrador.id, borrador.generacion),
        ).rowcount
        if cerradas != 1:
            raise ConflictoRevision("Cambió el borrador.")
        self._trasladar_exteriores(solicitud, borrador, ahora)
        return revision

    def _trasladar_exteriores(self, solicitud: SolicitudConfirmacion,
                              borrador: Borrador, ahora: datetime) -> None:
        parametros = (borrador.id, solicitud.desde.isoformat(), solicitud.hasta.isoformat())
        pasos = self.con.execute("""
            SELECT DISTINCT step FROM draft_change
            WHERE draft_id = ? AND (op_date < ? OR op_date >= ?) ORDER BY step
        """, parametros).fetchall()
        if not pasos:
            return
        restante = self.crear(self.estado(), ahora)
        # Compactar los pasos proyectados al alcance exterior. Los pasos
        # deshechos permanecen después del cursor para que se puedan rehacer.
        self.con.execute("""
            INSERT INTO draft_change (draft_id, seq, step, person_id, op_date, kind, value_json)
            SELECT ?, row_number() OVER (ORDER BY seq), dense_rank() OVER (ORDER BY step),
                   person_id, op_date, kind, value_json
            FROM draft_change
            WHERE draft_id = ? AND (op_date < ? OR op_date >= ?)
        """, (restante.id, *parametros))
        cursor = sum(paso <= borrador.cursor for paso, in pasos)
        self.mover(restante, cursor, ahora)

    def consumida(self, request_id: str) -> bool:
        return self.con.execute(
            "SELECT 1 FROM accepted_search WHERE request_id=?", (request_id,)
        ).fetchone() is not None

    def registrar_busqueda(self, request_id, draft_id, token, digest, input_bytes, result_json):
        if not self.con.in_transaction or sha256(input_bytes).hexdigest() != digest:
            raise ValueError("La evidencia debe corresponder al borrador de esta operación.")
        if self.consumida(request_id):
            raise ConflictoRevision("Ya se aceptó esta búsqueda. Revisá el borrador.")
        self.con.execute(
            "INSERT INTO accepted_search VALUES (?, ?, ?, ?, ?, ?)",
            (request_id, draft_id, token, digest, input_bytes, result_json),
        )

    def correcciones(self, revision: str | None) -> dict:
        # Si se sustituyó la asignación de origen, la corrección anterior deja de aplicar.
        filas = self.con.execute("""
            SELECT c.person_id, c.op_date, c.state, c.id FROM rotation_correction c
            JOIN revision_cell r ON r.person_id=c.person_id AND r.op_date=c.op_date
              AND r.origin_revision_id=c.revision_id
            WHERE r.revision_id=? ORDER BY c.sequence
        """, (revision,))
        return {(p, date.fromisoformat(d)): (Casilla(p, date.fromisoformat(d), estado), identificador)
                for p, d, estado, identificador in filas}

    def registrar_correccion(self, origen, valor, fuente, ahora):
        self.con.execute(
            "INSERT INTO rotation_correction(id, revision_id, person_id, op_date, created_at, source, state) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid4()), origen, valor.persona_id, valor.fecha_operativa.isoformat(),
             _utc(ahora), fuente, valor.estado.value),
        )
        self.con.execute("UPDATE app_state SET input_epoch=input_epoch+1 WHERE singleton=1")
