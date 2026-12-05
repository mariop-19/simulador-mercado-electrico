"""Tests de lo que comparten los clientes de todas las fuentes."""

from datetime import UTC, date, datetime, timedelta

import pytest

from simulador.ingesta.comun import duraciones, tramos

QUINCE_MIN = timedelta(minutes=15)
UNA_HORA = timedelta(hours=1)


def _instantes(*horas: int) -> list[datetime]:
    """Instantes UTC de un mismo día, a partir de la hora de cada uno."""
    return [datetime(2026, 11, 27, h, tzinfo=UTC) for h in horas]


def _minutos(*minutos: int) -> list[datetime]:
    """Instantes UTC a partir de los minutos pasados de las 10:00."""
    return [datetime(2026, 11, 27, 10, tzinfo=UTC) + timedelta(minutes=m) for m in minutos]


def test_un_rango_corto_es_un_solo_tramo():
    assert tramos(date(2026, 11, 27), date(2026, 11, 27), 31) == [
        (date(2026, 11, 27), date(2026, 11, 27))
    ]


def test_un_rango_largo_se_parte_sin_huecos_ni_solapes():
    partes = tramos(date(2026, 1, 1), date(2026, 2, 10), 31)

    assert partes == [
        (date(2026, 1, 1), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 10)),
    ]
    # El siguiente tramo empieza justo al día siguiente del anterior.
    assert partes[1][0] == partes[0][1] + timedelta(days=1)


def test_el_tope_de_dias_se_respeta_exactamente():
    partes = tramos(date(2026, 1, 1), date(2026, 1, 10), 3)

    assert [(b - a).days + 1 for a, b in partes] == [3, 3, 3, 1]


def test_un_tope_de_dias_absurdo_es_error():
    with pytest.raises(ValueError, match="al menos 1"):
        tramos(date(2026, 1, 1), date(2026, 1, 10), 0)


def test_la_duracion_sale_de_la_distancia_entre_instantes():
    assert duraciones(_instantes(0, 1, 2, 3)) == [UNA_HORA] * 4


def test_un_hueco_no_alarga_el_periodo_que_lo_precede():
    # Cuartos de hora con el de las 10:30 perdido: el de las 10:15 no se come
    # el hueco, sigue durando 15 minutos.
    assert duraciones(_minutos(0, 15, 45, 60)) == [QUINCE_MIN] * 4


def test_un_hueco_pegado_al_primer_punto_no_se_puede_detectar():
    # Límite conocido del método: el primer punto solo tiene una distancia, la
    # que va al hueco, así que se queda con ella. Por eso la ingesta guarda solo
    # los días que están completos.
    assert duraciones(_minutos(0, 30, 45)) == [timedelta(minutes=30), QUINCE_MIN, QUINCE_MIN]


def test_el_salto_de_horario_a_cuartohorario_queda_bien_en_la_frontera():
    # Dos horas enteras y luego cuartos: la última hora no se come el primer cuarto.
    inicios = [
        datetime(2026, 11, 27, 0, 0, tzinfo=UTC),
        datetime(2026, 11, 27, 1, 0, tzinfo=UTC),
        datetime(2026, 11, 27, 2, 0, tzinfo=UTC),
        datetime(2026, 11, 27, 2, 15, tzinfo=UTC),
        datetime(2026, 11, 27, 2, 30, tzinfo=UTC),
    ]

    assert duraciones(inicios) == [UNA_HORA, UNA_HORA, QUINCE_MIN, QUINCE_MIN, QUINCE_MIN]


def test_con_menos_de_dos_instantes_no_se_puede_deducir_nada():
    with pytest.raises(ValueError, match="al menos dos instantes"):
        duraciones(_instantes(0))
