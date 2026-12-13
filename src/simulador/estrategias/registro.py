"""El catálogo de estrategias: cuáles hay, qué hace cada una y cómo se crean.

Cada entrada dice tres cosas:

- **Cómo se crea.** Todas reciben la función que lee los precios reales, aunque
  solo el oráculo la usa: es su trampa declarada (ADR-0003). Las demás solo
  verán la foto.
- **Cómo se presenta.** Un nombre y una línea de descripción. Los usan la ayuda
  del comando y, en la fase 3, ``GET /estrategias``, así que no hay una segunda
  lista escrita a mano fuera del código que se quede atrás.
- **Qué métricas tienen sentido.** Una estrategia que no prevé precios no tiene
  error de previsión, y la que hace trampa es el techo del % de captura
  (ADR-0001).

Añadir una estrategia es escribir su módulo y añadir aquí una entrada.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from simulador.dominio.estrategia import Estrategia
from simulador.dominio.precios import PreciosDia
from simulador.estrategias.horario_fijo import HorarioFijo
from simulador.estrategias.oraculo import Oraculo
from simulador.estrategias.persistencia import Persistencia
from simulador.estrategias.reposo import Reposo

LectorDePrecios = Callable[[date], PreciosDia]


@dataclass(frozen=True)
class Entrada:
    """Una estrategia del catálogo: cómo se crea y cómo se cuenta.

    Atributos:
        nombre: con el que se elige. Es la clave del catálogo y el que lleva la
            estrategia creada.
        descripcion: una línea, la que se enseña a quien elige.
        preve_precios: si entrega una previsión de los precios del día, y por
            tanto tiene error de previsión (MAE).
        hace_trampa: si ve los precios reales del día que programa. Solo el
            oráculo, a propósito (ADR-0001): es el 100 % de captura.
        construir: crea la estrategia a partir del lector de precios reales.
    """

    nombre: str
    descripcion: str
    preve_precios: bool
    hace_trampa: bool
    construir: Callable[[LectorDePrecios], Estrategia]


# En el orden en que salen en el resumen: el techo primero y el suelo al final.
ESTRATEGIAS: dict[str, Entrada] = {
    entrada.nombre: entrada
    for entrada in (
        Entrada(
            nombre="oraculo",
            descripcion=(
                "Optimiza con los precios reales del día: hace trampa a propósito y marca el 100 %"
            ),
            preve_precios=True,
            hace_trampa=True,
            construir=Oraculo,
        ),
        Entrada(
            nombre="persistencia",
            descripcion="Supone que mañana tendrá los precios de hoy y optimiza sobre eso",
            preve_precios=True,
            hace_trampa=False,
            construir=lambda leer_precios: Persistencia(),
        ),
        Entrada(
            nombre="horario_fijo",
            descripcion="Carga de 11 a 15 y descarga de 19 a 23, sin mirar precios",
            preve_precios=False,
            hace_trampa=False,
            construir=lambda leer_precios: HorarioFijo(),
        ),
        Entrada(
            nombre="reposo",
            descripcion="No hace nada: el suelo, 0 €",
            preve_precios=False,
            hace_trampa=False,
            construir=lambda leer_precios: Reposo(),
        ),
    )
}


def crear(nombres: Sequence[str], leer_precios: LectorDePrecios) -> list[Estrategia]:
    """Crea las estrategias de ``nombres``, en ese orden.

    Raises:
        KeyError: si algún nombre no está en el catálogo.
    """
    desconocidas = [n for n in nombres if n not in ESTRATEGIAS]
    if desconocidas:
        raise KeyError(
            f"Estrategias desconocidas: {', '.join(desconocidas)}. "
            f"Las que hay: {', '.join(ESTRATEGIAS)}"
        )
    return [ESTRATEGIAS[n].construir(leer_precios) for n in nombres]
