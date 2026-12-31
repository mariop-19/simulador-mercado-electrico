"""Tests del modelo canónico como tabla: columnas y tipos del Parquet."""

from datetime import date, timedelta

import pandas as pd
from respuestas_redata import QUINCE_MIN, instantes

from simulador.ingesta.comun import PuntoPrecio
from simulador.ingesta.tablas import COLUMNAS, tabla, tabla_vacia


def _puntos(dia: date, paso: timedelta) -> list[PuntoPrecio]:
    return [
        PuntoPrecio(inicio=t, duracion=paso, valor=float(i))
        for i, t in enumerate(instantes(dia, paso))
    ]


def test_la_tabla_tiene_las_columnas_y_los_tipos_canonicos():
    datos = tabla("redata", "600", "ES", "EUR/MWh", _puntos(date(2026, 11, 27), QUINCE_MIN))

    assert tuple(datos.columns) == COLUMNAS
    assert len(datos) == 96
    assert str(datos["inicio"].dtype) == "datetime64[us, UTC]"
    assert str(datos["duracion"].dtype) == "timedelta64[us]"
    assert str(datos["valor"].dtype) == "float64"
    assert datos["inicio"].iloc[0] == pd.Timestamp("2026-11-26 23:00", tz="UTC")
    assert set(datos["fuente"]) == {"redata"}
    assert set(datos["unidad"]) == {"EUR/MWh"}


def test_la_tabla_vacia_tiene_los_mismos_tipos():
    llena = tabla("redata", "600", "ES", "EUR/MWh", _puntos(date(2026, 11, 27), QUINCE_MIN))

    assert tabla_vacia().dtypes.equals(llena.dtypes)
    assert tabla("redata", "600", "ES", "EUR/MWh", []).dtypes.equals(llena.dtypes)
