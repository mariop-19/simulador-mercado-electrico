"""El modelo canónico como tabla de pandas, con los tipos fijados para el Parquet.

Qué significa cada columna está en ``dominio.canonico``. Aquí está solo su forma
de tabla, que es cosa del almacén de disco: en la nube no hay Parquet, y pandas
y pyarrow no caben en el paquete de la ingesta (ADR-0010).
"""

from __future__ import annotations

from collections.abc import Iterable

import pandas as pd
import pyarrow as pa

from simulador.dominio.canonico import Punto

# El esquema fija el tipo de cada columna. Construir las tablas a partir de él
# (y no dejar que pandas adivine los tipos) garantiza que todos los Parquet sean
# iguales: una tabla vacía tiene los mismos tipos que una llena.
ESQUEMA = pa.schema(
    [
        ("fuente", pa.string()),
        ("serie", pa.string()),
        ("zona", pa.string()),
        ("inicio", pa.timestamp("us", tz="UTC")),
        ("duracion", pa.duration("us")),
        ("valor", pa.float64()),
        ("unidad", pa.string()),
    ]
)
COLUMNAS = tuple(ESQUEMA.names)


def tabla(fuente: str, serie: str, zona: str, unidad: str, puntos: Iterable[Punto]) -> pd.DataFrame:
    """Construye la tabla canónica de una serie, con los tipos de ``ESQUEMA``.

    Los puntos se guardan en el orden recibido; se espera que vengan ordenados
    por ``inicio`` y con los instantes en UTC (o al menos con zona horaria:
    pyarrow los convierte a UTC).
    """
    puntos = list(puntos)
    n = len(puntos)
    columnas = {
        "fuente": [fuente] * n,
        "serie": [serie] * n,
        "zona": [zona] * n,
        "inicio": [p.inicio for p in puntos],
        "duracion": [p.duracion for p in puntos],
        "valor": [p.valor for p in puntos],
        "unidad": [unidad] * n,
    }
    return pa.Table.from_pydict(columnas, schema=ESQUEMA).to_pandas()


def tabla_vacia() -> pd.DataFrame:
    """Una tabla canónica sin filas, pero con las columnas y los tipos correctos."""
    return ESQUEMA.empty_table().to_pandas()
