"""Tests del calendario del mercado: cuántos periodos tiene cada día y dónde empiezan."""

from datetime import UTC, date, datetime, timedelta

import pytest

from simulador.dominio.calendario import (
    CUARTO_DE_HORA,
    HORA,
    INICIO_CUARTOHORARIO,
    duracion_de_los_periodos,
    periodos_del_dia,
)
from simulador.dominio.canonico import HORA_PENINSULAR, cubre_el_dia


@pytest.mark.parametrize(
    ("dia", "duracion", "n"),
    [
        (date(2024, 6, 1), HORA, 24),
        (date(2024, 3, 31), HORA, 23),  # cambio de hora de marzo
        (date(2024, 10, 27), HORA, 25),  # cambio de hora de octubre
        (date(2025, 3, 30), HORA, 23),  # en 2025 aún era horario
        (date(2025, 9, 30), HORA, 24),  # el último día horario
        (date(2025, 10, 1), CUARTO_DE_HORA, 96),  # el primero en cuartos
        (date(2025, 10, 26), CUARTO_DE_HORA, 100),
        (date(2026, 3, 29), CUARTO_DE_HORA, 92),
        (date(2026, 10, 25), CUARTO_DE_HORA, 100),
        (date(2026, 12, 3), CUARTO_DE_HORA, 96),
    ],
)
def test_numero_y_duracion_de_los_periodos(dia, duracion, n):
    periodos = periodos_del_dia(dia)

    assert len(periodos) == n
    assert {p.duracion for p in periodos} == {duracion}
    assert duracion_de_los_periodos(dia) == duracion
    # Sin huecos ni solapes, de 00:00 a 24:00 peninsulares.
    assert cubre_el_dia(dia, periodos)


def test_el_cambio_a_cuartos_de_hora_es_el_1_de_octubre_de_2025():
    assert date(2025, 10, 1) == INICIO_CUARTOHORARIO
    assert duracion_de_los_periodos(INICIO_CUARTOHORARIO - timedelta(days=1)) == HORA


def test_los_periodos_van_en_utc_desde_las_00_peninsulares():
    periodos = periodos_del_dia(date(2026, 12, 3))

    # En invierno, las 00:00 peninsulares son las 23:00 UTC del día anterior.
    assert periodos[0].inicio == datetime(2026, 12, 2, 23, 0, tzinfo=UTC)
    assert periodos[-1].fin == datetime(2026, 12, 3, 23, 0, tzinfo=UTC)
    assert periodos[1].inicio == periodos[0].fin


def test_el_dia_de_25_horas_no_repite_instantes_aunque_el_reloj_si():
    periodos = periodos_del_dia(date(2026, 10, 25))

    inicios = [p.inicio for p in periodos]
    assert len(set(inicios)) == 100
    relojes = [t.astimezone(HORA_PENINSULAR).strftime("%H:%M") for t in inicios]
    assert relojes.count("02:00") == 2


def test_los_periodos_son_inmutables():
    periodo = periodos_del_dia(date(2026, 12, 3))[0]

    with pytest.raises(AttributeError):
        periodo.duracion = HORA


def test_la_duracion_en_horas():
    assert periodos_del_dia(date(2026, 12, 3))[0].horas == 0.25
    assert periodos_del_dia(date(2024, 6, 1))[0].horas == 1.0


def test_el_inicio_en_hora_peninsular_distingue_las_dos_0200():
    periodos = periodos_del_dia(date(2026, 10, 25))

    # El cuarto 9 es la primera 02:00 (verano) y el 13, la segunda (invierno).
    assert periodos[8].inicio_peninsular.isoformat() == "2026-10-25T02:00:00+02:00"
    assert periodos[12].inicio_peninsular.isoformat() == "2026-10-25T02:00:00+01:00"
