"""Composición offline del circuito manual con SQLite y fuentes tipadas."""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from sqlite3 import Error as ErrorSQLite

from heladeria.aplicacion.agenda import AgendaSemanal, ErrorPersistencia, PresentacionPublicada
from heladeria.aplicacion.configuracion import ConfiguracionLocal, DatosLocales
from heladeria.aplicacion.horarios import Calendario, Clave, ContextoManual, EstadoAlmacen, ResolverContexto
from heladeria.dominio.personas import Persona
from heladeria.dominio.tiempo import Intervalo, dia_civil
from heladeria.validacion import ReglasValidacion
from heladeria.validacion.cobertura import Cobertura, Demanda

from .archivos import ArchivosSQLite
from .base import ErrorBase, Modo, abrir_base
from .horarios import HorariosSQLite
from .configuracion import PerfilSQLite
from .repositorios import guardar_persona


_PENDIENTES_REAL = (
    "Calendario del local y demanda de cobertura por franja.",
    "Patrones y disponibilidad por persona, y compromisos de apoyo.",
    "Perfil laboral verificado, descanso, cupos y excepciones.",
    "Horario de contexto necesario en los bordes del período.",
)


class AgendaSQLite(PerfilSQLite, HorariosSQLite):
    @contextmanager
    def transaccion(self) -> Iterator[None]:
        try:
            with super().transaccion():
                yield
        except ErrorSQLite as exc:
            raise ErrorPersistencia("No se pudo completar la operación en el almacén local. Reintentá.") from exc

    def alta_persona(self, persona: Persona) -> str:
        return guardar_persona(self.con, persona)

    def presentacion(self, revision: str, clave: Clave) -> PresentacionPublicada | None:
        dato = self.presentado(revision, *clave)
        if dato is None:
            return None
        asignacion, origen = dato
        return PresentacionPublicada(
            asignacion.casilla, asignacion.etiqueta_visible, asignacion.rol, origen, asignacion.desfases,
        )


def _perfil_demo(desde: date, hasta: date) -> ContextoManual:
    """Ejemplo libre de demanda y restricciones personales, solo para demostración."""
    ventana = Intervalo(dia_civil(desde).inicio, dia_civil(hasta).inicio)
    cobertura = Cobertura(ventana, (Demanda("cobertura-demo", desde, ventana, 0, 0, 0, 0),), True)
    return ContextoManual(ReglasValidacion(cobertura=(cobertura,)), True)


@contextmanager
def abrir_agenda(
    raiz: Path, modo: Modo | str, *, reloj: Callable[[], datetime] | None = None,
    resolver_demo: ResolverContexto | None = None,
) -> Iterator[AgendaSemanal]:
    modo = Modo(modo)
    if modo is Modo.REAL and resolver_demo is not None:
        raise ValueError("El perfil sintético requiere el almacén de demostración.")
    with ExitStack() as pila:
        try:
            con = pila.enter_context(abrir_base(raiz, modo))
        except (ErrorBase, ErrorSQLite, OSError) as exc:
            raise ErrorPersistencia(
                "No se pudo abrir el almacén. Comprobá que otra instancia no lo esté usando "
                "y que la carpeta de datos esté disponible."
            ) from exc

        def resolver(estado: EstadoAlmacen, desde: date, hasta: date, calendario: Calendario) -> ContextoManual:
            if resolver_demo is not None:
                return resolver_demo(estado, desde, hasta, calendario)
            if modo is Modo.REAL or agenda.almacen.datos(estado.configuracion) != DatosLocales():
                return agenda.configuracion.resolver_manual(estado, desde, hasta, calendario)
            if agenda.almacen.otras_reglas(estado.configuracion):
                return ContextoManual(None, True)
            return _perfil_demo(desde, hasta)

        agenda = AgendaSemanal(
            AgendaSQLite(con), resolver, reloj if reloj is not None else lambda: datetime.now(UTC),
            modo=modo.value, pendientes_configuracion=_PENDIENTES_REAL if modo is Modo.REAL else (),
        )
        agenda.archivos = ArchivosSQLite(agenda, raiz, con)
        agenda.configuracion = ConfiguracionLocal(agenda.almacen, modo is Modo.DEMO, agenda.hoy)
        yield agenda
