"""Estrategia 2, persistencia: mañana será como hoy.

La previsión del día D son los precios de D-1, puestos sobre el calendario de D
por la hora del reloj (``trasladar``), y el programa es el mejor para esa
previsión (``optimizar``). Es la misma maquinaria que el oráculo con una
previsión en lugar de los precios reales: la diferencia entre las dos mide lo
que cuesta no conocer el futuro.

Con ``dias_atras=7`` la previsión es el mismo día de la semana anterior, que
recoge mejor los fines de semana.

Solo usa la foto, así que no puede mirar el futuro.
"""

from __future__ import annotations

from datetime import timedelta

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Decision
from simulador.dominio.foto import FotoMercado
from simulador.dominio.precios import trasladar
from simulador.estrategias.optimizador import optimizar


class Persistencia:
    """Optimiza sobre los precios de hace ``dias_atras`` días.

    Si ese día no está en la foto, usa el más reciente que tenga; si la foto no
    tiene ningún precio, no hace nada: mejor el reposo que inventar.
    """

    def __init__(self, dias_atras: int = 1) -> None:
        if dias_atras < 1:
            raise ValueError(f"dias_atras tiene que ser 1 o más: {dias_atras}")
        self.dias_atras = dias_atras
        self.nombre = "persistencia" if dias_atras == 1 else f"persistencia_{dias_atras}d"

    def decidir(self, foto: FotoMercado, bateria: Bateria) -> Decision:
        origen = foto.precios_de(foto.dia - timedelta(days=self.dias_atras))
        if origen is None and foto.precios:
            origen = foto.precios[-1]
        if origen is None:
            return Decision(programa=Programa.reposo(foto.dia))
        prevision = trasladar(origen, foto.dia)
        return Decision(programa=optimizar(foto.dia, prevision, bateria), prevision=prevision)
