"""La versión del paquete instalado, que la API publica en `/salud` y en su OpenAPI."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    VERSION = version("simulador-mercado-electrico")
except PackageNotFoundError:  # pragma: no cover - solo si se corre sin instalar
    VERSION = "0.0.0"
