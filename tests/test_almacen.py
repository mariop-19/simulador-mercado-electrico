"""Tests del almacén local: Parquet canónico y brutos."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from respuestas_redata import QUINCE_MIN, instantes

from simulador.ingesta.almacen import Almacen
from simulador.ingesta.comun import PuntoPrecio
from simulador.ingesta.puertos import GuardadoConOtraZona
from simulador.ingesta.tablas import COLUMNAS, tabla


def _puntos(dia: date) -> list[PuntoPrecio]:
    return [
        PuntoPrecio(inicio=t, duracion=QUINCE_MIN, valor=-5.0 + i)
        for i, t in enumerate(instantes(dia, QUINCE_MIN))
    ]


def guardar(almacen: Almacen, dia: date, puntos: list[PuntoPrecio]) -> str:
    return almacen.guardar_dia("redata", "600", "ES", dia, "EUR/MWh", puntos)


def test_guardar_y_leer_un_dia_conserva_datos_y_tipos(tmp_path):
    almacen = Almacen(tmp_path)
    puntos = _puntos(date(2026, 11, 27))

    ruta = Path(guardar(almacen, date(2026, 11, 27), puntos))

    assert ruta == tmp_path / "canonico" / "redata" / "600" / "2026-11-27.parquet"
    assert almacen.tiene_dia("redata", "600", "ES", date(2026, 11, 27))
    assert not almacen.tiene_dia("redata", "600", "ES", date(2026, 11, 28))
    leidos = almacen.leer("redata", "600", date(2026, 11, 27), date(2026, 11, 27))
    pd.testing.assert_frame_equal(leidos, tabla("redata", "600", "ES", "EUR/MWh", puntos))
    # Sigue en UTC tras la ida y vuelta.
    assert str(leidos["inicio"].dt.tz) == "UTC"
    # No queda ningún temporal.
    assert list(ruta.parent.iterdir()) == [ruta]


def test_leer_un_rango_junta_los_dias_que_hay_en_orden(tmp_path):
    almacen = Almacen(tmp_path)
    for dia in (date(2026, 11, 27), date(2026, 11, 25)):
        guardar(almacen, dia, _puntos(dia))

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
    guardar(almacen, dia, _puntos(dia))

    guardar(almacen, dia, [p.model_copy(update={"valor": 1.0}) for p in _puntos(dia)])

    assert set(almacen.leer("redata", "600", dia, dia)["valor"]) == {1.0}


def test_no_guarda_puntos_en_el_fichero_de_otro_dia(tmp_path):
    almacen = Almacen(tmp_path)

    with pytest.raises(ValueError, match="otros días: 2026-11-27"):
        guardar(almacen, date(2026, 11, 28), _puntos(date(2026, 11, 27)))
    assert not list(tmp_path.rglob("*.parquet"))


def test_si_falla_la_escritura_el_dia_queda_como_estaba(tmp_path, monkeypatch):
    almacen = Almacen(tmp_path)
    dia = date(2026, 11, 27)
    guardar(almacen, dia, _puntos(dia))
    antes = almacen.leer("redata", "600", dia, dia)

    def escribir_a_medias(datos, destino):
        Path(destino).write_bytes(b"PAR1")
        raise OSError("disco lleno")

    monkeypatch.setattr("simulador.ingesta.almacen.pq.write_table", escribir_a_medias)
    with pytest.raises(OSError, match="disco lleno"):
        guardar(almacen, dia, [p.model_copy(update={"valor": 1.0}) for p in _puntos(dia)])

    pd.testing.assert_frame_equal(almacen.leer("redata", "600", dia, dia), antes)


def test_tiene_dia_avisa_si_esta_guardado_con_otra_zona(tmp_path):
    almacen = Almacen(tmp_path)
    dia = date(2026, 11, 27)
    assert not almacen.tiene_dia("redata", "600", "PT", dia)
    guardar(almacen, dia, _puntos(dia))

    with pytest.raises(GuardadoConOtraZona, match="con la zona ES; usa --forzar"):
        almacen.tiene_dia("redata", "600", "PT", dia)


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

    assert Path(ruta) == (
        tmp_path
        / "bruto"
        / "redata"
        / "precios-mercados-tiempo-real"
        / "2026-11-01_2026-11-27__20261129T113005Z.json"
    )
    assert Path(ruta).read_bytes() == contenido
