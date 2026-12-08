"""Los precios de un día puestos sobre el calendario del mercado (ADR-0002).

Cada fuente publica con su propia granularidad, y no siempre es la del mercado.
ESIOS y REData dan los días de enero a septiembre de 2025 en 96 cuartos de hora,
pero entonces el mercado casaba por horas: cada hora aparece cuatro veces con el
mismo precio. Si el simulador usara esos cuartos tal cual, las estrategias
podrían cambiar de orden cada 15 minutos en un mercado donde no se podía.

``al_calendario`` pone los precios de una fuente sobre los periodos del mercado
de ``dominio.calendario``:

- Si la fuente ya tiene la granularidad del mercado, el resultado es el mismo.
- Si es más fina (cuartos en un mercado horario), agrupa los periodos de la
  fuente que caen dentro de cada periodo del mercado, y exige que todos tengan
  **el mismo precio**. No promedia: si los precios de una hora no son iguales,
  los datos no son lo que se cree y es mejor fallar.
- Si es más gruesa (horas en un mercado de cuartos), no se puede repartir sin
  inventar precios, y también falla.

Es una función pura: no lee ficheros ni sabe de ninguna fuente. El almacén la
usa para servir los precios de un día (``Almacen.precios_del_dia``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from simulador.dominio.calendario import Periodo, periodos_del_dia
from simulador.dominio.canonico import HORA_PENINSULAR, Punto, cubre_el_dia

# Diferencia máxima entre los precios que se agrupan en un mismo periodo. Son el
# mismo número publicado varias veces, así que deberían ser idénticos; el margen
# solo cubre el redondeo de leer un decimal como número de coma flotante.
TOLERANCIA_AGRUPADO = 1e-9


class ErrorDePrecios(Exception):
    """Los precios de un día no se pueden usar en el simulador."""


class SinPrecios(ErrorDePrecios):
    """No hay precios de ese día, o no de esa zona."""


class NoCubreElDia(ErrorDePrecios):
    """Los periodos guardados dejan huecos, se repiten o no llegan de 00:00 a 24:00."""


class NoEncajaEnElCalendario(ErrorDePrecios):
    """Los periodos de la fuente no se pueden agrupar en los del mercado."""


@dataclass(frozen=True)
class PreciosDia:
    """Los precios de un día, uno por periodo del mercado.

    Atributos:
        dia: el día peninsular.
        periodos: los periodos del mercado, en orden (``periodos_del_dia``).
        valores: el precio de cada periodo, en el mismo orden.
        agrupado: si la fuente traía periodos más cortos que los del mercado y
            se han agrupado.
    """

    dia: date
    periodos: tuple[Periodo, ...]
    valores: tuple[float, ...]
    agrupado: bool = False

    def __post_init__(self) -> None:
        if len(self.periodos) != len(self.valores):
            raise ValueError(
                f"{len(self.periodos)} periodos y {len(self.valores)} valores: tiene que "
                "haber un precio por periodo"
            )


def al_calendario(dia: date, puntos: Sequence[Punto]) -> PreciosDia:
    """Pone los precios de una fuente sobre los periodos del mercado de ``dia``.

    Args:
        dia: el día peninsular.
        puntos: los periodos de la fuente ese día, en cualquier orden. Vale
            cualquier objeto con ``inicio``, ``duracion`` y ``valor``, también
            las filas de ``DataFrame.itertuples()``.

    Raises:
        NoCubreElDia: si los puntos no cubren el día entero sin huecos ni repetidos.
        NoEncajaEnElCalendario: si un punto es más largo que el periodo del
            mercado o cruza su frontera, o si los puntos agrupados en un mismo
            periodo no tienen el mismo precio.
    """
    if not cubre_el_dia(dia, puntos):
        raise NoCubreElDia(
            f"Los {len(puntos)} periodos del {dia} no cubren el día entero sin huecos ni repetidos"
        )

    periodos = periodos_del_dia(dia)
    ordenados = sorted(puntos, key=lambda p: p.inicio)
    valores = []
    agrupado = False
    i = 0
    for periodo in periodos:
        # Los puntos cubren el día sin huecos (comprobado arriba), así que los de
        # este periodo son los siguientes de la lista hasta llegar a su fin.
        dentro = []
        while i < len(ordenados) and ordenados[i].inicio < periodo.fin:
            punto = ordenados[i]
            if punto.inicio + punto.duracion > periodo.fin:
                raise NoEncajaEnElCalendario(
                    f"El {dia}, la fuente trae periodos de {_texto(punto.duracion)} y el "
                    f"mercado los tiene de {_texto(periodo.duracion)}: no se pueden repartir "
                    "sin inventar precios"
                )
            dentro.append(float(punto.valor))
            i += 1
        if max(dentro) - min(dentro) > TOLERANCIA_AGRUPADO:
            hora = periodo.inicio.astimezone(HORA_PENINSULAR).isoformat(timespec="minutes")
            distintos = ", ".join(f"{v:.2f}" for v in dentro)
            raise NoEncajaEnElCalendario(
                f"El periodo de {hora} junta precios distintos ({distintos}): no son una "
                "hora repetida en cuartos"
            )
        agrupado = agrupado or len(dentro) > 1
        valores.append(dentro[0])

    return PreciosDia(dia=dia, periodos=periodos, valores=tuple(valores), agrupado=agrupado)


def _texto(duracion: timedelta) -> str:
    """``15 min`` o ``1 h``, para los mensajes."""
    minutos = int(duracion.total_seconds() // 60)
    return f"{minutos // 60} h" if minutos % 60 == 0 else f"{minutos} min"
