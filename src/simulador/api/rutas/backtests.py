"""`POST /backtests`: lanzar un backtest y recibir su resultado.

La petición espera a que el cálculo termine, y por eso el rango va acotado
(ADR-0005): el histórico entero se lanza con ``simulador-backtest``, que no tiene
tope.

El endpoint es ``def`` y no ``async def`` a propósito: así FastAPI lo atiende fuera
del bucle de eventos y la API sigue respondiendo mientras dura el cálculo.
"""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from simulador.api.dependencias import Lanzador, Topes
from simulador.api.dependencias import Resultados as LectorDeResultados
from simulador.api.errores import RESPUESTAS_DE_ERROR, comprobar_rango
from simulador.api.modelos import PeticionDeBacktest, Resultado
from simulador.api.rutas.resultados import resultado
from simulador.backtest.servicio import ErrorDePeticion

ERROR_422 = status.HTTP_422_UNPROCESSABLE_CONTENT

router = APIRouter(tags=["backtests"])


@router.post(
    "/backtests",
    summary="Lanzar un backtest",
    status_code=status.HTTP_201_CREATED,
    response_description="El backtest, ya guardado, con sus métricas",
    responses={
        status.HTTP_201_CREATED: {
            "headers": {
                "Location": {
                    "description": "Dónde queda el resultado: `/resultados/{nombre}`.",
                    "schema": {"type": "string"},
                }
            }
        },
        ERROR_422: RESPUESTAS_DE_ERROR[ERROR_422],
    },
)
def lanzar_backtest(
    peticion: PeticionDeBacktest,
    lanzador: Lanzador,
    lector: LectorDeResultados,
    topes: Topes,
    respuesta: Response,
) -> Resultado:
    """Simula las estrategias con los precios ya descargados y guarda el resultado.

    La respuesta llega cuando el cálculo termina: unos segundos por mes simulado. Los
    backtests corren de uno en uno, así que si hay otro en marcha, espera a que acabe.
    El rango es de 92 días como mucho, salvo que el servidor tenga otro tope.

    Los días sin precios no se simulan y salen en `ejecucion.dias_sin_precios`. Si no
    se puede simular ninguno, la respuesta es un 422 y no se guarda nada.
    """
    comprobar_rango(peticion.inicio, peticion.fin, topes.dias_max_backtest, ("inicio", "fin"))
    if peticion.dias_de_historia > topes.dias_max_historia:
        raise ErrorDePeticion(
            f"Se piden {peticion.dias_de_historia} días de historia y el máximo por petición "
            f"es {topes.dias_max_historia}"
        )
    nombre = lanzador.lanzar(
        inicio=peticion.inicio,
        fin=peticion.fin,
        estrategias=peticion.estrategias,
        fuente=str(peticion.fuente),
        zona=peticion.zona,
        dias_de_historia=peticion.dias_de_historia,
    )
    respuesta.headers["Location"] = f"/resultados/{nombre}"
    # Se lee lo guardado en vez de usar lo que hay en memoria: así la respuesta es,
    # por construcción, la misma que dará ``GET /resultados/{nombre}``.
    return resultado(lector, nombre)
