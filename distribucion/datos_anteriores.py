"""Crea una revisión sintética con el código de la versión anterior."""

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
import sys

from heladeria.aplicacion.horarios import Edicion, SolicitudConfirmacion
from heladeria.dominio.francos import Casilla, EstadoCasilla
from heladeria.dominio.personas import Persona, Rol
from heladeria.dominio.tiempo import Intervalo, minuto_local
from heladeria.infraestructura.agenda import abrir_agenda


def preparar(raiz: Path) -> str:
    dia = date(2030, 4, 1)
    siguiente = dia + timedelta(days=1)
    reloj = lambda: datetime(2030, 4, 1, 4, tzinfo=UTC)
    with abrir_agenda(raiz, "DEMO", reloj=reloj) as agenda:
        persona = Persona("Demo A", Rol.EMPLEADO, dia)
        agenda.alta(persona)
        turno = Intervalo(minuto_local(dia, time(19)), minuto_local(siguiente, time(1)))
        casilla = Casilla(persona.id, dia, EstadoCasilla.TRABAJO, persona.jornada(dia, (turno,)))
        borrador = agenda.abrir_borrador()
        borrador = agenda.autosalvar(borrador.id, borrador.generacion, Edicion.casilla(casilla))
        return agenda.confirmar(SolicitudConfirmacion("ensayo-actualizacion", borrador.id, borrador.generacion,
                                                       dia, siguiente))


if __name__ == "__main__":
    import heladeria

    raiz_codigo = Path(sys.argv[2]).resolve()
    if not Path(heladeria.__file__).resolve().is_relative_to(raiz_codigo / "src"):
        raise SystemExit("La preparación debe usar la versión B07.")
    print(preparar(Path(sys.argv[1])))
