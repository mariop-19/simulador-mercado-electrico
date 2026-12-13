"""Tests del caso de uso: una petición se valida sola, se lanza y queda guardada.

Es el camino que seguirán por igual el comando y el ``POST /backtests`` de la
fase 3, así que lo que se prueba aquí vale para los dos.
"""

from datetime import date

import pandas as pd
import pytest
from ayudas import llenar

from simulador.backtest.metricas import cargar
from simulador.backtest.servicio import ErrorDePeticion, Peticion, lanzar
from simulador.dominio.bateria import ParametrosBateria
from simulador.estrategias.registro import ESTRATEGIAS

INICIO, FIN = date(2026, 11, 1), date(2026, 11, 5)


@pytest.fixture
def datos(tmp_path):
    """Una carpeta de datos con precios desde mediados de octubre hasta el 5 de noviembre."""
    llenar(tmp_path, date(2026, 10, 15), FIN)
    return tmp_path


def peticion(datos, **cambios) -> Peticion:
    return Peticion(**{"inicio": INICIO, "fin": FIN, "data_dir": datos, **cambios})


# --- la petición se valida sola -----------------------------------------------


@pytest.mark.parametrize(
    ("cambios", "mensaje"),
    [
        ({"inicio": date(2026, 11, 6)}, "es anterior a inicio"),
        ({"dias_de_historia": -1}, "no pueden ser negativos"),
        ({"fuente": "entsoe"}, "No hay precios de entsoe"),
        ({"estrategias": ("magia",)}, "Estrategias desconocidas: magia"),
    ],
)
def test_peticiones_que_no_se_pueden_ejecutar(tmp_path, cambios, mensaje):
    """Falla al construirla, antes de tocar el almacén: no hay petición inválida."""
    with pytest.raises(ErrorDePeticion, match=mensaje):
        peticion(tmp_path, **cambios)


def test_sin_estrategias_son_todas_las_del_catalogo(tmp_path):
    assert peticion(tmp_path).estrategias == tuple(ESTRATEGIAS)


def test_el_orden_es_el_que_se_pide_y_sin_repetidas(tmp_path):
    pedidas = ("reposo", "oraculo", "reposo")

    assert peticion(tmp_path, estrategias=pedidas).estrategias == ("reposo", "oraculo")


# --- lanzar --------------------------------------------------------------------


def test_lanzar_simula_guarda_y_mide(datos):
    lanzamiento = lanzar(peticion(datos))

    assert lanzamiento.backtest.dias_simulados == 5
    assert lanzamiento.backtest.dias_sin_precios == ()
    assert str(lanzamiento.fuente) == "esios 600 ES"
    assert lanzamiento.carpeta is not None
    assert lanzamiento.carpeta.name.endswith("_2026-11-01_2026-11-05")
    assert lanzamiento.metricas().loc["oraculo", "captura"] == 1.0

    # Lo que queda en disco es lo mismo que lo que se acaba de medir.
    guardado = cargar(lanzamiento.carpeta)
    assert guardado.estrategias == list(ESTRATEGIAS)
    pd.testing.assert_frame_equal(guardado.metricas(), lanzamiento.metricas())


def test_los_dias_que_faltan_no_se_simulan_y_se_listan(tmp_path):
    llenar(tmp_path, date(2026, 10, 15), FIN, faltan=[date(2026, 11, 3)])

    lanzamiento = lanzar(peticion(tmp_path, estrategias=("reposo",)))

    assert lanzamiento.backtest.dias_simulados == 4
    assert [dia for dia, _ in lanzamiento.backtest.dias_sin_precios] == [date(2026, 11, 3)]


def test_sin_ningun_dia_no_se_guarda_nada(tmp_path):
    """El almacén está vacío: no hay resultados que guardar, ni carpeta que devolver."""
    lanzamiento = lanzar(peticion(tmp_path))

    assert lanzamiento.backtest.dias_simulados == 0
    assert lanzamiento.carpeta is None
    assert not (tmp_path / "resultados").exists()


def test_la_bateria_de_la_peticion_es_la_que_se_simula_y_se_guarda(datos):
    grande = ParametrosBateria(potencia_mw=2.0, capacidad_mwh=4.0)

    lanzamiento = lanzar(peticion(datos, bateria=grande, estrategias=("oraculo",)))

    assert cargar(lanzamiento.carpeta).bateria == grande
    # Con el doble de batería se gana más en los mismos días.
    con_la_normal = lanzar(peticion(datos, estrategias=("oraculo",)))
    assert (
        lanzamiento.metricas().loc["oraculo", "beneficio_eur"]
        > con_la_normal.metricas().loc["oraculo", "beneficio_eur"]
    )


def test_la_misma_peticion_dos_veces_da_lo_mismo(datos):
    """La regla de oro, por el camino del servicio: dos ejecuciones iguales, dos carpetas."""
    primera = lanzar(peticion(datos))
    segunda = lanzar(peticion(datos))

    assert primera.carpeta != segunda.carpeta
    pd.testing.assert_frame_equal(primera.backtest.dias(), segunda.backtest.dias())
    pd.testing.assert_frame_equal(primera.backtest.periodos(), segunda.backtest.periodos())
