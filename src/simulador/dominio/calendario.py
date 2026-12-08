"""Calendario del mercado diario: qué periodos tiene cada día (ADR-0003).

El calendario sale de las reglas del mercado, no de los datos. Así se conoce de
antemano, sin mirar los precios del día, que es lo que necesita una estrategia
para entregar su programa antes de la hora de cierre.

Las reglas:

- Hasta el 30 de septiembre de 2025, el mercado diario casaba por **horas**.
- Desde el 1 de octubre de 2025, casa por **cuartos de hora**.
- Un día dura 24 horas, o 23 y 25 los de cambio de hora. Así que tiene 24, 23 o
  25 periodos horarios, o 96, 92 o 100 cuartos de hora.

Comprobado con los ficheros de OMIE, que publica cada día con los periodos del
mercado: el 30 de septiembre de 2025 trae 24 y el 1 de octubre, 96; el 29 de
marzo de 2026, 92, y el 25 de octubre de 2026, 100.

Ojo: las fuentes no siempre publican con esta granularidad. ESIOS y REData dan
los días de enero a septiembre de 2025 en cuartos de hora, repitiendo cuatro
veces el precio de cada hora (ADR-0002). ``dominio.precios`` los agrupa en los
periodos de este calendario.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from simulador.dominio.canonico import HORA_PENINSULAR, duracion_del_dia, limites_del_dia

# Primer día en que el mercado diario casa por cuartos de hora.
INICIO_CUARTOHORARIO = date(2025, 10, 1)

HORA = timedelta(hours=1)
CUARTO_DE_HORA = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class Periodo:
    """Un periodo del mercado: empieza en ``inicio`` (UTC) y dura ``duracion``."""

    inicio: datetime
    duracion: timedelta

    @property
    def fin(self) -> datetime:
        """Cuándo acaba el periodo, que es cuando empieza el siguiente."""
        return self.inicio + self.duracion

    @property
    def horas(self) -> float:
        """La duración en horas: 1.0 o 0.25. Pasa de MW a MWh (energía = potencia · horas)."""
        return self.duracion / HORA

    @property
    def inicio_peninsular(self) -> datetime:
        """El inicio en hora peninsular, para mostrarlo en los mensajes.

        Lleva el desfase (``+01:00`` o ``+02:00``), que es lo que distingue las
        dos 02:00 del día del cambio de hora de octubre.
        """
        return self.inicio.astimezone(HORA_PENINSULAR)


def duracion_de_los_periodos(dia: date) -> timedelta:
    """Lo que dura cada periodo del mercado ese día: una hora o un cuarto de hora."""
    return CUARTO_DE_HORA if dia >= INICIO_CUARTOHORARIO else HORA


def periodos_del_dia(dia: date) -> tuple[Periodo, ...]:
    """Los periodos del mercado de un día peninsular, en orden y en UTC.

    Se cuentan en UTC desde las 00:00 peninsulares, así que los días de cambio de
    hora salen solos: el 25 de octubre de 2026 tiene 100 cuartos y ningún
    instante repetido, aunque el reloj marque dos veces las 02:00.
    """
    duracion = duracion_de_los_periodos(dia)
    inicio, _ = limites_del_dia(dia)
    n = duracion_del_dia(dia) // duracion
    return tuple(Periodo(inicio + k * duracion, duracion) for k in range(n))
