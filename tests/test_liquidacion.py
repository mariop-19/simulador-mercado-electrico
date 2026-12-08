"""Tests de la liquidación: el beneficio de un programa a los precios reales (ADR-0004)."""

from datetime import date

import pytest
from ayudas import PARAMETROS, ciclo, precios

from simulador.dominio.bateria import Bateria, ParametrosBateria, Programa
from simulador.dominio.liquidacion import liquidar

DIA = date(2026, 12, 3)
ETA = PARAMETROS.eficiencia_por_sentido
VENDIDA = PARAMETROS.energia_util * ETA  # 1,501 MWh en un ciclo completo
COMPRADA = PARAMETROS.energia_util / ETA  # 1,706 MWh


def valle_y_pico(valle: float, pico: float):
    """Precio ``valle`` de 11:00 a 13:00, cuando carga ``ciclo``; ``pico`` de 19:00 a 21:00,
    cuando descarga; 50 €/MWh el resto del día."""

    def por_hora(hora: int) -> float:
        if hora in (11, 12):
            return valle
        if hora in (19, 20):
            return pico
        return 50.0

    return por_hora


def liquidar_dia(ordenes, por_hora, dia=DIA, parametros=PARAMETROS):
    return liquidar(Programa(dia, ordenes), precios(dia, por_hora), Bateria(parametros))


def test_el_reposo_no_gana_ni_pierde():
    resultado = liquidar(Programa.reposo(DIA), precios(DIA), Bateria())

    assert resultado.valido and resultado.incidencia == ""
    assert resultado.beneficio_eur == 0.0
    assert resultado.beneficios == (0.0,) * 96
    assert resultado.energia_vendida_mwh == resultado.energia_comprada_mwh == 0.0


@pytest.mark.parametrize("dia", [DIA, date(2024, 6, 1), date(2026, 10, 25)])
def test_un_ciclo_compra_barato_y_vende_caro(dia):
    resultado = liquidar_dia(ciclo(dia), valle_y_pico(10.0, 120.0), dia)

    # Compra 1,706 MWh a 10 €/MWh y vende 1,501 MWh a 120 €/MWh: unos 163 €.
    assert resultado.valido
    assert resultado.energia_comprada_mwh == pytest.approx(COMPRADA)
    assert resultado.energia_vendida_mwh == pytest.approx(VENDIDA)
    assert resultado.importe_compras_eur == pytest.approx(10.0 * COMPRADA)
    assert resultado.importe_ventas_eur == pytest.approx(120.0 * VENDIDA)
    assert resultado.beneficio_eur == pytest.approx(120.0 * VENDIDA - 10.0 * COMPRADA)
    assert resultado.beneficio_eur == pytest.approx(163.05, abs=0.01)
    assert resultado.salida_mwh == pytest.approx(1.6)


def test_el_beneficio_es_la_suma_de_los_periodos():
    resultado = liquidar_dia(ciclo(DIA), valle_y_pico(10.0, 120.0))

    assert len(resultado.beneficios) == 96
    assert sum(resultado.beneficios) == pytest.approx(resultado.beneficio_eur)
    # Los periodos sin órdenes no ganan ni pierden; los de carga cuestan.
    assert resultado.beneficios[0] == 0.0
    assert resultado.beneficios[44] == pytest.approx(-10.0 * 0.25)


def test_en_un_dia_horario_cada_orden_es_una_hora_de_energia():
    ordenes = [0.0] * 24
    ordenes[11], ordenes[19] = -0.5, 0.5 * ETA * ETA

    resultado = liquidar_dia(ordenes, valle_y_pico(10.0, 120.0), date(2024, 6, 1))

    assert resultado.energia_comprada_mwh == pytest.approx(0.5)
    assert resultado.beneficios[11] == pytest.approx(-5.0)


def test_con_precios_negativos_cargar_cobra():
    resultado = liquidar_dia(ciclo(DIA), valle_y_pico(-20.0, 50.0))

    # Cobra por cargar y además vende: gana por los dos lados.
    assert resultado.importe_compras_eur == pytest.approx(-20.0 * COMPRADA)
    assert resultado.beneficio_eur == pytest.approx(50.0 * VENDIDA + 20.0 * COMPRADA)


def test_un_ciclo_al_reves_pierde_dinero():
    # Carga en el pico y descarga en el valle: válido, pero ruinoso.
    resultado = liquidar_dia(ciclo(DIA), valle_y_pico(120.0, 10.0))

    assert resultado.valido
    assert resultado.beneficio_eur == pytest.approx(10.0 * VENDIDA - 120.0 * COMPRADA)
    assert resultado.beneficio_eur < 0


def test_un_programa_invalido_se_liquida_a_cero_con_su_incidencia():
    ordenes = ciclo(DIA)
    ordenes[44] = -1.5  # más potencia de la que tiene la batería
    programa = Programa(DIA, ordenes)

    resultado = liquidar(programa, precios(DIA, valle_y_pico(10.0, 120.0)), Bateria())

    assert not resultado.valido
    assert resultado.incidencia == Bateria().comprobar(programa).motivo
    assert resultado.incidencia.startswith("Orden de -1.50 MW")
    assert resultado.beneficio_eur == 0.0
    assert resultado.ordenes == Programa.reposo(DIA).ordenes
    assert resultado.salida_mwh == 0.0


def test_la_degradacion_se_cobra_solo_sobre_lo_vendido():
    con_desgaste = ParametrosBateria(coste_degradacion_eur_mwh=10.0)

    resultado = liquidar_dia(ciclo(DIA), valle_y_pico(10.0, 120.0), parametros=con_desgaste)

    assert resultado.degradacion_eur == pytest.approx(10.0 * VENDIDA)
    assert resultado.beneficio_eur == pytest.approx(110.0 * VENDIDA - 10.0 * COMPRADA)
    # Cada periodo de descarga lleva su parte; los de carga, nada.
    assert resultado.beneficios[44] == pytest.approx(-10.0 * 0.25)
    assert resultado.beneficios[76] == pytest.approx((120.0 - 10.0) * 0.25)


def test_precios_de_otro_dia_son_un_error():
    with pytest.raises(ValueError, match="del 2026-12-03 y los precios del 2026-12-04"):
        liquidar(Programa.reposo(DIA), precios(date(2026, 12, 4)), Bateria())


def test_precios_fuera_del_calendario_son_un_error():
    from simulador.dominio.calendario import periodos_del_dia
    from simulador.dominio.precios import PreciosDia

    # 96 periodos con fecha de otro día (el 4 de diciembre) etiquetados como el 3.
    raros = PreciosDia(dia=DIA, periodos=periodos_del_dia(date(2026, 12, 4)), valores=(1.0,) * 96)

    with pytest.raises(ValueError, match="calendario"):
        liquidar(Programa.reposo(DIA), raros, Bateria())
