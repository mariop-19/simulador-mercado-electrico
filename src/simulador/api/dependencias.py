"""De dónde lee la API y con qué topes: el único sitio que la fase 4 tendrá que tocar.

Los endpoints no construyen lectores ni lanzadores: los reciben (ADR-0006). Aquí se
decide cuál les llega, y es lo que cambiará cuando los precios vivan en DynamoDB. Los tests
cambian la decisión con ``app.dependency_overrides``, sin tocar los endpoints ni
el disco.

Los ajustes y la configuración se leen una sola vez por proceso: son ficheros que
no cambian mientras la API está levantada.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from simulador.api.disco import BacktestsEnDisco, PreciosEnDisco, ResultadosEnDisco
from simulador.api.puertos import LanzadorDeBacktests, LectorDePrecios, LectorDeResultados
from simulador.config import Ajustes, Configuracion, ParametrosApi, leer_configuracion


@lru_cache
def ajustes() -> Ajustes:
    """Dónde están los datos y los tokens (variables de entorno o ``.env``)."""
    return Ajustes()


@lru_cache
def configuracion() -> Configuracion:
    """Las reglas del simulador y los topes de la API (``config/simulador.toml``).

    Raises:
        ErrorDeConfiguracion: si el fichero no existe o no vale. ``crear_app`` la
            llama al arrancar para que eso se vea al levantar la API y no en
            mitad de una petición.
    """
    return leer_configuracion()


def topes() -> ParametrosApi:
    """Los límites de rango de los endpoints (ADR-0005)."""
    return configuracion().api


def lector_de_precios() -> LectorDePrecios:
    return PreciosEnDisco(ajustes().data_dir)


def lector_de_resultados() -> LectorDeResultados:
    return ResultadosEnDisco(ajustes().data_dir)


def lanzador_de_backtests() -> LanzadorDeBacktests:
    """Con la batería de la configuración: la misma con la que simula la CLI."""
    return BacktestsEnDisco(ajustes().data_dir, configuracion().bateria)


# Los tipos que anotan los parámetros de los endpoints. `Annotated[X, Depends(f)]`
# es la forma de FastAPI de decir «esto no viene de la petición, lo trae f».
Precios = Annotated[LectorDePrecios, Depends(lector_de_precios)]
Resultados = Annotated[LectorDeResultados, Depends(lector_de_resultados)]
Lanzador = Annotated[LanzadorDeBacktests, Depends(lanzador_de_backtests)]
Topes = Annotated[ParametrosApi, Depends(topes)]
