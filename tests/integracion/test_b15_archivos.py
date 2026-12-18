"""Intercambio, integridad positiva y negativa, corte de energía, migración y reapertura."""

import hashlib
import json
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest

from heladeria.aplicacion.horarios import Edicion, Fijacion, SolicitudConfirmacion
from heladeria.dominio.configuracion import Solicitud, TipoSolicitud, Tramo
from heladeria.dominio.francos import Casilla, EstadoCasilla as E
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.infraestructura import base, recuperacion
from heladeria.infraestructura.agenda import abrir_agenda
from heladeria.infraestructura.intercambio import LIMITE_JSON
from heladeria.infraestructura.recuperacion import huella

LUNES = date(2030, 4, 1)
MARTES = LUNES + timedelta(days=1)
MIERCOLES = MARTES + timedelta(days=1)
A = Persona("Demo Sol", Rol.EMPLEADO, LUNES, id="a")
B = Persona("Demo Sol", Rol.PROPIETARIO, LUNES, id="b")


def reloj():
    return datetime(2030, 3, 25, 12, tzinfo=UTC)


def escribir(ruta, datos):
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    return ruta


def editar(agenda, *ediciones):
    b = agenda.abrir_borrador()
    return agenda.autosalvar(b.id, b.generacion, *ediciones)


def datos_publicados(agenda):
    agenda.alta(A)
    agenda.alta(B)
    uno = Intervalo(minuto_local(LUNES, time(12)), minuto_local(LUNES, time(16)))
    dos = Intervalo(minuto_local(LUNES, time(20)), minuto_local(MARTES, time(1)))
    trabajo = Casilla(A.id, LUNES, E.TRABAJO, A.jornada(LUNES, (uno, dos)))
    clave = A.id, LUNES
    b = editar(agenda, Edicion.casilla(trabajo), Edicion(clave, Fijacion(clave, uno)),
               Edicion.casilla(Casilla(B.id, LUNES, E.SIN_ASIGNAR)))
    r1 = agenda.confirmar(SolicitudConfirmacion("dia1", b.id, b.generacion, LUNES, MARTES))
    b = editar(agenda, Edicion.casilla(Casilla(A.id, MARTES, E.FRANCO_ROTATIVO)),
               Edicion.casilla(Casilla(B.id, MARTES, E.AUSENCIA)))
    r2 = agenda.confirmar(SolicitudConfirmacion("dia2", b.id, b.generacion, MARTES, MIERCOLES))
    borrador = editar(agenda, Edicion.casilla(Casilla(A.id, MARTES, E.AUSENCIA)))
    config = agenda.configuracion
    config.editar_persona(config.leer(MARTES).estado, replace(B, hasta=MIERCOLES))
    with agenda.almacen.transaccion():
        datos = agenda.almacen.datos(agenda.almacen.estado().configuracion)
        agenda.almacen.guardar_datos(replace(datos, solicitudes=(
            Solicitud(A.id, MIERCOLES, TipoSolicitud.AUSENCIA, fuente="PRIVADO-DEMO"),
            Solicitud(B.id, LUNES, TipoSolicitud.COMPROMISO, Tramo("12:00", "15:00")),
        )))
    return r1, r2, borrador


