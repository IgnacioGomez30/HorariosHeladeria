"""Instalación efectiva de una instantánea reutilizable. Ningún SQL proviene del JSON."""

import hashlib
import json
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime
from itertools import pairwise
from pathlib import Path
from uuid import UUID, uuid4

from heladeria.aplicacion.archivos import VistaConfiguracion
from heladeria.dominio.francos import CupoFrancos
from heladeria.dominio.personas import Persona, Rol, catalogo_personal
from heladeria.dominio.reglas import ClaseRegla, MetaMinutos, Vigencia
from heladeria.dominio.tiempo import ZONA_LOCAL

from .ficheros import cargar, publicar
from .recuperacion import huella
from .repositorios import _agregar_version, personas_en_revision
from .respaldo import _estado
from .transacciones import escritura


LIMITE_JSON = 4 * 1024**2
FORMATO = "heladeria-horarios.config"
CAMPOS = {"id", "versionId", "kind", "scopePersonId", "fromDate", "untilDateExclusive", "value"}
REGLAS = {"OFF_QUOTA", "MINUTES_TARGET"}


def _id(valor):
    if (not isinstance(valor, str) or not valor.strip() or len(valor) > 256
            or not valor.isprintable()):
        raise ValueError("Se esperaba un ID o nombre válido de hasta 256 caracteres.")
    return valor


def _fecha(valor):
    fecha = date.fromisoformat(valor)
    if fecha.isoformat() != valor:
        raise ValueError("Se requiere fecha AAAA-MM-DD.")
    return fecha


def _vigencia(item):
    hasta = item["untilDateExclusive"]
    return Vigencia(_fecha(item["fromDate"]), None if hasta is None else _fecha(hasta))


def _perfil(item):
    valor = item["value"]
    if (set(valor) - {"displayName", "role", "active", "label"} or valor["active"] is not True
            or not isinstance(valor.get("label", ""), str)):
        raise ValueError("Ficha no válida. La baja se indica mediante el fin exclusivo.")
    periodo = _vigencia(item)
    return Persona(_id(valor["displayName"]), Rol(valor["role"]), periodo.desde, periodo.hasta,
                   _id(valor["label"]) if valor.get("label") else "", item["scopePersonId"])


def _validar_regla(item):
    dato = item["value"]
    if dato is None:
        return
    if item["kind"] == "OFF_QUOTA" and set(dato) == {"dias_fijos", "rotativos"}:
        dias = dato["dias_fijos"]
        if not isinstance(dias, list) or len(set(dias)) != len(dias):
            raise ValueError("Días fijos repetidos o inválidos.")
        CupoFrancos(dias, dato["rotativos"])
        dato["dias_fijos"] = sorted(dias)
    elif item["kind"] == "MINUTES_TARGET" and set(dato) == {"minutos", "clase"}:
        MetaMinutos(dato["minutos"], ClaseRegla(dato["clase"]))
    else:
        raise ValueError("Contenido de regla incompatible.")


def _validar(datos, modo):
    if (set(datos) != {"format", "formatVersion", "mode", "timeZone", "datasetId", "people", "items"}
            or datos["format"] != FORMATO or datos["formatVersion"] != "1.0"
            or datos["timeZone"] != ZONA_LOCAL):
        raise ValueError("Formato, versión o zona horaria de configuración incompatible.")
    if datos["mode"] != modo:
        raise ValueError("El modo de la configuración difiere del modo activo.")
    UUID(datos["datasetId"])
    gente, items = datos["people"], datos["items"]
    if (not isinstance(gente, list) or not isinstance(items, list)
            or len(gente) > 1000 or len(items) > 10000):
        raise ValueError("Se admiten hasta 1.000 personas y 10.000 elementos.")
    ids = {_id(p["id"]) for p in gente if isinstance(p, dict) and set(p) == {"id"}}
    if len(ids) != len(gente):
        raise ValueError("Personas repetidas o inválidas.")
    versiones = set()
    fichas, negocio = [], []
    lineas, clases = defaultdict(list), {}
    for item in items:
        if not isinstance(item, dict) or set(item) != CAMPOS:
            raise ValueError("Campos de elemento de configuración inválidos.")
        clave, tipo, persona = _id(item["id"]), item["kind"], item["scopePersonId"]
        version = _id(item["versionId"])
        if version in versiones:
            raise ValueError("Versión duplicada.")
        versiones.add(version)
        periodo = _vigencia(item)
        if tipo == "BUSINESS_PROFILE" and persona is None and clave == "business":
            negocio.append(item)
        elif persona not in ids:
            raise ValueError("La regla referencia una persona desconocida.")
        elif tipo == "PERSON_PROFILE":
            fichas.append(_perfil(item))
        elif tipo in REGLAS:
            _validar_regla(item)
            if clases.setdefault((persona, clave), tipo) != tipo:
                raise ValueError("Una línea no puede cambiar de familia.")
            lineas[persona, clave].append(periodo)
        else:
            raise ValueError("Familia de configuración desconocida.")
    if set(catalogo_personal(fichas)) != ids:
        raise ValueError("Faltan fichas personales.")
    for linea in lineas.values():
        for anterior, siguiente in pairwise(sorted(linea, key=lambda v: v.desde)):
            if not anterior.hasta or anterior.hasta > siguiente.desde:
                raise ValueError("Hay vigencias superpuestas.")
    if negocio:
        from .configuracion import validar_perfil
        validar_perfil(negocio, ids)
    items.sort(key=lambda i: (i["kind"], i["scopePersonId"] or "", i["id"], i["fromDate"]))
    gente.sort(key=lambda p: p["id"])
    return datos


