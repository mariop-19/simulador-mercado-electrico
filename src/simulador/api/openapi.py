"""Escribe el OpenAPI en ``docs/api/openapi.json``: ``python -m simulador.api.openapi``.

FastAPI ya la publica en ``/openapi.json``, pero solo mientras la API está levantada.
En el repositorio se puede leer sin arrancar nada, y un cambio de contrato se ve en
el diff del PR que lo hace. Un test compara el fichero con lo que genera la
aplicación, así que no se puede quedar atrás.
"""

from __future__ import annotations

import json
from pathlib import Path

from simulador.api.app import crear_app

# Relativa a la raíz del proyecto, como ``config/simulador.toml``.
RUTA_OPENAPI = Path("docs/api/openapi.json")


def especificacion() -> str:
    """El OpenAPI de la aplicación, tal como se guarda en el fichero."""
    return json.dumps(crear_app().openapi(), ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    RUTA_OPENAPI.parent.mkdir(parents=True, exist_ok=True)
    # En bytes, para que en Windows no salga con CRLF.
    RUTA_OPENAPI.write_bytes(especificacion().encode("utf-8"))
    print(f"Escrito {RUTA_OPENAPI}")


if __name__ == "__main__":
    main()
