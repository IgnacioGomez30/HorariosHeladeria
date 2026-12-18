"""Persistencia de líneas del local y adaptador del formato reutilizable B15."""

import json
from contextlib import nullcontext
from dataclasses import asdict, fields, is_dataclass, replace
from datetime import UTC, date, datetime
from enum import Enum
from sqlite3 import Connection
from types import UnionType
from typing import get_args, get_origin
from uuid import uuid4

from heladeria.aplicacion.configuracion import DatosLocales, VersionPerfil
from heladeria.dominio.configuracion import Perfil
from heladeria.dominio.reglas import Vigencia

from .repositorios import personas_en_revision


def _convertir(tipo, valor):
    """Decodificación cerrada según tipos internos. Ningún nombre de clase viene del JSON."""
    if get_origin(tipo) is UnionType:
        obligatorio, opcional = get_args(tipo)
        if opcional is type(None):
            return None if valor is None else _convertir(obligatorio, valor)
    elif get_origin(tipo) is tuple:
        if type(valor) is list and len(valor) <= 10000:
            subtipo, _ = get_args(tipo)
            return tuple(_convertir(subtipo, v) for v in valor)
    elif is_dataclass(tipo):
        atributos = fields(tipo)
        if type(valor) is dict and valor.keys() == {a.name for a in atributos}:
            return tipo(**{a.name: _convertir(a.type, valor[a.name]) for a in atributos})
    elif tipo is date and type(valor) is str:
        fecha = date.fromisoformat(valor)
        if fecha.isoformat() == valor:
            return fecha
    elif issubclass(tipo, Enum) and type(valor) is str:
        return tipo(valor)
    elif tipo in (int, bool, str) and type(valor) is tipo:
        if tipo is str and (len(valor) > 512 or not (valor.isprintable() or not valor)):
            raise ValueError("Revisá el largo y los caracteres del texto del perfil.")
        return valor
    raise ValueError("Revisá los campos y tipos del perfil de configuración.")


def _codificar(valor) -> str:
    return json.dumps(asdict(valor), default=lambda v: v.value if isinstance(v, Enum) else v.isoformat(), separators=(",", ":"), sort_keys=True)


def _leer(con: Connection, revision: str | None) -> DatosLocales:
    fila = con.execute("SELECT payload_json FROM local_policy WHERE revision_id=?", (revision,)).fetchone()
    if not fila:
        return DatosLocales()
    datos = _convertir(DatosLocales, json.loads(fila[0]))
    datos.comprobar_referencias({p.id for p in personas_en_revision(con, revision)})
    return datos


def _guardar(con: Connection, revision: str, datos: DatosLocales):
    datos.comprobar_referencias({p.id for p in personas_en_revision(con, revision)})
    contenido = _codificar(datos)
    if _convertir(DatosLocales, json.loads(contenido)) != datos:
        raise ValueError("El perfil no se pudo representar íntegramente.")
    con.execute(
        "INSERT INTO local_policy(revision_id,payload_json) VALUES(?,?) "
        "ON CONFLICT(revision_id) DO UPDATE SET payload_json=excluded.payload_json",
        (revision, contenido),
    )


def exportar_perfil(con: Connection, revision_id: str | None) -> list[dict]:
    return [
        dict(id="business", versionId=v.id, kind="BUSINESS_PROFILE", scopePersonId=None,
             fromDate=v.vigencia.desde.isoformat(),
             untilDateExclusive=v.vigencia.hasta.isoformat() if v.vigencia.hasta else None,
             value=json.loads(_codificar(v.perfil)))
        for v in _leer(con, revision_id).versiones
    ]


def _versiones(items: list[dict]) -> tuple[VersionPerfil, ...]:
    versiones = []
    for item in items:
        if item["kind"] != "BUSINESS_PROFILE" or item["scopePersonId"] is not None or item["id"] != "business":
            raise ValueError("Tipo o alcance del perfil incompatible.")
        vigencia = Vigencia(_convertir(date, item["fromDate"]), _convertir(date | None, item["untilDateExclusive"]))
        versiones.append(VersionPerfil(_convertir(str, item["versionId"]), vigencia, _convertir(Perfil, item["value"])))
    return tuple(sorted(versiones, key=lambda v: v.vigencia.desde))


def validar_perfil(items: list[dict], personas: set[str]) -> None:
    DatosLocales(_versiones(items)).comprobar_referencias(personas)


def importar_perfil(con: Connection, revision_id: str, items: list[dict], desde: date) -> None:
    """El importador crea la revisión en su transacción antes de mover la cabeza."""
    if not con.in_transaction or not con.execute(
        "SELECT 1 FROM config_revision r JOIN app_state a ON r.parent_id IS a.config_head_id WHERE r.id=?",
        (revision_id,),
    ).fetchone():
        raise ValueError("La importación requiere la revisión nueva dentro de una transacción.")
    padre = con.execute("SELECT parent_id FROM config_revision WHERE id=?", (revision_id,)).fetchone()[0]
    actual = _leer(con, padre)
    entrantes = tuple(
        replace(v, vigencia=Vigencia(max(v.vigencia.desde, desde), v.vigencia.hasta), id=str(uuid4()))
        for v in _versiones(items) if v.vigencia.hasta is None or v.vigencia.hasta > desde
    )
    nuevo = replace(actual, versiones=(*actual.antes_de(desde), *entrantes))
    _guardar(con, revision_id, nuevo)


class PerfilSQLite:
    """Operaciones del adaptador de agenda bajo la transacción del caso de uso."""

    con: Connection

    def lectura(self):
        return nullcontext() if self.con.in_transaction else self.transaccion()

    def datos(self, configuracion: str | None) -> DatosLocales:
        return _leer(self.con, configuracion)

    def otras_reglas(self, configuracion: str | None) -> bool:
        return bool(self.con.execute(
            "SELECT 1 FROM config_member m JOIN config_item_version v ON v.id = m.item_version_id "
            "WHERE m.config_revision_id = ? AND v.kind <> 'PERSON' LIMIT 1",
            (configuracion,),
        ).fetchone())

    def guardar_datos(self, datos: DatosLocales) -> str:
        if not self.con.in_transaction:
            raise RuntimeError("Se requiere una transacción para guardar la configuración.")
        padre = self.estado().configuracion
        revision = str(uuid4())
        self.con.execute("INSERT INTO config_revision VALUES(?,?,?,?)",
                         (revision, padre, datetime.now(UTC).isoformat(), "LOCAL"))
        self.con.execute("INSERT INTO config_member SELECT ?,item_version_id FROM config_member "
                         "WHERE config_revision_id=?", (revision, padre))
        _guardar(self.con, revision, datos)
        self.con.execute("UPDATE app_state SET config_head_id=?,input_epoch=input_epoch+1 WHERE singleton=1",
                         (revision,))
        return revision
