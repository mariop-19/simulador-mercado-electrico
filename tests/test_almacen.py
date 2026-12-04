"""Tests del almacén local: Parquet canónico y brutos."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pyarrow as pa
import pytest
from respuestas_redata import QUINCE_MIN, instantes

from simulador.dominio.canonico import COLUMNAS, tabla
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.redata import PuntoPrecio


def _dia(dia: date, serie: str = "600") -> pd.DataFrame:
    puntos = [
        PuntoPrecio(inicio=t, duracion=QUINCE_MIN, valor=-5.0 + i)
        for i, t in enumerate(instantes(dia, QUINCE_MIN))
    ]
    return tabla("redata", serie, "ES", "EUR/MWh", puntos)


def test_guardar_y_leer_un_dia_conserva_datos_y_tipos(tmp_path):
    almacen = Almacen(tmp_path)
    datos = _dia(date(2026, 11, 27))

    ruta = almacen.guardar_dia("redata", "600", date(2026, 11, 27), datos)

    assert ruta == tmp_path / "canonico" / "redata" / "600" / "2026-11-27.parquet"
    assert almacen.tiene_dia("redata", "600", date(2026, 11, 27))
    assert not almacen.tiene_dia("redata", "600", date(2026, 11, 28))
    leidos = almacen.leer("redata", "600", date(2026, 11, 27), date(2026, 11, 27))
    pd.testing.assert_frame_equal(leidos, datos)
    # Sigue en UTC tras la ida y vuelta.
    assert str(leidos["inicio"].dt.tz) == "UTC"
    # No queda ningún temporal.
    assert list(ruta.parent.iterdir()) == [ruta]


def test_leer_un_rango_junta_los_dias_que_hay_en_orden(tmp_path):
    almacen = Almacen(tmp_path)
    for dia in (date(2026, 11, 27), date(2026, 11, 25)):
        almacen.guardar_dia("redata", "600", dia, _dia(dia))

    leidos = almacen.leer("redata", "600", date(2026, 11, 24), date(2026, 11, 28))

    assert len(leidos) == 2 * 96
    assert leidos["inicio"].is_monotonic_increasing
    assert leidos.index.equals(pd.RangeIndex(2 * 96))


def test_leer_sin_datos_devuelve_una_tabla_vacia_canonica(tmp_path):
    leidos = Almacen(tmp_path).leer("redata", "600", date(2026, 11, 1), date(2026, 11, 2))

    assert leidos.empty
    assert tuple(leidos.columns) == COLUMNAS


def test_guardar_otra_vez_sustituye_el_dia(tmp_path):
    almacen = Almacen(tmp_path)
    dia = date(2026, 11, 27)
    almacen.guardar_dia("redata", "600", dia, _dia(dia))
    nuevos = _dia(dia).assign(valor=1.0)

    almacen.guardar_dia("redata", "600", dia, nuevos)

    assert set(almacen.leer("redata", "600", dia, dia)["valor"]) == {1.0}


def test_no_guarda_una_tabla_en_el_fichero_de_otra_serie_o_de_otro_dia(tmp_path):
    almacen = Almacen(tmp_path)

    with pytest.raises(ValueError, match="redata/1001"):
        almacen.guardar_dia("redata", "1001", date(2026, 11, 27), _dia(date(2026, 11, 27)))
    with pytest.raises(ValueError, match="otros días: 2026-11-27"):
        almacen.guardar_dia("redata", "600", date(2026, 11, 28), _dia(date(2026, 11, 27)))
    assert not list(tmp_path.rglob("*.parquet"))


def test_no_guarda_una_tabla_que_no_cumple_el_esquema(tmp_path):
    datos = _dia(date(2026, 11, 27)).drop(columns="unidad")

    with pytest.raises((KeyError, pa.ArrowException)):
        Almacen(tmp_path).guardar_dia("redata", "600", date(2026, 11, 27), datos)
    assert not list(tmp_path.rglob("*.parquet")) and not list(tmp_path.rglob("*.tmp"))


def test_el_bruto_se_guarda_byte_a_byte_con_rango_y_momento_de_descarga(tmp_path):
    contenido = '{"included": [], "acentos": "á€"}'.encode()
    descargado = datetime(2026, 11, 29, 11, 30, 5, tzinfo=UTC) + timedelta(microseconds=7)

    ruta = Almacen(tmp_path).guardar_bruto(
        "redata",
        "precios-mercados-tiempo-real",
        date(2026, 11, 1),
        date(2026, 11, 27),
        contenido,
        descargado=descargado,
    )

    assert ruta == (
        tmp_path
        / "bruto"
        / "redata"
        / "precios-mercados-tiempo-real"
        / "2026-11-01_2026-11-27__20261129T113005Z.json"
    )
    assert ruta.read_bytes() == contenido
