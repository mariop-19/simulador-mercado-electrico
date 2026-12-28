"""`GET /resultados`: los backtests ya guardados y lo que midió cada uno.

El listado da la ficha corta de cada ejecución, de la más reciente a la más
antigua. El detalle añade las reglas con las que se calculó y una fila de
métricas por estrategia: dos backtests solo se comparan si las reglas coinciden
(ADR-0001), así que van con el resultado y no aparte.

El nombre de la ejecución llega en la URL y lo resuelve el lector contra la
lista de lo guardado, no construyendo una ruta con él (ADR-0006).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from simulador.api.dependencias import Resultados as LectorDeResultados
from simulador.api.errores import RESPUESTAS_DE_ERROR
from simulador.api.modelos import Ejecucion, EjecucionResumen, Metricas, Resultado

router = APIRouter(prefix="/resultados", tags=["resultados"])

Nombre = Annotated[
    str,
    Path(
        description="El nombre de la ejecución, tal como lo da `GET /resultados`.",
        examples=["20261213T105803Z_2025-10-01_2026-12-12"],
    ),
]


@router.get("", summary="Los backtests guardados")
def resultados(lector: LectorDeResultados) -> list[EjecucionResumen]:
    """De la ejecución más reciente a la más antigua."""
    return [EjecucionResumen.model_validate(ficha) for ficha in lector.ejecuciones()]


@router.get(
    "/{nombre}", summary="Un backtest guardado y sus métricas", responses=RESPUESTAS_DE_ERROR
)
def resultado(lector: LectorDeResultados, nombre: Nombre) -> Resultado:
    return Resultado(
        ejecucion=Ejecucion.model_validate(lector.ejecucion(nombre)),
        metricas=[Metricas.desde(m) for m in lector.metricas(nombre)],
    )
