"""Tests del modelo canónico y del calendario de días peninsulares."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
from respuestas_redata import QUINCE_MIN, UNA_HORA, instantes

from simulador.dominio.canonico import (
    COLUMNAS,
    cubre_el_dia,
    dia_peninsular,
    duracion_del_dia,
    limites_del_dia,
    tabla,
    tabla_vacia,
)
from simulador.ingesta.redata import PuntoPrecio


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


def test_el_dia_peninsular_empieza_a_las_23_utc_en_invierno_y_a_las_22_en_verano():
    assert dia_peninsular(datetime(2026, 11, 26, 23, 0, tzinfo=UTC)) == date(2026, 11, 27)
    assert dia_peninsular(datetime(2026, 11, 26, 22, 59, tzinfo=UTC)) == date(2026, 11, 26)
    assert limites_del_dia(date(2026, 7, 1))[0] == datetime(2026, 6, 30, 22, 0, tzinfo=UTC)


def test_los_dias_de_cambio_de_hora_duran_23_y_25_horas():
    assert duracion_del_dia(date(2026, 3, 29)) == timedelta(hours=23)
    assert duracion_del_dia(date(2026, 10, 25)) == timedelta(hours=25)
    assert duracion_del_dia(date(2026, 11, 27)) == timedelta(hours=24)


def test_cubre_el_dia_con_cuartos_horas_y_cambios_de_hora():
    assert cubre_el_dia(date(2026, 11, 27), _puntos(date(2026, 11, 27), QUINCE_MIN))
    assert cubre_el_dia(date(2024, 1, 15), _puntos(date(2024, 1, 15), UNA_HORA))
    assert cubre_el_dia(date(2026, 3, 29), _puntos(date(2026, 3, 29), QUINCE_MIN))
    assert cubre_el_dia(date(2026, 10, 25), _puntos(date(2026, 10, 25), QUINCE_MIN))


def test_no_cubre_el_dia_si_falta_algo_o_sobra():
    dia = date(2026, 11, 27)
    completos = _puntos(dia, QUINCE_MIN)

    assert not cubre_el_dia(dia, [])
    assert not cubre_el_dia(dia, completos[:-1])  # falta el último cuarto
    assert not cubre_el_dia(dia, completos[1:])  # falta el primero
    assert not cubre_el_dia(dia, completos[:40] + completos[41:])  # hueco en medio
    assert not cubre_el_dia(dia, completos + completos[:1])  # duplicado
    assert not cubre_el_dia(date(2026, 11, 28), completos)  # es de otro día
