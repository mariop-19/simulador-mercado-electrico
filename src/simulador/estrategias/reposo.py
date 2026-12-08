"""La estrategia que no hace nada: todas las órdenes a cero, todos los días.

Gana 0 € siempre. Sirve de suelo en el informe: una estrategia que gana menos
que el reposo pierde dinero. Y es la más sencilla que cumple el contrato, así
que es la que usan los tests del camino foto → decisión → liquidación.
"""

from __future__ import annotations

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Decision
from simulador.dominio.foto import FotoMercado


class Reposo:
    """No carga ni descarga nunca."""

    nombre = "reposo"

    def decidir(self, foto: FotoMercado, bateria: Bateria) -> Decision:
        return Decision(programa=Programa.reposo(foto.dia))
