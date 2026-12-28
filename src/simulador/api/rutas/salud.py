"""`GET /salud`: la API responde.

No toca datos a propósito: dice que el proceso está vivo, no que haya precios
descargados. La usa el ``HEALTHCHECK`` del contenedor y, en la fase 5, lo que
vigile la Lambda.
"""

from __future__ import annotations

from fastapi import APIRouter

from simulador.api.modelos import Salud
from simulador.api.version import VERSION

router = APIRouter(tags=["salud"])


@router.get("/salud", summary="La API está viva")
def salud() -> Salud:
    return Salud(estado="ok", version=VERSION)
