"""La aplicación FastAPI: monta los routers y los manejadores de error.

Es una factoría y no una variable de módulo porque así se puede crear una
aplicación por test, con sus propios lectores inyectados, sin que una prueba
arrastre la configuración de la anterior::

    uvicorn simulador.api.app:crear_app --factory

La documentación interactiva queda en ``/docs`` y el OpenAPI en
``/openapi.json``, los dos de serie.
"""

from __future__ import annotations

from fastapi import FastAPI

from simulador.api.dependencias import configuracion
from simulador.api.errores import registrar_manejadores
from simulador.api.rutas import backtests, estrategias, precios, resultados, salud
from simulador.api.version import VERSION

DESCRIPCION = """
Simulador de trading de una batería virtual en el mercado diario español (MIBEL).

Sirve los precios descargados, el catálogo de estrategias y los backtests, y permite
lanzar uno nuevo. Las reglas del juego están en los ADR del repositorio: el % de captura
frente a un oráculo (ADR-0001), los precios de ESIOS (ADR-0002), la foto congelada al
cierre (ADR-0003) y el modelo de batería (ADR-0004).
"""


def crear_app() -> FastAPI:
    """Construye la aplicación.

    Lee la configuración al arrancar, para que un fichero roto se vea al
    levantar la API y no en mitad de una petición.

    Raises:
        ErrorDeConfiguracion: si ``config/simulador.toml`` no existe o no vale.
    """
    configuracion()

    app = FastAPI(
        title="Simulador del mercado eléctrico",
        summary="Precios, estrategias y backtests de una batería virtual en MIBEL.",
        description=DESCRIPCION,
        version=VERSION,
        license_info={"name": "MIT", "identifier": "MIT"},
    )
    registrar_manejadores(app)
    for modulo in (salud, precios, estrategias, resultados, backtests):
        app.include_router(modulo.router)
    return app
