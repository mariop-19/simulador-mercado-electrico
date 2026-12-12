"""Tests de la persistencia: optimiza suponiendo que mañana tendrá los precios de hoy."""

from datetime import date, timedelta

import pytest
from ayudas import aleatorios, por_reloj, valle_y_pico

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Estrategia
from simulador.dominio.foto import foto_del_dia
from simulador.dominio.liquidacion import liquidar
from simulador.dominio.precios import SinPrecios, trasladar
from simulador.estrategias.oraculo import Oraculo
from simulador.estrategias.persistencia import Persistencia

DIA = date(2026, 12, 3)


def sin(*faltan):
    """Un lector de precios aleatorios al que le faltan los días ``faltan``."""

    def lector(dia):
        if dia in faltan:
            raise SinPrecios(f"falta el {dia}")
        return aleatorios(dia)

    return lector


def test_cumple_el_contrato():
    assert isinstance(Persistencia(), Estrategia)
    assert Persistencia().nombre == "persistencia"
    assert Persistencia(dias_atras=7).nombre == "persistencia_7d"


def test_dias_atras_tiene_que_ser_al_menos_1():
    with pytest.raises(ValueError, match="1 o más"):
        Persistencia(dias_atras=0)


@pytest.mark.parametrize("dia", [DIA, date(2025, 10, 1), date(2026, 10, 25), date(2026, 3, 29)])
def test_si_todos_los_dias_son_iguales_iguala_al_oraculo(dia):
    # Si la previsión acierta, la persistencia es el oráculo: nada se pierde por el
    # camino. El 1 de octubre de 2025, D-1 es horario y D de cuartos; el 25 de
    # octubre y el 29 de marzo de 2026, D tiene 100 y 92 cuartos.
    def lector(d):
        return por_reloj(d, valle_y_pico())

    bateria = Bateria()
    foto = foto_del_dia(dia, lector)

    persistencia = liquidar(Persistencia().decidir(foto, bateria).programa, lector(dia), bateria)
    oraculo = liquidar(Oraculo(lector).decidir(foto, bateria).programa, lector(dia), bateria)

    assert persistencia.beneficio_eur == pytest.approx(oraculo.beneficio_eur)
    assert persistencia.beneficio_eur == pytest.approx(163.056, abs=1e-3)


def test_la_prevision_son_los_precios_del_dia_anterior():
    decision = Persistencia().decidir(foto_del_dia(DIA, aleatorios), Bateria())

    assert decision.prevision == aleatorios(DIA - timedelta(days=1)).valores


def test_el_1_de_octubre_de_2025_repite_cada_hora_en_sus_cuartos():
    dia = date(2025, 10, 1)

    decision = Persistencia().decidir(foto_del_dia(dia, aleatorios), Bateria())

    horarios = aleatorios(date(2025, 9, 30)).valores
    assert len(horarios) == 24
    assert decision.prevision == tuple(horarios[k // 4] for k in range(96))


def test_sin_el_dia_anterior_usa_el_mas_reciente():
    foto = foto_del_dia(DIA, sin(DIA - timedelta(days=1)))

    decision = Persistencia().decidir(foto, Bateria())

    hace_dos = aleatorios(DIA - timedelta(days=2))
    assert decision.prevision == trasladar(hace_dos, DIA)


def test_con_7_dias_atras_usa_el_mismo_dia_de_la_semana_anterior():
    decision = Persistencia(dias_atras=7).decidir(foto_del_dia(DIA, aleatorios), Bateria())

    assert decision.prevision == aleatorios(DIA - timedelta(days=7)).valores


def test_sin_ningun_precio_no_hace_nada():
    decision = Persistencia().decidir(foto_del_dia(DIA, aleatorios, dias_de_historia=0), Bateria())

    assert decision.programa == Programa.reposo(DIA)
    assert decision.prevision is None


@pytest.mark.parametrize("n", range(10))
def test_siempre_valido_y_nunca_mejor_que_el_oraculo(n):
    dia = date(2026, 1, 1) + timedelta(days=37 * n)
    bateria = Bateria()
    foto = foto_del_dia(dia, aleatorios)

    persistencia = liquidar(
        Persistencia().decidir(foto, bateria).programa, aleatorios(dia), bateria
    )
    oraculo = liquidar(
        Oraculo(aleatorios).decidir(foto, bateria).programa, aleatorios(dia), bateria
    )

    assert persistencia.valido, persistencia.incidencia
    assert persistencia.beneficio_eur <= oraculo.beneficio_eur + 1e-9


def test_la_misma_foto_da_la_misma_decision():
    foto = foto_del_dia(DIA, aleatorios)

    assert Persistencia().decidir(foto, Bateria()) == Persistencia().decidir(foto, Bateria())
