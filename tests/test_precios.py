"""Tests de los precios sobre el calendario del mercado: el agrupado y la lectura del almacén."""

from datetime import date, timedelta

import pytest
import respuestas_omie as falso
from respuestas_omie import QUINCE_MIN, UNA_HORA

from simulador.dominio.calendario import periodos_del_dia
from simulador.dominio.canonico import tabla
from simulador.dominio.precios import (
    NoCubreElDia,
    NoEncajaEnElCalendario,
    PreciosDia,
    SinPrecios,
    al_calendario,
)
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.comun import PuntoPrecio
from simulador.ingesta.omie import serie_desde_bruto


def puntos(dia: date, paso: timedelta) -> list[PuntoPrecio]:
    """Un día completo con la granularidad ``paso``: el precio sube un céntimo por periodo."""
    return list(serie_desde_bruto(falso.fichero(dia, paso)).puntos)


def en_cuartos(horarios: list[PuntoPrecio]) -> list[PuntoPrecio]:
    """Cada hora repetida en cuatro cuartos, como dan ESIOS y REData en 2025."""
    return [
        PuntoPrecio(inicio=p.inicio + k * QUINCE_MIN, duracion=QUINCE_MIN, valor=p.valor)
        for p in horarios
        for k in range(4)
    ]


# --- al_calendario ------------------------------------------------------------


@pytest.mark.parametrize(
    ("dia", "paso"),
    [
        (date(2026, 12, 3), QUINCE_MIN),
        (date(2024, 6, 1), UNA_HORA),
        (date(2026, 10, 25), QUINCE_MIN),
    ],
)
def test_con_la_granularidad_del_mercado_no_cambia_nada(dia, paso):
    originales = puntos(dia, paso)

    precios = al_calendario(dia, originales)

    assert precios.periodos == periodos_del_dia(dia)
    assert precios.valores == tuple(p.valor for p in originales)
    assert not precios.agrupado


@pytest.mark.parametrize(
    "dia",
    [
        date(2025, 6, 1),
        date(2025, 1, 1),  # el primer día que ESIOS da en cuartos
        date(2025, 3, 30),  # cambio de hora: 92 cuartos que son 23 horas
        date(2025, 9, 30),  # el último día horario del mercado
    ],
)
def test_las_horas_repetidas_en_cuartos_se_agrupan_en_su_hora(dia):
    horarios = puntos(dia, UNA_HORA)

    precios = al_calendario(dia, en_cuartos(horarios))

    assert precios.agrupado
    assert precios.periodos == periodos_del_dia(dia)
    assert precios.valores == tuple(p.valor for p in horarios)


def test_no_importa_el_orden_de_los_puntos():
    dia = date(2025, 6, 1)
    cuartos = en_cuartos(puntos(dia, UNA_HORA))

    assert al_calendario(dia, cuartos[::-1]) == al_calendario(dia, cuartos)


def test_cuartos_distintos_dentro_de_una_hora_son_un_error():
    dia = date(2025, 6, 1)
    cuartos = en_cuartos(puntos(dia, UNA_HORA))
    cuartos[6] = cuartos[6].model_copy(update={"valor": 999.0})

    # El cuarto 7 es de la segunda hora: 01:00 peninsulares (verano, +02:00).
    with pytest.raises(NoEncajaEnElCalendario, match="2025-06-01T01:00\\+02:00.*999.00"):
        al_calendario(dia, cuartos)


def test_horas_en_un_mercado_de_cuartos_son_un_error():
    dia = date(2026, 12, 3)

    with pytest.raises(NoEncajaEnElCalendario, match="1 h y el mercado los tiene de 15 min"):
        al_calendario(dia, puntos(dia, UNA_HORA)[:24])


@pytest.mark.parametrize(
    "cambio",
    [
        lambda ps: ps[:40] + ps[41:],  # un hueco
        lambda ps: [*ps, ps[3]],  # uno repetido
        lambda ps: ps[:-1],  # no llega a las 24:00
        lambda ps: [],  # nada
    ],
)
def test_un_dia_que_no_se_cubre_entero_es_un_error(cambio):
    dia = date(2026, 12, 3)

    with pytest.raises(NoCubreElDia):
        al_calendario(dia, cambio(puntos(dia, QUINCE_MIN)))


def test_precios_dia_exige_un_precio_por_periodo():
    periodos = periodos_del_dia(date(2026, 12, 3))

    with pytest.raises(ValueError, match="un precio por periodo"):
        PreciosDia(dia=date(2026, 12, 3), periodos=periodos, valores=(1.0,))


# --- Almacen.precios_del_dia --------------------------------------------------


@pytest.fixture
def almacen(tmp_path):
    return Almacen(tmp_path)


def guardar(almacen, dia, puntos_dia, zona="ES", fuente="esios"):
    almacen.guardar_dia(fuente, "600", dia, tabla(fuente, "600", zona, "EUR/MWh", puntos_dia))


def test_el_almacen_sirve_los_precios_sobre_el_calendario(almacen):
    dia = date(2025, 6, 1)
    horarios = puntos(dia, UNA_HORA)
    guardar(almacen, dia, en_cuartos(horarios))

    precios = almacen.precios_del_dia("esios", "600", "ES", dia)

    assert precios.agrupado and len(precios.valores) == 24
    assert precios.valores == tuple(p.valor for p in horarios)


def test_un_dia_que_no_esta_guardado(almacen):
    with pytest.raises(SinPrecios, match="esios no tiene el 2026-12-03"):
        almacen.precios_del_dia("esios", "600", "ES", date(2026, 12, 3))


def test_un_dia_guardado_con_otra_zona(almacen):
    dia = date(2026, 12, 3)
    guardar(almacen, dia, puntos(dia, QUINCE_MIN), zona="PT")

    with pytest.raises(SinPrecios, match="con la zona PT, no ES"):
        almacen.precios_del_dia("esios", "600", "ES", dia)


def test_un_dia_guardado_con_huecos(almacen):
    dia = date(2026, 12, 3)
    guardar(almacen, dia, puntos(dia, QUINCE_MIN)[1:])

    with pytest.raises(NoCubreElDia):
        almacen.precios_del_dia("esios", "600", "ES", dia)
