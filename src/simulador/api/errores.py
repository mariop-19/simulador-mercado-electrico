"""Los errores de la API: una forma única de contarlos.

Todas las respuestas de error tienen el mismo cuerpo —un código estable para el
cliente y una frase para quien lo lee— incluidas las que genera FastAPI al
validar los parámetros. Los endpoints no construyen ``HTTPException``: dejan
subir la excepción y aquí se decide en qué se convierte.
"""

from __future__ import annotations

from datetime import date

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from simulador.api.modelos import Error
from simulador.api.puertos import SinEjecucion


class RangoInvalido(ValueError):
    """El rango de días pedido está al revés o pasa del tope (ADR-0005)."""


def comprobar_rango(desde: date, hasta: date, maximo: int) -> None:
    """Comprueba que el rango va hacia delante y no pasa de ``maximo`` días.

    Raises:
        RangoInvalido: con el tope y lo que se ha pedido, para que el cliente
            sepa cómo partir la petición.
    """
    if hasta < desde:
        raise RangoInvalido(f"hasta ({hasta}) es anterior a desde ({desde})")
    dias = (hasta - desde).days + 1
    if dias > maximo:
        raise RangoInvalido(
            f"El rango pedido son {dias} días y el máximo por petición es {maximo}. "
            "Parte la petición en varios tramos."
        )


# Las respuestas de error que se documentan en el OpenAPI de cada endpoint.
RESPUESTAS_DE_ERROR: dict[int | str, dict] = {
    status.HTTP_404_NOT_FOUND: {"model": Error, "description": "No existe lo que se pide"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": Error,
        "description": "La petición no se puede atender tal como viene",
    },
}


# El código de error de las respuestas que genera el propio framework.
CODIGOS_DEL_FRAMEWORK = {
    status.HTTP_404_NOT_FOUND: "no_encontrado",
    status.HTTP_405_METHOD_NOT_ALLOWED: "metodo_no_permitido",
}


def registrar_manejadores(app: FastAPI) -> None:
    """Enseña a la aplicación en qué respuesta se convierte cada excepción."""

    @app.exception_handler(SinEjecucion)
    async def _sin_ejecucion(peticion: Request, error: SinEjecucion) -> JSONResponse:
        return _respuesta(status.HTTP_404_NOT_FOUND, "no_encontrado", error)

    @app.exception_handler(RangoInvalido)
    async def _rango_invalido(peticion: Request, error: RangoInvalido) -> JSONResponse:
        return _respuesta(status.HTTP_422_UNPROCESSABLE_CONTENT, "rango_invalido", error)

    @app.exception_handler(RequestValidationError)
    async def _parametros(peticion: Request, error: RequestValidationError) -> JSONResponse:
        """Lo que FastAPI rechaza al validar, con el cuerpo de esta API."""
        detalle = "; ".join(
            f"{'.'.join(str(parte) for parte in fallo['loc'][1:])}: {fallo['msg']}"
            for fallo in error.errors()
        )
        return _respuesta(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "parametros_invalidos",
            detalle or "la petición no es válida",
        )

    @app.exception_handler(HTTPException)
    async def _del_framework(peticion: Request, error: HTTPException) -> JSONResponse:
        """Una ruta que no existe o un método que no toca, con el cuerpo de esta API."""
        return _respuesta(
            error.status_code,
            CODIGOS_DEL_FRAMEWORK.get(error.status_code, "error"),
            error.detail,
            cabeceras=error.headers,
        )


def _respuesta(
    codigo: int, error: str, detalle: object, cabeceras: dict | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=codigo,
        content=Error(error=error, detalle=str(detalle)).model_dump(),
        headers=cabeceras,
    )
