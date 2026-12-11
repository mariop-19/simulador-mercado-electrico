"""Tests del oráculo: optimiza con los precios reales de D y se liquida como el resto."""

from datetime import date

import pytest
from ayudas import precios

from simulador.dominio.bateria import Bateria
from simulador.dominio.estrategia import Estrategia
from simulador.dominio.foto import foto_del_dia
from simulador.dominio.liquidacion import liquidar
from simulador.estrategias.oraculo import Oraculo
from simulador.estrategias.reposo import Reposo

DIA = date(2026, 12, 3)


def valle_y_pico(hora: int) -> float:
    return 10.0 if hora in (11, 12) else 120.0 if hora in (19, 20) else 50.0


class Lector:
    """Precios de ``valle_y_pico`` para cualquier día, y apunta qué días le piden."""

    def __init__(self):
        self.pedidos = []

    def __call__(self, dia):
        self.pedidos.append(dia)
        return precios(dia, valle_y_pico)


def test_el_oraculo_cumple_el_contrato():
    assert isinstance(Oraculo(Lector()), Estrategia)
    assert Oraculo.nombre == "oraculo"


def test_lee_los_precios_reales_del_dia_que_programa():
    lector = Lector()
    foto = foto_del_dia(DIA, precios, dias_de_historia=3)

    decision = Oraculo(lector).decidir(foto, Bateria())

    # La trampa, y solo esa: el día D y nada más.
    assert lector.pedidos == [DIA]
    assert decision.prevision == precios(DIA, valle_y_pico).valores


def test_un_dia_entero_con_el_oraculo():
    lector = Lector()
    bateria = Bateria()
    foto = foto_del_dia(DIA, lector)

    decision = Oraculo(lector).decidir(foto, bateria)
    oraculo = liquidar(decision.programa, lector(DIA), bateria)
    reposo = liquidar(Reposo().decidir(foto, bateria).programa, lector(DIA), bateria)

    assert oraculo.valido
    assert oraculo.beneficio_eur == pytest.approx(163.056, abs=1e-3)
    assert oraculo.beneficio_eur >= reposo.beneficio_eur