def test_T22_T40_restauracion_en_dos_instalaciones_y_recuperacion_previa(tmp_path):
    origen = tmp_path / "Local de prueba Á"
    otro = tmp_path / "Otro equipo"
    with abrir_agenda(origen, "DEMO", reloj=reloj) as a:
        r1, r2, borrador = datos_publicados(a)
        reflejo = huella(a.almacen.con)
        primera = a.archivos.semana(r1, LUNES)
        segunda = a.archivos.semana(r2, LUNES)
        ediciones = a.recuperar(borrador.id)
        copia = a.archivos.respaldar(tmp_path / "USB con tildes á")
        assert a.archivos.ultima_copia()
        config = a.archivos.guardar_configuracion(tmp_path / "config.json")
        texto = config.read_text(encoding="utf-8")
        assert all(cadena not in texto for cadena in ("PRIVADO-DEMO", r1, r2, borrador.id, "COMPROMISO"))
        a.alta(Persona("Posterior", Rol.EMPLEADO, MIERCOLES))
        alterada = huella(a.almacen.con)
        assert alterada != reflejo
        vista = a.archivos.previsualizar_copia(copia)
        assert vista.revision == r2 and huella(a.almacen.con) == alterada
        previa = a.archivos.restaurar(vista)
        assert huella(a.almacen.con) == reflejo
        with pytest.raises(ValueError, match="obsoleta"):
            a.archivos.restaurar(vista)
    with abrir_agenda(origen, "DEMO", reloj=reloj) as a:
        assert a.vigente()[0] == r2
        a.archivos.restaurar(a.archivos.previsualizar_copia(previa))
        assert huella(a.almacen.con) == alterada
    with abrir_agenda(otro, "DEMO", reloj=reloj) as b:
        b.archivos.restaurar(b.archivos.previsualizar_copia(copia))
    with abrir_agenda(otro, "DEMO", reloj=reloj) as b:
        assert huella(b.almacen.con) == reflejo
        assert b.archivos.semana(r1, LUNES) == primera
        assert b.archivos.semana(r2, LUNES) == segunda
        assert b.recuperar(borrador.id) == ediciones
        assert len(b.vigente()[1].fijaciones) == 1
        assert len(b.configuracion.leer(LUNES).solicitudes) == 2
        assert b.almacen.con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not b.almacen.con.execute("PRAGMA foreign_key_check").fetchall()
    with abrir_agenda(otro, "REAL", reloj=reloj) as a:
        for accion in (lambda: a.archivos.previsualizar_copia(copia),
                       lambda: a.archivos.previsualizar_configuracion(config, LUNES)):
            with pytest.raises(ValueError, match="modo"):
                accion()
        assert not a.configuracion.leer(LUNES).personas


