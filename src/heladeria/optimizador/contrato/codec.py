"""Codificación JSON 1.0 acotada y validación estructural sin red."""

from __future__ import annotations

import json
import re
from dataclasses import fields
from datetime import date, datetime
from functools import cache
from importlib.resources import files
from types import UnionType
from typing import BinaryIO, TypeVar, get_args, get_origin, get_type_hints

from jsonschema import Draft202012Validator, FormatChecker

from . import modelos
from .errores import ErrorContrato
from .modelos import Cancelacion, Respuesta, Solicitud


MAX_BYTES = 4 * 1024 * 1024
MAX_PROFUNDIDAD = 32
MAX_ELEMENTOS = 100_000
ENTERO_MINIMO = -(1 << 63)
ENTERO_MAXIMO = (1 << 63) - 1
TIPOS_MENSAJE = {Solicitud: "request", Respuesta: "response", Cancelacion: "cancel"}
_T = TypeVar("_T", Solicitud, Respuesta, Cancelacion)
_FORMATOS = FormatChecker(formats=[])
_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_INSTANTE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:00Z")


@_FORMATOS.checks("date", raises=ValueError)
def _fecha_valida(valor):
    if not isinstance(valor, str):
        return True
    return _FECHA.fullmatch(valor) is not None and date.fromisoformat(valor) is not None


@_FORMATOS.checks("date-time", raises=ValueError)
def _instante_valido(valor):
    if not isinstance(valor, str):
        return True
    if _INSTANTE.fullmatch(valor) is None:
        return False
    datetime.fromisoformat(valor)
    return True


@cache
def _esquema() -> dict:
    ruta = files(__package__).joinpath("optimizer-1.0.schema.json")
    return json.loads(ruta.read_text(encoding="utf-8"))


@cache
def _validador(tipo: type) -> Draft202012Validator:
    esquema = _esquema()
    return Draft202012Validator(
        {"$schema": esquema["$schema"], "$defs": esquema["$defs"],
         "$ref": f"#/$defs/{TIPOS_MENSAJE[tipo]}"},
        format_checker=_FORMATOS,
    )


def _entero(valor: int) -> int:
    if not ENTERO_MINIMO <= valor <= ENTERO_MAXIMO:
        raise ErrorContrato("NUMERIC_RANGE", "El entero excede el rango con signo de 64 bits.")
    return valor


def _parsear_entero(texto: str) -> int:
    if len(texto) > 20:
        raise ErrorContrato("NUMERIC_RANGE", "El entero excede el rango con signo de 64 bits.")
    return _entero(int(texto))


def _rechazar_numero(_texto: str):
    raise ErrorContrato("INVALID_JSON", "El contrato admite solamente números enteros.")


def _pares(valores: list[tuple[str, object]]) -> dict:
    datos = {}
    for nombre, valor in valores:
        if nombre in datos:
            raise ErrorContrato("INVALID_JSON", "El objeto contiene una clave duplicada.")
        datos[nombre] = valor
    return datos


def _acotar_bytes(datos: bytes) -> None:
    if type(datos) is not bytes:
        raise ErrorContrato("INVALID_JSON", "Se requieren bytes UTF-8.")
    if len(datos) > MAX_BYTES:
        raise ErrorContrato("RESOURCE_LIMIT", "El mensaje supera el máximo de bytes.")
    profundidad = 0
    separadores = 0
    en_cadena = False
    escape = False
    for caracter in datos:
        if en_cadena:
            if escape:
                escape = False
            elif caracter == 92:  # barra de escape
                escape = True
            elif caracter == 34:  # comillas
                en_cadena = False
        elif caracter == 34:
            en_cadena = True
        elif caracter in (91, 123):  # [ {
            profundidad += 1
            if profundidad > MAX_PROFUNDIDAD:
                raise ErrorContrato("RESOURCE_LIMIT", "El mensaje supera la profundidad admitida.")
        elif caracter in (93, 125):  # ] }
            profundidad -= 1
            if profundidad < 0:
                raise ErrorContrato("INVALID_JSON", "El mensaje JSON tiene delimitadores inválidos.")
        elif caracter == 44:  # coma
            separadores += 1
            if separadores >= MAX_ELEMENTOS:
                raise ErrorContrato("RESOURCE_LIMIT", "El mensaje contiene demasiados elementos.")


def _cadena(valor: str) -> str:
    if type(valor) is not str:
        raise ErrorContrato("INVALID_JSON", "Las claves del mensaje deben ser cadenas.")
    if not valor.isascii() or not valor.isprintable():
        raise ErrorContrato("INVALID_SCHEMA", "Las claves y etiquetas técnicas deben ser ASCII imprimible.")
    return valor


def _copiar(valor, profundidad: int, presupuesto: list[int]):
    presupuesto[0] -= 1
    if profundidad > MAX_PROFUNDIDAD or presupuesto[0] < 0:
        raise ErrorContrato("RESOURCE_LIMIT", "El mensaje supera los límites de estructura.")
    if type(valor) is str:
        return _cadena(valor)
    if type(valor) is int:
        return _entero(valor)
    if type(valor) is bool or valor is None:
        return valor
    if type(valor) is dict:
        return {_cadena(k): _copiar(v, profundidad + 1, presupuesto) for k, v in valor.items()}
    if type(valor) in (tuple, list):
        return [_copiar(v, profundidad + 1, presupuesto) for v in valor]
    if type(valor).__module__ == modelos.__name__:
        campos = {}
        for campo in fields(valor):
            dato = getattr(valor, campo.name)
            if dato is not None or campo.name == "baseline":
                campos[campo.name] = _copiar(dato, profundidad + 1, presupuesto)
        return campos
    raise ErrorContrato("INVALID_JSON", "El mensaje incluye un tipo que el contrato no admite.")


