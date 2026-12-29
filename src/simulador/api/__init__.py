"""La API del simulador: FastAPI sobre el mismo código que usan la CLI y el informe.

El reparto, de fuera adentro:

- ``rutas/``     un módulo por recurso. Traducen petición → caso de uso → modelo.
- ``modelos``    lo que entra y sale, en pydantic. De aquí sale el OpenAPI.
- ``errores``    en qué respuesta se convierte cada excepción del dominio.
- ``puertos``    por dónde lee y lanza backtests la API, en abstracto (ADR-0006).
- ``disco``      la implementación de hoy: el almacén, el catálogo y ``backtest.servicio``.
- ``dependencias`` quién construye lo que hay tras los puertos. Lo único que cambia en la fase 4.

Levantarla::

    uvicorn simulador.api.app:crear_app --factory --reload
"""