def test_T22_intercambio_perfil_completo_sin_solicitudes_ni_historial(tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        a.configuracion.cargar_ejemplo(LUNES)
        original = a.configuracion.leer(LUNES)
        archivo = a.archivos.guardar_configuracion(tmp_path / "config.json")
        assert a.archivos.previsualizar_configuracion(archivo, LUNES).coincide
        with pytest.raises(FileExistsError):
            a.archivos.guardar_configuracion(archivo)
        datos = json.loads(archivo.read_bytes())
        datos["items"].reverse()
        assert a.archivos.previsualizar_configuracion(escribir(archivo, datos), LUNES).coincide
    with abrir_agenda(tmp_path / "destino", "DEMO", reloj=reloj) as a:
        vista = a.archivos.previsualizar_configuracion(archivo, LUNES)
        assert vista.cambios_reglas and len(vista.nuevas) == len(original.personas)
        assert not a.configuracion.leer(LUNES).personas
        revision = a.archivos.aplicar_configuracion(vista)
        assert a.archivos.aplicar_configuracion(vista) == revision
        copia = a.configuracion.leer(LUNES)
        assert (copia.personas, copia.perfil) == (original.personas, original.perfil)
        assert not copia.solicitudes and not copia.revision
        assert not a.vigente()[0] and not a.borradores()
        assert len(list(a.archivos.directorio.glob("pre-importacion-*.hhbackup"))) == 1
        with pytest.raises(ValueError, match="otro conjunto"):
            a.archivos.previsualizar_configuracion(archivo, LUNES)


def test_T22_T36_importacion_compara_y_preserva_historia(tmp_path, monkeypatch):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        _, revision, _ = datos_publicados(a)
        antes = huella(a.almacen.con)
        calendario = a.archivos.semana(revision, LUNES)
        archivo = a.archivos.guardar_configuracion(tmp_path / "config.json")
        datos = json.loads(archivo.read_bytes())
        perfil = next(i for i in datos["items"] if i["scopePersonId"] == A.id)
        perfil["value"]["displayName"] = "Demo Norte"
        vista = a.archivos.previsualizar_configuracion(escribir(archivo, datos), LUNES)
        assert vista.publicaciones == 2 and len(vista.modificadas) == 1
        assert huella(a.almacen.con) == antes
        with monkeypatch.context() as m:
            m.setattr(a.archivos, "_respaldo", lambda *_: (_ for _ in ()).throw(OSError("sin espacio")))
            with pytest.raises(OSError):
                a.archivos.aplicar_configuracion(vista)
        assert huella(a.almacen.con) == antes
        with monkeypatch.context() as m:
            def fallar(*args):
                raise OSError("fallo tras crear revisión")
            m.setattr("heladeria.infraestructura.intercambio._agregar_version", fallar)
            with pytest.raises(OSError):
                a.archivos.aplicar_configuracion(vista)
        assert huella(a.almacen.con) == antes
        perfil["value"]["displayName"] = "Demo Oeste"
        escribir(archivo, datos)
        with pytest.raises(ValueError, match="Cambió"):
            a.archivos.aplicar_configuracion(vista)
        assert huella(a.almacen.con) == antes
        a.archivos.aplicar_configuracion(a.archivos.previsualizar_configuracion(archivo, LUNES))
        assert a.archivos.semana(revision, LUNES) == calendario
        assert a.configuracion.leer(LUNES).personas[0].nombre == "Demo Oeste"
        assert len(a.configuracion.leer(LUNES).solicitudes) == 2


def test_T21_omision_no_es_baja_y_distinto_origen_no_fusiona(tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        a.alta(A)
        a.alta(B)
        archivo = a.archivos.guardar_configuracion(tmp_path / "config.json")
        datos = json.loads(archivo.read_bytes())
        datos["people"] = [{"id": B.id}]
        datos["items"] = [i for i in datos["items"] if i["scopePersonId"] == B.id]
        vista = a.archivos.previsualizar_configuracion(escribir(archivo, datos), MARTES)
        assert vista.omitidas == (A.distintivo,)
        with pytest.raises(ValueError, match="explícita"):
            a.archivos.aplicar_configuracion(vista)
        assert a.configuracion.leer(LUNES).personas == (A, B)
        a.archivos.aplicar_configuracion(vista, desactivar_omitidos=True)
        assert a.configuracion.leer(MARTES).personas == (replace(A, hasta=MARTES), B)


@pytest.mark.parametrize("cambio", [
    lambda d: d.update(formatVersion="2.0"),
    lambda d: d.update(people=d["people"]*2),
    lambda d: d.update(items=d["items"]*2),
    lambda d: d["items"][0].update(scopePersonId="ajeno"),
    lambda d: d["items"][0].update(kind="SCRIPT"),
    lambda d: d["items"][0].update(fromDate="2027-02-29"),
    lambda d: d["items"][0]["value"].update(extra="SQL"),
    lambda d: d["items"][0]["value"].update(active=1),
    lambda d: d["items"][0]["value"].update(displayName="\ud800"),
    lambda d: d["items"][0].update(untilDateExclusive="2021-01-01"),
])
def test_T36_rechazar_incompatibilidades_sin_activar(tmp_path, cambio):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        a.alta(A)
        antes = huella(a.almacen.con)
        archivo = a.archivos.guardar_configuracion(tmp_path / "config.json")
        datos = json.loads(archivo.read_bytes())
        cambio(datos)
        with pytest.raises(ValueError):
            a.archivos.previsualizar_configuracion(escribir(archivo, datos), LUNES)
        assert antes == huella(a.almacen.con)


@pytest.mark.parametrize("texto,motivo", [
    (b'{"n":NaN}', "finitos"), (b'{"n":1,"n":2}', "duplicada"), (b'[' * 41, "niveles"),
    (None, "tamaño"), (b'{"v":"\xff"}', "utf-8"),
])
def test_json_no_admisible(tmp_path, texto, motivo):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        archivo = tmp_path / "datos.json"
        archivo.write_bytes(texto or b" " * (LIMITE_JSON+1))
        with pytest.raises(ValueError, match=motivo):
            a.archivos.previsualizar_configuracion(archivo, LUNES)


def test_T36_T38_rotar_solo_diarias_despues_de_verificar_y_permitir_desactivar(tmp_path, monkeypatch):
    instantes = [reloj()]
    with abrir_agenda(tmp_path, "DEMO", reloj=lambda: instantes[0]) as a:
        archivos = a.archivos
        archivos.programar(2, 1)
        a.alta(A)
        primera = archivos.respaldar_si_corresponde()
        manual = archivos.respaldar(archivos.directorio)
        a.alta(B)
        instantes[0] += timedelta(days=1)
        assert archivos.respaldar_si_corresponde() is None
        instantes[0] += timedelta(days=1)
        with monkeypatch.context() as m:
            def retiro(*args, **kwargs):
                raise OSError("destino retirado")
            m.setattr("heladeria.infraestructura.respaldo.os.fsync", retiro)
            with pytest.raises(RuntimeError, match="automática"):
                archivos.respaldar_si_corresponde()
            assert primera.exists() and manual.exists()
        ultima = archivos.respaldar_si_corresponde()
        assert ultima.exists() and not primera.exists() and manual.exists()
        instantes[0] += timedelta(days=2)
        assert archivos.respaldar_si_corresponde() is None
        ultima.write_bytes(b"archivo roto")
        assert archivos.respaldar_si_corresponde().exists()
        archivos.programar(0, 2)
        a.abrir_borrador()
        instantes[0] += timedelta(days=10)
        assert archivos.respaldar_si_corresponde() is None


@pytest.mark.parametrize("caso", ["sha", "zip", "ruta", "enlace", "fk", "catalogo", "version", "estado"])
def test_T36_copia_alterada_no_se_admite(tmp_path, caso):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        a.alta(A)
        antes = huella(a.almacen.con)
        origen = a.archivos.respaldar(tmp_path)
        archivo = tmp_path / "corrupta.hhbackup"
        with ZipFile(origen) as paquete:
            manifiesto = json.loads(paquete.read("manifest.json"))
            contenido = paquete.read("schedule.sqlite")
        if caso in ("fk", "catalogo"):
            db = tmp_path / "otra.sqlite"
            db.write_bytes(contenido)
            with closing(sqlite3.connect(db)) as con:
                if caso == "fk":
                    con.execute("UPDATE app_state SET config_head_id='ajena'")
                else:
                    con.execute("CREATE VIEW control AS SELECT 1")
                con.commit()
            contenido = db.read_bytes()
            manifiesto.update(sizeBytes=len(contenido), sha256=hashlib.sha256(contenido).hexdigest())
        elif caso == "sha":
            manifiesto["sha256"] = "0" * 64
        elif caso == "estado":
            manifiesto["inputEpoch"] += 1
        elif caso == "version":
            manifiesto["schemaVersion"] = 999
        with ZipFile(archivo, "w") as paquete:
            paquete.writestr("manifest.json", json.dumps(manifiesto))
            miembro = ZipInfo("schedule.sqlite")
            if caso == "enlace":
                miembro.create_system = 3
                miembro.external_attr = (stat.S_IFLNK | 0o700) << 16
            paquete.writestr(miembro, contenido)
            if caso == "ruta":
                paquete.writestr("../afuera", "nada")
        if caso == "zip":
            archivo.write_bytes(archivo.read_bytes()[:-32])
        with pytest.raises(ValueError):
            a.archivos.previsualizar_copia(archivo)
        assert huella(a.almacen.con) == antes and not (tmp_path / "afuera").exists()


def test_T36_reintento_y_corte_real_antes_de_retirar_la_marca(tmp_path):
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        a.alta(A)
        copia = a.archivos.respaldar(tmp_path)
        vieja = a.archivos.previsualizar_copia(copia)
        a.alta(B)
        with pytest.raises(ValueError, match="obsoleta"):
            a.archivos.restaurar(vieja)
        assert a.configuracion.leer(LUNES).personas == (A, B)
    programa = """
import os, sys
from pathlib import Path
from heladeria.infraestructura import recuperacion
from heladeria.infraestructura.agenda import abrir_agenda
with abrir_agenda(Path(sys.argv[1]), "DEMO") as a:
    recuperacion.resolver_interrupcion = lambda *args: os._exit(65)
    a.archivos.restaurar(a.archivos.previsualizar_copia(Path(sys.argv[2])))
"""
    proceso = subprocess.run([sys.executable, "-c", programa, str(tmp_path), str(copia)],
                             capture_output=True, timeout=20)
    assert proceso.returncode == 65, proceso.stderr
    marca = tmp_path / "demo" / recuperacion.MARCA
    assert marca.exists()
    with abrir_agenda(tmp_path, "DEMO", reloj=reloj) as a:
        assert not marca.exists()
        assert a.configuracion.leer(LUNES).personas == (A,)
        [previa] = a.archivos.directorio.glob("pre-restauracion-*.hhbackup")
        a.archivos.restaurar(a.archivos.previsualizar_copia(previa))
        assert a.configuracion.leer(LUNES).personas == (A, B)


def test_T36_migracion_solo_sobre_copia_de_ensayo(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(base, "MIGRACIONES", base.MIGRACIONES[:3])
        with base.abrir_base(tmp_path, base.Modo.DEMO) as con:
            from heladeria.infraestructura.repositorios import guardar_persona
            guardar_persona(con, A)
        copia = base.crear_respaldo(base.ruta_base(tmp_path, base.Modo.DEMO), tmp_path)
    antes = copia.read_bytes()
    with abrir_agenda(tmp_path / "destino", "DEMO", reloj=reloj) as a:
        vista = a.archivos.previsualizar_copia(copia)
        assert vista.esquema == 3
        a.archivos.restaurar(vista)
        assert a.configuracion.leer(LUNES).personas == (A,)
        assert a.almacen.con.execute("PRAGMA user_version").fetchone()[0] == len(base.MIGRACIONES)
    assert antes == copia.read_bytes()
