"""La API del simulador: FastAPI sobre el mismo código que usan la CLI y el informe.

El reparto, de fuera adentro:

- ``rutas/``     un módulo por recurso. Traducen petición → caso de uso → modelo.
- ``modelos``    lo que entra y sale, en pydantic. De aquí sale el OpenAPI.
- ``errores``    en qué respuesta se convierte cada excepción del dominio.
- ``puertos``    de dónde lee la API, en abstracto (ADR-0006).
- ``disco``      la implementación de hoy: el almacén y el catálogo de ejecuciones.
- ``dependencias`` quién construye los lectores. Lo único que cambia en la fase 4.

Levantarla::

    uvicorn simulador.api.app:crear_app --factory --reload
"""
