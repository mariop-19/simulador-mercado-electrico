"""Las estrategias que se pueden elegir por su nombre en el backtest.

Cada entrada dice cómo se crea una estrategia. Reciben todas la función que lee
los precios reales, aunque solo el oráculo la usa: es su trampa declarada
(ADR-0003). Las demás solo verán la foto.

Añadir una estrategia es escribir su módulo y añadir aquí una línea.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date

from simulador.dominio.estrategia import Estrategia
from simulador.dominio.precios import PreciosDia
from simulador.estrategias.horario_fijo import HorarioFijo
from simulador.estrategias.oraculo import Oraculo
from simulador.estrategias.persistencia import Persistencia
from simulador.estrategias.reposo import Reposo

LectorDePrecios = Callable[[date], PreciosDia]

# En el orden en que salen en el resumen: el techo primero y el suelo al final.
ESTRATEGIAS: dict[str, Callable[[LectorDePrecios], Estrategia]] = {
    "oraculo": Oraculo,
    "persistencia": lambda leer_precios: Persistencia(),
    "horario_fijo": lambda leer_precios: HorarioFijo(),
    "reposo": lambda leer_precios: Reposo(),
}


def crear(nombres: Sequence[str], leer_precios: LectorDePrecios) -> list[Estrategia]:
    """Crea las estrategias de ``nombres``, en ese orden.

    Raises:
        KeyError: si algún nombre no está en el registro.
    """
    desconocidas = [n for n in nombres if n not in ESTRATEGIAS]
    if desconocidas:
        raise KeyError(
            f"Estrategias desconocidas: {', '.join(desconocidas)}. "
            f"Las que hay: {', '.join(ESTRATEGIAS)}"
        )
    return [ESTRATEGIAS[n](leer_precios) for n in nombres]
