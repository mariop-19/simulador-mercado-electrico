"""Tests del catálogo de estrategias: que lo que dice de cada una es verdad.

El catálogo es la única lista de estrategias del proyecto: de él salen las
opciones del comando y, en la fase 3, la respuesta de ``GET /estrategias``. Si
una entrada miente —dice que prevé precios y no los prevé—, miente también lo
que se publica.
"""

from datetime import date

import pytest
from ayudas import aleatorios

from simulador.dominio.bateria import Bateria
from simulador.dominio.estrategia import Estrategia
from simulador.dominio.foto import foto_del_dia
from simulador.estrategias.oraculo import Oraculo
from simulador.estrategias.registro import ESTRATEGIAS, crear

DIA = date(2026, 11, 10)
NOMBRES = list(ESTRATEGIAS)


@pytest.fixture
def foto():
    """La foto de un día con una semana de precios detrás."""
    return foto_del_dia(DIA, aleatorios, 7)


@pytest.mark.parametrize("nombre", NOMBRES)
def test_cada_entrada_se_llama_como_su_clave_y_tiene_descripcion(nombre):
    entrada = ESTRATEGIAS[nombre]
    (estrategia,) = crear([nombre], aleatorios)

    assert entrada.nombre == nombre
    assert estrategia.nombre == nombre
    assert entrada.descripcion.strip()
    assert isinstance(estrategia, Estrategia)


@pytest.mark.parametrize("nombre", NOMBRES)
def test_preve_precios_dice_la_verdad(nombre, foto):
    """Lo que el catálogo promete es lo que la estrategia entrega: la previsión da el MAE."""
    (estrategia,) = crear([nombre], aleatorios)

    decision = estrategia.decidir(foto, Bateria())

    assert (decision.prevision is not None) == ESTRATEGIAS[nombre].preve_precios


def test_solo_el_oraculo_hace_trampa():
    """Si alguna más viera los precios reales, el 100 % de captura dejaría de ser el techo."""
    tramposas = [e.nombre for e in ESTRATEGIAS.values() if e.hace_trampa]

    assert tramposas == [Oraculo.nombre]