def _documento(con):
    estado = _estado(con)
    revision = estado["configHeadId"]
    items, personas = [], []
    for identificador, clave, tipo, persona, desde, hasta, contenido in con.execute(
        "SELECT v.id,v.item_id,v.kind,v.scope_id,v.from_date,v.until_date,v.payload_json "
        "FROM config_member m JOIN config_item_version v ON v.id=m.item_version_id "
        "WHERE m.config_revision_id=?", (revision,)
    ):
        valor = json.loads(contenido)
        if tipo == "PERSON":
            personas.append({"id": persona})
            tipo = "PERSON_PROFILE"
            valor = dict(displayName=valor["nombre"], role=valor["rol"], active=True,
                         label=valor["etiqueta"])
        items.append(dict(id=clave, versionId=identificador, kind=tipo, scopePersonId=persona,
                          fromDate=desde, untilDateExclusive=hasta, value=valor))
    if estado["schemaVersion"] >= 4:
        from .configuracion import exportar_perfil
        items.extend(exportar_perfil(con, revision))
    return _validar(dict(format=FORMATO, formatVersion="1.0", mode=estado["mode"],
                         timeZone=ZONA_LOCAL, datasetId=estado["datasetId"], people=personas,
                         items=items), estado["mode"])


def _codificar(datos):
    return json.dumps(datos, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()


def _efectivas(items, corte, tipos):
    resultados = []
    for item in items:
        if item["kind"] in tipos and (item["untilDateExclusive"] or "9999-12-31") > corte:
            nuevo = dict(item, fromDate=max(item["fromDate"], corte))
            nuevo.pop("versionId")
            resultados.append(nuevo)
    return resultados


def _fichas(datos):
    return {f.id: f for f in (_perfil(i) for i in datos["items"] if i["kind"] == "PERSON_PROFILE")}


def _mezclar_fichas(previas, nuevas, desde, hoy):
    salida = {}
    omitidas = []
    for clave in sorted(previas.keys() | nuevas.keys()):
        antes, nueva = previas.get(clave), nuevas.get(clave)
        if nueva and nueva.hasta and nueva.hasta <= desde:
            nueva = None
        if not nueva:
            if antes and antes.desde < desde:
                salida[clave] = reemplazo = replace(antes, hasta=min(antes.hasta or desde, desde))
                if reemplazo != antes:
                    omitidas.append(antes.distintivo)
            elif antes:
                omitidas.append(antes.distintivo)
            continue
        alta = max(nueva.desde, desde)
        if antes and antes.desde < desde:
            if (antes.hasta and antes.hasta < desde) or alta > desde:
                raise ValueError("La ficha requeriría dos períodos de alta separados. Revisá las fechas.")
            if desde > hoy and (antes.nombre, antes.rol, antes.etiqueta) != (
                    nueva.nombre, nueva.rol, nueva.etiqueta):
                raise ValueError("La ficha cambiaría antes de la fecha elegida. Aplicá el cambio ese día.")
            alta = antes.desde
        salida[clave] = replace(nueva, desde=alta)
    return catalogo_personal(salida.values()), tuple(omitidas)


def _evento(vista):
    return f"IMPORT:{vista.desde}:{vista.digest}:{vista.base}"


class Intercambio:
    def guardar_configuracion(self, destino: Path) -> Path:
        if destino.suffix.lower() != ".json":
            raise ValueError("La configuración requiere extensión .json.")
        with escritura(self.con):
            contenido = _codificar(_documento(self.con))
        if len(contenido) > LIMITE_JSON:
            raise ValueError("El archivo de configuración excede 4 MiB.")
        with publicar(destino) as temporal:
            temporal.write_bytes(contenido)
        return destino

    def _preparar(self, archivo, desde):
        hoy = self.agenda.hoy()
        if type(desde) is not date or desde < hoy:
            raise ValueError("La instalación requiere una fecha desde hoy en adelante.")
        actual = _documento(self.con)
        try:
            datos = _validar(cargar(archivo, LIMITE_JSON), actual["mode"])
        except (TypeError, KeyError, IndexError, OverflowError, AttributeError) as exc:
            raise ValueError("La configuración no respeta el formato de sus campos.") from exc
        estado = _estado(self.con)
        if (datos["datasetId"] != actual["datasetId"]
                and (estado["configHeadId"] or estado["scheduleHeadId"]
                     or self.con.execute("SELECT 1 FROM person LIMIT 1").fetchone()
                     or self.con.execute("SELECT 1 FROM draft LIMIT 1").fetchone())):
            raise ValueError("Este archivo es de otro conjunto. Usá una instalación vacía del mismo modo.")
        previas = _fichas(actual)
        salida, omitidas = _mezclar_fichas(previas, _fichas(datos), desde, hoy)
        corte = desde.isoformat()
        viejas = _efectivas(actual["items"], corte, REGLAS)
        nuevas = _efectivas(datos["items"], corte, REGLAS)
        if viejas != nuevas and desde.weekday() != 0:
            raise ValueError("El cambio de reglas semanales requiere un lunes o una transición aprobada.")
        if any(i["scopePersonId"] not in salida for i in nuevas):
            raise ValueError("Quedaría una regla sin ficha.")
        local = {"BUSINESS_PROFILE"}
        cambio = (viejas != nuevas or _efectivas(actual["items"], corte, local)
                  != _efectivas(datos["items"], corte, local))
        afectadas = self.con.execute(
            "SELECT count(DISTINCT origin_revision_id) FROM revision_cell "
            "WHERE revision_id=? AND op_date>=?", (estado["scheduleHeadId"], corte)
        ).fetchone()[0]
        vista = VistaConfiguracion(
            archivo, desde, tuple(p.distintivo for k, p in salida.items() if k not in previas),
            tuple(p.distintivo for k, p in salida.items()
                  if k in previas and p != previas[k] and p.distintivo not in omitidas),
            omitidas, cambio, afectadas, hashlib.sha256(_codificar(datos)).hexdigest(),
            huella(self.con), self.sesion,
        )
        if desde == hoy and not vista.coincide:
            if self.con.execute(
                "SELECT 1 FROM revision_cell c JOIN work_block b ON c.assignment_id=b.assignment_id "
                "WHERE c.revision_id=? AND c.op_date>=? AND b.start_min<=? LIMIT 1",
                (estado["scheduleHeadId"], corte, int(self.agenda.reloj().timestamp() // 60)),
            ).fetchone():
                raise ValueError("Ya hay bloques iniciados. Elegí una fecha posterior.")
        return vista, actual, datos, salida

    def previsualizar_configuracion(self, archivo: Path, desde: date) -> VistaConfiguracion:
        with escritura(self.con):
            return self._preparar(archivo, desde)[0]

    def aplicar_configuracion(self, vista, *, desactivar_omitidos=False):
        if vista.sesion != self.sesion:
            raise ValueError("La sesión cambió. Prepará otra vista previa.")
        if vista.omitidas and desactivar_omitidos is not True:
            raise ValueError("La desactivación de las fichas omitidas requiere confirmación explícita.")
        with escritura(self.con):
            registro = self.con.execute("SELECT id FROM config_revision WHERE source=?",
                                        (_evento(vista),)).fetchone()
            if registro:
                return registro[0]
            revisada, actual, datos, fichas = self._preparar(vista.archivo, vista.desde)
            if revisada != vista:
                raise ValueError("Cambió el archivo o el estado activo. Revisá las diferencias.")
            estado = _estado(self.con)
            if vista.coincide:
                return estado["configHeadId"]
            self._respaldo(self.directorio, "pre-importacion")
            if huella(self.con) != vista.base:
                raise ValueError("El estado cambió durante el respaldo.")
            revision = str(uuid4())
            self.con.execute("INSERT INTO config_revision VALUES(?,?,?,?)",
                             (revision, estado["configHeadId"], datetime.now(UTC).isoformat(),
                              _evento(vista)))
            for p in fichas.values():
                self.con.execute("INSERT OR IGNORE INTO person VALUES(?)", (p.id,))
                _agregar_version(self.con, revision, p.id, p.id, "PERSON", estado["inputEpoch"] + 1,
                                 Vigencia(p.desde, p.hasta),
                                 dict(nombre=p.nombre, rol=p.rol.value, etiqueta=p.etiqueta))
            corte = vista.desde.isoformat()
            reglas = _efectivas(datos["items"], corte, REGLAS)
            for anterior in actual["items"]:
                if (anterior["kind"] in REGLAS and anterior["fromDate"] < corte
                        and anterior["scopePersonId"] in fichas):
                    reglas.append(dict(anterior, untilDateExclusive=min(
                        anterior["untilDateExclusive"] or corte, corte)))
            for item in reglas:
                persona, clave = item["scopePersonId"], item["id"]
                numero = self.con.execute(
                    "SELECT coalesce(max(rule_version),0)+1 FROM config_item_version "
                    "WHERE scope_id=? AND item_id=?", (persona, clave),
                ).fetchone()[0]
                _agregar_version(self.con, revision, persona, clave, item["kind"], numero,
                                 _vigencia(item), item["value"])
            if estado["schemaVersion"] >= 4:
                from .configuracion import importar_perfil
                importar_perfil(self.con, revision, [
                    i for i in datos["items"] if i["kind"] == "BUSINESS_PROFILE"
                ], vista.desde)
            self.con.execute("UPDATE app_state SET config_head_id=?, input_epoch=input_epoch+1",
                             (revision,))
            _documento(self.con)
            return revision
