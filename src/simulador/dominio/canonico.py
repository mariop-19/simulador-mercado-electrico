"""Modelo canónico de datos: la forma única en que se guardan las series de todas las fuentes.

Cada fuente (REData, ESIOS, ENTSO-E…) llega con su propio formato, pero todas se
convierten a esta tabla antes de guardarse. Así el simulador lee siempre lo
mismo, venga de donde venga. Una fila por periodo, con siete columnas:

============  =========================  ==========================================
columna       tipo                       ejemplo
============  =========================  ==========================================
``fuente``    texto                      ``"redata"``
``serie``     texto                      ``"600"`` (el id de la serie en su fuente)
``zona``      texto                      ``"ES"``
``inicio``    instante en UTC (µs)       ``2026-11-26 23:00:00+00:00``
``duracion``  duración (µs)              ``15 min`` o ``1 h``
``valor``     número decimal             ``235.43``
``unidad``    texto                      ``"EUR/MWh"``
============  =========================  ==========================================

Todo se guarda en UTC y solo se pasa a hora peninsular para mostrarlo o para
decidir a qué día pertenece un periodo. Un "día" del mercado es siempre un día
peninsular: va de las 00:00 a las 24:00 de Madrid y dura 23, 24 o 25 horas.

Este módulo define qué significa cada dato y no depende de ninguna librería de
tablas. Cómo se escribe en Parquet es cosa del almacén de disco
(``ingesta.tablas``).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

# Hora oficial de la España peninsular, con sus cambios de hora.
HORA_PENINSULAR = ZoneInfo("Europe/Madrid")


class Punto(Protocol):
    """Un periodo de una serie: cuándo empieza, cuánto dura y qué valor tiene.

    Es un ``Protocol``: vale cualquier objeto con estos tres atributos, sin
    heredar de nada. Así el dominio no depende de los modelos de cada fuente
    (``PuntoPrecio`` de ``ingesta.comun`` lo cumple sin saberlo).
    """

    @property
    def inicio(self) -> datetime: ...
    @property
    def duracion(self) -> timedelta: ...
    @property
    def valor(self) -> float: ...


# --- El día peninsular ------------------------------------------------------


def dia_peninsular(instante: datetime) -> date:
    """El día peninsular de un instante: las 23:00 UTC en invierno ya son del día siguiente."""
    return instante.astimezone(HORA_PENINSULAR).date()


def limites_del_dia(dia: date) -> tuple[datetime, datetime]:
    """Las 00:00 y las 24:00 peninsulares de ``dia``, expresadas en UTC."""
    inicio = datetime.combine(dia, time(), tzinfo=HORA_PENINSULAR)
    fin = datetime.combine(dia + timedelta(days=1), time(), tzinfo=HORA_PENINSULAR)
    return inicio.astimezone(UTC), fin.astimezone(UTC)


def duracion_del_dia(dia: date) -> timedelta:
    """Lo que dura un día peninsular: 24 h, o 23 y 25 h los días de cambio de hora.

    Ojo: restar dos ``datetime`` con la misma ``ZoneInfo`` da la diferencia de
    reloj (siempre 24 h). Por eso ``limites_del_dia`` los pasa antes a UTC.
    """
    inicio, fin = limites_del_dia(dia)
    return fin - inicio


def cubre_el_dia(dia: date, puntos: Sequence[Punto]) -> bool:
    """Si los puntos cubren ``dia`` entero, de 00:00 a 24:00, sin huecos ni solapes.

    Cada periodo tiene que empezar justo donde acaba el anterior; el primero, a
    las 00:00 peninsulares, y el último tiene que acabar a las 24:00. Vale igual
    para días horarios y cuartohorarios, y para los de cambio de hora.
    """
    if not puntos:
        return False
    esperado, fin = limites_del_dia(dia)
    for punto in sorted(puntos, key=lambda p: p.inicio):
        if punto.inicio != esperado:
            return False
        esperado = punto.inicio + punto.duracion
    return esperado == fin
