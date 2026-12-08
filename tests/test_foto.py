"""Tests de la foto del mercado: el cierre, qué días se conocen y la regla de oro (ADR-0003)."""

from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime, time, timedelta

import pytest
from ayudas import precios

from simulador.dominio.calendario import periodos_del_dia
from simulador.dominio.canonico import HORA_PENINSULAR, limites_del_dia
from simulador.dominio.foto import (
    DIAS_DE_HISTORIA,
    FotoMercado,
    cierre_del_dia,
    foto_del_dia,
    ultimo_dia_disponible,
)
from simulador.dominio.precios import NoCubreElDia, SinPrecios

DIA = date(2026, 12, 3)


class Lector:
    """Un ``leer_precios`` falso que apunta qué días le piden.

    Tiene precios de todos los días salvo los de ``faltan``; para los de
    ``rotos`` lanza ``NoCubreElDia``.
    """

    def __init__(self, faltan=(), rotos=()):
        self.faltan, self.rotos = set(faltan), set(rotos)
        self.pedidos: list[date] = []

    def __call__(self, dia: date):
        self.pedidos.append(dia)
        if dia in self.faltan:
            raise SinPrecios(f"no tengo el {dia}")
        if dia in self.rotos:
            raise NoCubreElDia(f"el {dia} tiene huecos")
        return precios(dia)


# --- El cierre y la regla de disponibilidad -------------------------------------


@pytest.mark.parametrize(
    ("dia", "cierre"),
    [
        (date(2026, 12, 3), datetime(2026, 12, 2, 11, 0, tzinfo=UTC)),  # invierno: +01:00
        (date(2026, 6, 15), datetime(2026, 6, 14, 10, 0, tzinfo=UTC)),  # verano: +02:00
        # El día del cambio de hora de octubre se cierra el sábado, aún en verano.
        (date(2026, 10, 25), datetime(2026, 10, 24, 10, 0, tzinfo=UTC)),
    ],
)
def test_el_cierre_es_a_las_12_peninsulares_del_dia_anterior(dia, cierre):
    assert cierre_del_dia(dia) == cierre


@pytest.mark.parametrize(
    ("hora", "ultimo"),
    [
        (time(0, 0), date(2026, 12, 2)),
        (time(12, 0), date(2026, 12, 2)),  # al cierre: aún no se conoce el 3
        (time(12, 59), date(2026, 12, 2)),
        (time(13, 0), date(2026, 12, 3)),  # publicado: ya se conoce el 3
        (time(23, 59), date(2026, 12, 3)),
    ],
)
def test_los_precios_de_un_dia_se_conocen_a_las_13_del_anterior(hora, ultimo):
    instante = datetime.combine(date(2026, 12, 2), hora, tzinfo=HORA_PENINSULAR)

    assert ultimo_dia_disponible(instante) == ultimo


# --- foto_del_dia -------------------------------------------------------------


@pytest.mark.parametrize(
    "dia",
    [
        DIA,
        date(2024, 6, 1),
        date(2025, 10, 1),  # D cuartohorario, D-1 horario
        date(2026, 3, 29),  # cambio de hora de marzo
        date(2026, 10, 25),  # cambio de hora de octubre
        date(2026, 10, 26),  # el día de después: D-1 tiene 100 cuartos
    ],
)
def test_la_foto_no_mira_el_futuro(dia):
    lector = Lector()

    foto = foto_del_dia(dia, lector)

    inicio_de_d, _ = limites_del_dia(dia)
    # Ni se ha pedido ni lleva ningún precio de D o posterior...
    assert max(lector.pedidos) == dia - timedelta(days=1)
    assert all(p.dia < dia for p in foto.precios)
    # ...ni ningún periodo que acabe después de que empiece D.
    assert all(periodo.fin <= inicio_de_d for p in foto.precios for periodo in p.periodos)
    # Pero sí el calendario de D, que sale de las reglas.
    assert foto.periodos == periodos_del_dia(dia)


def test_la_foto_trae_los_dias_de_historia_hasta_d_menos_1():
    foto = foto_del_dia(DIA, Lector(), dias_de_historia=3)

    assert [p.dia for p in foto.precios] == [
        date(2026, 11, 30),
        date(2026, 12, 1),
        date(2026, 12, 2),
    ]
    assert foto.cierre == cierre_del_dia(DIA)


def test_por_defecto_trae_14_dias():
    assert DIAS_DE_HISTORIA == 14
    assert len(foto_del_dia(DIA, Lector()).precios) == 14


def test_sin_historia_solo_lleva_el_calendario():
    foto = foto_del_dia(DIA, Lector(), dias_de_historia=0)

    assert foto.precios == ()
    assert len(foto.periodos) == 96
    assert foto.dia_anterior is None


def test_los_dias_que_no_se_pueden_leer_no_entran():
    lector = Lector(faltan=[date(2026, 12, 1)], rotos=[date(2026, 11, 30)])

    foto = foto_del_dia(DIA, lector, dias_de_historia=4)

    assert [p.dia for p in foto.precios] == [date(2026, 11, 29), date(2026, 12, 2)]


def test_precios_de_un_dia_y_el_dia_anterior():
    foto = foto_del_dia(date(2025, 10, 1), Lector(), dias_de_historia=3)

    assert foto.precios_de(date(2025, 9, 29)).dia == date(2025, 9, 29)
    assert foto.precios_de(date(2025, 9, 1)) is None
    # D-1 es horario aunque D sea de cuartos: la estrategia tiene que saberlo.
    assert len(foto.dia_anterior.valores) == 24
    assert len(foto.periodos) == 96


def test_sin_el_dia_anterior():
    foto = foto_del_dia(DIA, Lector(faltan=[date(2026, 12, 2)]), dias_de_historia=3)

    assert foto.dia_anterior is None


def test_un_cierre_despues_de_la_publicacion_no_hace_foto():
    with pytest.raises(ValueError, match="vería el futuro"):
        foto_del_dia(DIA, Lector(), hora_de_cierre=time(13, 0))


def test_dias_de_historia_negativos():
    with pytest.raises(ValueError, match="negativo"):
        foto_del_dia(DIA, Lector(), dias_de_historia=-1)


# --- FotoMercado --------------------------------------------------------------


def foto(**cambios):
    datos = {
        "dia": DIA,
        "cierre": cierre_del_dia(DIA),
        "periodos": periodos_del_dia(DIA),
        "precios": (precios(date(2026, 12, 1)), precios(date(2026, 12, 2))),
    }
    return FotoMercado(**(datos | cambios))


def test_una_foto_con_los_precios_de_d_no_se_puede_crear():
    with pytest.raises(ValueError, match="no se conocían al cierre"):
        foto(precios=(precios(date(2026, 12, 2)), precios(DIA)))


def test_una_foto_con_otro_calendario_no_se_puede_crear():
    with pytest.raises(ValueError, match="calendario"):
        foto(periodos=periodos_del_dia(date(2026, 12, 4)))


@pytest.mark.parametrize(
    "dias",
    [
        (date(2026, 12, 2), date(2026, 12, 1)),
        (date(2026, 12, 2), date(2026, 12, 2)),
    ],
)
def test_los_dias_van_en_orden_y_sin_repetir(dias):
    with pytest.raises(ValueError, match="en orden"):
        foto(precios=tuple(precios(d) for d in dias))


def test_la_foto_es_inmutable():
    with pytest.raises(FrozenInstanceError):
        foto().precios = ()
