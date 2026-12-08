"""Tests de la batería: los parámetros, el programa y las reglas que comprueba (ADR-0004)."""

from datetime import date

import pytest
from pydantic import ValidationError

from simulador.dominio.bateria import (
    TOLERANCIA_MWH,
    Bateria,
    ParametrosBateria,
    Programa,
)
from simulador.dominio.calendario import periodos_del_dia

DIA = date(2026, 12, 3)  # 96 cuartos de hora, en invierno (+01:00)
PARAMETROS = ParametrosBateria()
ETA = PARAMETROS.eficiencia_por_sentido


def ciclo(
    dia: date, parametros: ParametrosBateria = PARAMETROS, carga: int = 11, descarga: int = 19
) -> list[float]:
    """Las órdenes de un ciclo completo: llena la batería a partir de la hora ``carga``
    y la vacía a partir de la hora ``descarga`` (contadas desde las 00:00).

    Carga a plena potencia la energía que hace falta para subir del mínimo al
    máximo, y descarga lo que sale al bajar del máximo al mínimo. El último
    periodo de cada tramo lleva lo que sobra, a menos potencia.
    """
    periodos = periodos_del_dia(dia)
    ordenes = [0.0] * len(periodos)
    eta = parametros.eficiencia_por_sentido

    def tramo(desde: int, energia_en_red: float, signo: int) -> None:
        i = desde
        while energia_en_red > 1e-12:
            horas = periodos[i].horas
            potencia = min(parametros.potencia_mw, energia_en_red / horas)
            ordenes[i] = signo * potencia
            energia_en_red -= potencia * horas
            i += 1

    n = len(periodos)
    tramo(n * carga // 24, parametros.energia_util / eta, -1)  # compra 1,705 MWh
    tramo(n * descarga // 24, parametros.energia_util * eta, +1)  # vende 1,501 MWh
    return ordenes


def comprobar(ordenes: list[float], dia: date = DIA, parametros=PARAMETROS):
    return Bateria(parametros).comprobar(Programa(dia, ordenes))


# --- ParametrosBateria --------------------------------------------------------


def test_los_parametros_por_defecto_son_los_del_diseno():
    assert PARAMETROS.potencia_mw == 1.0
    assert PARAMETROS.eficiencia_por_sentido == pytest.approx(0.938083, abs=1e-6)
    assert PARAMETROS.energia_min == pytest.approx(0.2)
    assert PARAMETROS.energia_max == pytest.approx(1.8)
    assert PARAMETROS.energia_util == pytest.approx(1.6)
    assert PARAMETROS.salida_max_dia == pytest.approx(1.6)
    assert PARAMETROS.coste_degradacion_eur_mwh == 0.0


@pytest.mark.parametrize(
    "cambio",
    [
        {"potencia_mw": 0},
        {"capacidad_mwh": -2},
        {"eficiencia_ida_vuelta": 1.2},
        {"eficiencia_ida_vuelta": 0},
        {"estado_carga_min": 0.9, "estado_carga_max": 0.1},
        {"estado_carga_min": 0.5, "estado_carga_max": 0.5},
        {"ciclos_por_dia": 0},
        {"coste_degradacion_eur_mwh": -1},
        {"potencia_mw": float("inf")},
        {"potencia": 1.0},  # una clave mal escrita
    ],
)
def test_parametros_imposibles_son_un_error(cambio):
    with pytest.raises(ValidationError):
        ParametrosBateria(**cambio)


def test_los_parametros_son_inmutables():
    with pytest.raises(ValidationError):
        PARAMETROS.potencia_mw = 2.0


# --- Programa -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("dia", "n"),
    [(date(2024, 6, 1), 24), (DIA, 96), (date(2026, 3, 29), 92), (date(2026, 10, 25), 100)],
)
def test_el_reposo_tiene_una_orden_a_cero_por_periodo(dia, n):
    programa = Programa.reposo(dia)

    assert programa.ordenes == (0.0,) * n
    assert programa.periodos == periodos_del_dia(dia)


def test_un_programa_sin_una_orden_por_periodo_no_se_crea():
    # 24 órdenes horarias para un día de cuartos de hora.
    with pytest.raises(ValueError, match="tiene 96 periodos y el programa trae 24"):
        Programa(DIA, [0.0] * 24)


def test_el_programa_guarda_las_ordenes_como_tupla_de_float():
    ordenes = [0] * 96
    programa = Programa(DIA, ordenes)
    ordenes[0] = 1  # cambiar la lista original no cambia el programa

    assert programa.ordenes == (0.0,) * 96
    assert all(type(x) is float for x in programa.ordenes)


# --- Bateria.comprobar: programas válidos --------------------------------------


def test_el_reposo_es_valido_y_no_mueve_la_bateria():
    resultado = Bateria().comprobar(Programa.reposo(DIA))

    assert resultado.valido and resultado.motivo == ""
    assert resultado.energia == (0.2,) * 97
    assert resultado.salida_mwh == 0.0


@pytest.mark.parametrize(
    "dia",
    [date(2024, 6, 1), DIA, date(2026, 3, 29), date(2026, 10, 25)],
)
def test_un_ciclo_completo_es_valido(dia):
    resultado = comprobar(ciclo(dia), dia)

    assert resultado.valido, resultado.motivo
    assert max(resultado.energia) == pytest.approx(1.8)
    assert resultado.energia[0] == 0.2
    assert resultado.energia[-1] == pytest.approx(0.2)
    assert resultado.salida_mwh == pytest.approx(1.6)


def test_las_perdidas_son_simetricas():
    # Un cuarto de hora a 1 MW: 0,25 MWh en la red.
    ordenes = [0.0] * 96
    ordenes[40], ordenes[41] = -1.0, 1.0 * ETA * ETA

    resultado = comprobar(ordenes)

    # Cargar 0,25 MWh de la red sube 0,25 · 0,938 la energía almacenada...
    assert resultado.energia[41] == pytest.approx(0.2 + 0.25 * ETA)
    # ...y vender 0,25 · 0,88 MWh la baja lo mismo: vuelve al mínimo.
    assert resultado.energia[42] == pytest.approx(0.2)
    assert resultado.valido


def test_un_dia_horario_mueve_cuatro_veces_mas_energia_por_orden():
    ordenes = [0.0] * 24
    ordenes[10], ordenes[11] = -0.5, 0.5 * ETA * ETA

    resultado = comprobar(ordenes, date(2024, 6, 1))

    assert resultado.energia[11] == pytest.approx(0.2 + 0.5 * ETA)
    assert resultado.valido


def test_con_otros_parametros_cambian_los_limites():
    grande = ParametrosBateria(potencia_mw=2.0, capacidad_mwh=4.0)
    ordenes = ciclo(DIA, grande)

    assert max(abs(x) for x in ordenes) == 2.0
    assert comprobar(ordenes, parametros=grande).valido
    assert not comprobar(ordenes).valido


# --- Bateria.comprobar: cada regla rota ----------------------------------------


def test_una_orden_por_encima_de_la_potencia():
    ordenes = [0.0] * 96
    ordenes[57] = -1.2  # 14:15 en invierno

    resultado = comprobar(ordenes)

    assert not resultado.valido
    assert resultado.motivo == (
        "Orden de -1.20 MW en el periodo de 2026-12-03T14:15+01:00: el máximo es 1.00 MW"
    )


def test_descargar_una_bateria_en_el_minimo():
    ordenes = [0.0] * 96
    ordenes[0] = 0.5

    resultado = comprobar(ordenes)

    assert not resultado.valido
    # 0,5 MW · 0,25 h = 0,125 MWh vendidos, que bajan la batería 0,125 / 0,938 = 0,133 MWh.
    assert resultado.motivo == (
        "La batería bajaría a 0.067 MWh en el periodo de 2026-12-03T00:00+01:00: el mínimo "
        "es 0.200 MWh"
    )


def test_cargar_por_encima_del_maximo():
    ordenes = [0.0] * 96
    ordenes[44:52] = [-1.0] * 8  # 2 h a 1 MW: 0,2 + 2 · 0,938 = 2,076 MWh

    resultado = comprobar(ordenes)

    assert not resultado.valido
    # Al acabar el 7.º cuarto ya son 0,2 + 1,75 · 0,938 = 1,842 MWh.
    assert resultado.motivo == (
        "La batería subiría a 1.842 MWh en el periodo de 2026-12-03T12:30+01:00: el máximo "
        "es 1.800 MWh"
    )


def test_dos_ciclos_en_un_dia():
    # Uno de madrugada (01:00 y 06:00) y otro a mediodía y por la tarde (11:00 y 19:00):
    # la energía nunca se sale de los límites, pero sale de la batería dos veces.
    dos = [a + b for a, b in zip(ciclo(DIA, carga=1, descarga=6), ciclo(DIA), strict=True)]

    resultado = comprobar(dos)

    assert not resultado.valido
    assert "Habrían salido" in resultado.motivo
    assert "el límite es 1.600 MWh al día (1 ciclos)" in resultado.motivo
    assert resultado.salida_mwh == pytest.approx(3.2)


def test_acabar_el_dia_con_energia():
    ordenes = [0.0] * 96
    ordenes[40] = -1.0

    resultado = comprobar(ordenes)

    assert not resultado.valido
    assert resultado.motivo == (
        "El día acaba con 0.435 MWh en la batería: tiene que acabar en el mínimo, 0.200 MWh"
    )


@pytest.mark.parametrize("valor", [float("nan"), float("inf")])
def test_una_orden_que_no_es_un_numero(valor):
    ordenes = [0.0] * 96
    ordenes[3] = valor

    resultado = comprobar(ordenes)

    assert not resultado.valido
    assert resultado.motivo.startswith("La orden en el periodo de 2026-12-03T00:45+01:00")


def test_el_motivo_es_la_primera_regla_que_se_incumple():
    ordenes = [0.0] * 96
    ordenes[10] = 0.5  # baja del mínimo a las 02:30
    ordenes[50] = 3.0  # y supera la potencia a las 12:30

    assert "bajaría" in comprobar(ordenes).motivo


def test_en_el_cambio_de_hora_se_distingue_la_segunda_0200():
    dia = date(2026, 10, 25)
    ordenes = [0.0] * 100
    ordenes[12] = 1.5  # el primer cuarto de la segunda 02:00, ya en horario de invierno

    resultado = comprobar(ordenes, dia)

    assert "en el periodo de 2026-10-25T02:00+01:00" in resultado.motivo


# --- La tolerancia -------------------------------------------------------------


@pytest.mark.parametrize(
    ("sobra_mwh", "valido"),
    [(TOLERANCIA_MWH / 2, True), (TOLERANCIA_MWH * 5, False)],
)
def test_la_tolerancia_es_de_1_wh(sobra_mwh, valido):
    ordenes = ciclo(DIA)
    # Una carga de nada al final del día deja ``sobra_mwh`` en la batería.
    ordenes[-1] = -sobra_mwh / ETA / 0.25

    assert comprobar(ordenes).valido is valido


def test_una_potencia_que_se_pasa_por_redondeo_vale():
    exceso = 1.0 + TOLERANCIA_MWH / 2
    ordenes = [0.0] * 96
    ordenes[40], ordenes[41] = -exceso, exceso * ETA * ETA

    assert comprobar(ordenes).valido
