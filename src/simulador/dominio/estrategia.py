"""El contrato que cumplen todas las estrategias, también el oráculo.

Una estrategia es cualquier objeto con un ``nombre`` y un método ``decidir`` que,
a partir de la foto del mercado y de la batería, devuelve una ``Decision``: el
programa del día D y, si la estrategia prevé precios, su previsión.

Es un ``Protocol``: una estrategia no hereda de nada, le basta con tener esos dos
atributos. Añadir una estrategia no obliga a tocar ningún otro fichero.

``decidir`` tiene que ser una función pura de la foto y de la batería: con la
misma foto, el mismo programa. Es lo que hace repetible el backtest.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.foto import FotoMercado


@dataclass(frozen=True)
class Decision:
    """Lo que entrega una estrategia para el día D.

    Atributos:
        programa: las órdenes de cada periodo.
        prevision: el precio que la estrategia esperaba en cada periodo de D, en
            €/MWh, o ``None`` si no prevé precios (como el horario fijo). Sirve
            para medir el error de previsión (ADR-0001); no cambia la liquidación.

    Raises:
        ValueError: si la previsión no tiene un precio por periodo.
    """

    programa: Programa
    prevision: tuple[float, ...] | None = None

    def __post_init__(self) -> None:
        if self.prevision is None:
            return
        object.__setattr__(self, "prevision", tuple(float(x) for x in self.prevision))
        if len(self.prevision) != len(self.programa.ordenes):
            raise ValueError(
                f"La previsión tiene {len(self.prevision)} precios y el programa "
                f"{len(self.programa.ordenes)} órdenes: tiene que haber uno por periodo"
            )


@runtime_checkable
class Estrategia(Protocol):
    """Lo que tiene que tener una estrategia para que el motor la ejecute."""

    nombre: str

    def decidir(self, foto: FotoMercado, bateria: Bateria) -> Decision:
        """El programa del día ``foto.dia``, a partir de lo que se sabía al cierre."""
        ...