def a_objeto(mensaje: Solicitud | Respuesta | Cancelacion | dict) -> dict:
    """Extrae una copia JSON separada del mensaje, con listas para sus colecciones."""
    datos = _copiar(mensaje, 0, [MAX_ELEMENTOS])
    if type(datos) is not dict:
        raise ErrorContrato("INVALID_SCHEMA", "El mensaje debe ser un objeto.")
    return datos


@cache
def _campos(tipo: type) -> dict:
    return get_type_hints(tipo)


def _hidratar(tipo, valor):
    if valor is None:
        return None
    origen = get_origin(tipo)
    if origen is tuple:
        (elemento, _) = get_args(tipo)
        return tuple(_hidratar(elemento, item) for item in valor)
    if origen is UnionType:
        candidatos = tuple(clase for clase in get_args(tipo) if clase is not type(None))
        if len(candidatos) == 1:
            return _hidratar(candidatos[0], valor)
        if "mode" in valor:
            clase = modelos.FijacionDia if valor["mode"] == "DAY" else modelos.FijacionBloque
        else:
            clase = (modelos.DescansoEntreJornadas if valor["type"] == "BETWEEN_DUTIES"
                     else modelos.DescansoEnVentana)
        return _hidratar(clase, valor)
    if isinstance(valor, dict):
        campos = _campos(tipo)
        return tipo(**{nombre: _hidratar(campos[nombre], dato) for nombre, dato in valor.items()})
    return valor


def _comprobar(datos: dict, tipo: type) -> None:
    if "schemaVersion" in datos and datos["schemaVersion"] != "1.0":
        raise ErrorContrato("UNSUPPORTED_VERSION", "La versión del mensaje no tiene lector.")
    error = next(_validador(tipo).iter_errors(datos), None)
    if error is not None:
        lugar = ".".join(str(parte) for parte in error.absolute_path)
        destino = f" en {lugar}" if lugar else ""
        raise ErrorContrato("INVALID_SCHEMA", f"El mensaje no cumple el esquema 1.0{destino}.")


def _leer(datos: bytes, tipo: type[_T]) -> _T:
    _acotar_bytes(datos)
    try:
        valor = json.loads(datos.decode("utf-8"), object_pairs_hook=_pares, parse_int=_parsear_entero,
                           parse_float=_rechazar_numero, parse_constant=_rechazar_numero)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ErrorContrato("INVALID_JSON", "El mensaje no es JSON UTF-8 válido.") from exc
    objeto = a_objeto(valor)
    _comprobar(objeto, tipo)
    return _hidratar(tipo, objeto)


def _codificar(mensaje: Solicitud | Respuesta | Cancelacion | dict, tipo: type) -> bytes:
    objeto = a_objeto(mensaje)
    _comprobar(objeto, tipo)
    datos = json.dumps(objeto, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(datos) > MAX_BYTES:
        raise ErrorContrato("RESOURCE_LIMIT", "El mensaje supera el máximo de bytes.")
    return datos


def leer_solicitud(datos: bytes) -> Solicitud:
    return _leer(datos, Solicitud)


def leer_respuesta(datos: bytes) -> Respuesta:
    return _leer(datos, Respuesta)


def leer_cancelacion(datos: bytes) -> Cancelacion:
    return _leer(datos, Cancelacion)


def codificar_solicitud(mensaje: Solicitud | dict) -> bytes:
    return _codificar(mensaje, Solicitud)


def codificar_respuesta(mensaje: Respuesta | dict) -> bytes:
    return _codificar(mensaje, Respuesta)


def codificar_cancelacion(mensaje: Cancelacion | dict) -> bytes:
    return _codificar(mensaje, Cancelacion)


class LectorLineas:
    """Retira el encuadre LF de una tubería binaria, con búfer acotado."""

    def __init__(self, flujo: BinaryIO):
        self.flujo = flujo
        self.pendiente = bytearray()

    def leer(self) -> bytes | None:
        posicion = 0
        while True:
            fin = self.pendiente.find(b"\n", posicion)
            if fin >= 0:
                if fin > MAX_BYTES:
                    raise ErrorContrato("RESOURCE_LIMIT", "La línea supera el máximo de bytes.")
                if self.pendiente[fin - 1:fin] == b"\r":
                    raise ErrorContrato("INVALID_JSON", "El encuadre debe terminar en LF.")
                datos = bytes(self.pendiente[:fin])
                del self.pendiente[:fin + 1]
                return datos
            posicion = len(self.pendiente)
            if posicion > MAX_BYTES:
                raise ErrorContrato("RESOURCE_LIMIT", "La línea supera el máximo de bytes.")
            parte = self.flujo.read(min(65536, MAX_BYTES + 1 - posicion))
            if not parte:
                if posicion:
                    raise ErrorContrato("INVALID_JSON", "El mensaje terminó sin el encuadre LF.")
                return None
            self.pendiente.extend(parte)


def escribir_linea(flujo: BinaryIO, datos: bytes) -> None:
    if not datos or b"\r" in datos or b"\n" in datos:
        raise ErrorContrato("INVALID_JSON", "Se requiere un JSON compacto por línea.")
    if len(datos) > MAX_BYTES:
        raise ErrorContrato("RESOURCE_LIMIT", "La línea supera el máximo de bytes.")
    pendiente = memoryview(datos + b"\n")
    while pendiente:
        escritos = flujo.write(pendiente)
        if not escritos:
            raise OSError("La tubería interrumpió la escritura.")
        pendiente = pendiente[escritos:]
    flujo.flush()
