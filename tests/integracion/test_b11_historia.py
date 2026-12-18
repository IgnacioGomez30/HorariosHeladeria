from datetime import UTC, date, datetime, timedelta
import pytest

from heladeria.aplicacion.horarios import ConflictoRevision, Edicion, SolicitudConfirmacion
from heladeria.dominio.francos import Casilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.infraestructura.agenda import abrir_agenda


def test_T13_T40_correccion_con_fuente_sustituye_sin_modificar_confirmado(tmp_path):
    dia = date(2027,1,2)
    ahora = datetime(2026,12,25,tzinfo=UTC)
    original = Casilla("A",dia,"ROTATING_OFF")
    correccion = Casilla("A",dia,"FIXED_OFF")
    with abrir_agenda(tmp_path,"DEMO",reloj=lambda: ahora) as agenda:
        agenda.alta(Persona("Demo Alba",Rol.EMPLEADO,dia,id="A"))
        b = agenda.abrir_borrador()
        b = agenda.autosalvar(b.id,b.generacion,Edicion.casilla(original))
        revision = agenda.confirmar(SolicitudConfirmacion("intento",b.id,b.generacion,dia,dia+timedelta(days=1)))
        estado = agenda.cargar_semana(dia).estado
        with pytest.raises(ValueError,match="terminadas"):
            agenda.corregir_historia(estado,correccion,"acta")
        ahora = datetime(2027,1,10,tzinfo=UTC)
        with pytest.raises(ValueError,match="constancia"):
            agenda.corregir_historia(estado,correccion," ")
        agenda.corregir_historia(estado,correccion,"acta A")
        with pytest.raises(ConflictoRevision):
            agenda.corregir_historia(estado,original,"otra")
        nuevo = agenda.cargar_semana(dia).estado
        assert nuevo.epoca == estado.epoca + 1
        agenda.corregir_historia(nuevo,correccion,"acta A")
        assert agenda.cargar_semana(dia).estado == nuevo
        agenda.corregir_historia(nuevo,Casilla("A",dia,"ABSENCE"),"acta B")
    with abrir_agenda(tmp_path,"DEMO",reloj=lambda: ahora) as agenda:
        assert agenda.historico(revision).casillas["A",dia] == original
        [efectiva] = agenda.almacen.correcciones(revision).values()
        assert efectiva[0].estado.value == "ABSENCE"
