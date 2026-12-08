"""Tests del contrato Estrategia y del camino completo de un día: foto → decisión → liquidación."""

from datetime import date

import pytest
from ayudas import precios

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Decision, Estrategia
from simulador.dominio.foto import foto_del_dia
from simulador.dominio.liquidacion import liquidar
from simulador.estrategias.reposo import Reposo

DIA = date(2026, 12, 3)


def test_el_reposo_cumple_el_contrato():
    assert isinstance(Reposo(), Estrategia)
    assert Reposo.nombre == "reposo"


def test_cualquier_clase_con_nombre_y_decidir_cumple_el_contrato():
    # Sin heredar de nada: basta con tener los dos atributos.
    class Mia:
        nombre = "mía"

        def decidir(self, foto, bateria):
            return Decision(Programa.reposo(foto.dia))

    class SinDecidir:
        nombre = "incompleta"

    assert isinstance(Mia(), Estrategia)
    assert not isinstance(SinDecidir(), Estrategia)


def test_un_dia_entero_con_el_reposo():
    foto = foto_del_dia(DIA, precios)
    bateria = Bateria()

    decision = Reposo().decidir(foto, bateria)
    resultado = liquidar(decision.programa, precios(DIA), bateria)

    assert decision.programa.dia == DIA
    assert decision.prevision is None
    assert resultado.valido
    assert resultado.beneficio_eur == 0.0


def test_la_prevision_es_una_tupla_con_un_precio_por_periodo():
    decision = Decision(Programa.reposo(DIA), prevision=[50] * 96)

    assert decision.prevision == (50.0,) * 96


def test_una_prevision_con_otro_numero_de_periodos_es_un_error():
    with pytest.raises(ValueError, match="24 precios y el programa 96 órdenes"):
        Decision(Programa.reposo(DIA), prevision=[50.0] * 24)
