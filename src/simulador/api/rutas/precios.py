"""`GET /precios`: los precios ya guardados de un rango de días.

No descarga nada. Un día que no esté en el almacén simplemente no sale en la
respuesta, igual que hace el backtest: descargar es trabajo de la ingesta.

El rango es obligatorio y va acotado (ADR-0005): el histórico entero son más de
42.000 periodos, que no es una respuesta, es un volcado.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from simulador.api.dependencias import Precios as LectorDePrecios
from simulador.api.dependencias import Topes
from simulador.api.errores import RESPUESTAS_DE_ERROR, comprobar_rango
from simulador.api.modelos import Fuente, Precios
from simulador.backtest.servicio import SERIE_POR_FUENTE, ZONA_POR_DEFECTO

SERIE_DEL_PRECIO_SPOT = SERIE_POR_FUENTE[Fuente.esios]

router = APIRouter(tags=["precios"])


@router.get(
    "/precios",
    summary="Los precios guardados de un rango de días",
    responses=RESPUESTAS_DE_ERROR,
)
def precios(
    lector: LectorDePrecios,
    topes: Topes,
    desde: Annotated[date, Query(description="Primer día peninsular, incluido.")],
    hasta: Annotated[date, Query(description="Último día peninsular, incluido.")],
    fuente: Annotated[Fuente, Query(description="De dónde se descargaron.")] = Fuente.esios,
    serie: Annotated[
        str, Query(description="La serie dentro de la fuente; `600` es el precio spot.")
    ] = SERIE_DEL_PRECIO_SPOT,
    zona: Annotated[str, Query(description="Zona de precio.")] = ZONA_POR_DEFECTO,
) -> Precios:
    """Los días son peninsulares y los instantes van en UTC.

    Por eso el primer periodo del 1 de septiembre empieza a las 22:00 UTC del 31 de
    agosto: son las 00:00 en la península. En invierno la diferencia es de una hora.

    El rango es de 31 días como mucho, salvo que el servidor tenga otro tope. Los días
    que no estén descargados no salen.
    """
    comprobar_rango(desde, hasta, topes.dias_max_precios)
    return Precios.desde(lector.precios(str(fuente), serie, zona, desde, hasta))
