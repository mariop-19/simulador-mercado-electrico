"""El oráculo: la estrategia que hace trampa a propósito para marcar el 100 % (ADR-0001).

Conoce los precios reales del día D antes de decidir y busca con ellos el mejor
programa posible. Ninguna estrategia que juegue limpio puede superarlo, así que
su beneficio es la referencia del % de captura.

Es la única excepción a la regla de oro (ADR-0003): recibe los precios reales al
crearlo, por fuera de la foto. Por lo demás cumple el mismo contrato que el resto
y su programa pasa por la misma validación y la misma liquidación; si no, el
100 % no significaría «lo mejor que se puede hacer con esta batería».

Fuera del backtest no tiene sentido: en vivo, los precios de D no se conocen al
cierre.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from simulador.dominio.bateria import Bateria
from simulador.dominio.estrategia import Decision
from simulador.dominio.foto import FotoMercado
from simulador.dominio.precios import PreciosDia
from simulador.estrategias.optimizador import optimizar


class Oraculo:
    """Optimiza sobre los precios reales del día que programa.

    Args:
        leer_precios: da los precios reales de un día. El motor le pasa la misma
            función con la que liquida, así que el oráculo optimiza exactamente
            sobre los precios con los que se le paga.
    """

    nombre = "oraculo"

    def __init__(self, leer_precios: Callable[[date], PreciosDia]) -> None:
        self._leer_precios = leer_precios

    def decidir(self, foto: FotoMercado, bateria: Bateria) -> Decision:
        # La trampa: los precios de D, que ninguna otra estrategia puede ver.
        reales = self._leer_precios(foto.dia)
        return Decision(
            programa=optimizar(foto.dia, reales.valores, bateria),
            # Su «previsión» son los precios reales: error de previsión 0.
            prevision=reales.valores,
        )
