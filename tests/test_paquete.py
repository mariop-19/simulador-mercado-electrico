"""Comprobación mínima: el paquete se instala y se importa.

Sirve para que el pipeline de CI tenga algo verde desde el primer commit.
"""

import importlib


def test_el_paquete_se_importa():
    assert importlib.import_module("simulador") is not None


def test_los_subpaquetes_existen():
    for modulo in ("ingesta", "dominio", "estrategias", "backtest", "api", "nube"):
        assert importlib.import_module(f"simulador.{modulo}") is not None
