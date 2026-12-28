"""`GET /estrategias`: el catálogo, tal y como lo ve el simulador.

Sale del registro (``estrategias.registro.ESTRATEGIAS``), que es la única lista
de estrategias del proyecto: la misma de la que salen las opciones del comando.
Así nadie tiene que acordarse de actualizar dos sitios al añadir una estrategia.
"""

from __future__ import annotations

from fastapi import APIRouter

from simulador.api.modelos import Estrategia
from simulador.estrategias.registro import ESTRATEGIAS

router = APIRouter(tags=["estrategias"])


@router.get("/estrategias", summary="Las estrategias que se pueden simular")
def estrategias() -> list[Estrategia]:
    """En el orden del catálogo: el techo primero y el suelo al final."""
    return [Estrategia.desde(entrada) for entrada in ESTRATEGIAS.values()]
