"""Tests de las métricas: captura, peor racha, error de previsión, ciclos y captura por mes."""

import math
from datetime import UTC, date, datetime, time, timedelta

import pandas as pd
import pytest
from ayudas import aleatorios

from simulador.backtest.metricas import (
    Racha,
    beneficio_acumulado,
    captura_por_mes,
    cargar,
    ejecucion,
    ejecuciones,
    error_de_prevision,
    metricas,
    peor_racha,
    ultima_ejecucion,
)
from simulador.backtest.motor import ejecutar
from simulador.backtest.resultados import Fuente, guardar
from simulador.dominio.bateria import Bateria, ParametrosBateria
from simulador.estrategias.registro import ESTRATEGIAS, crear

D = [date(2026, 11, k) for k in range(1, 8)]


def tabla_dias(beneficios: dict[str, list[float]], dias=D, salida=1.6) -> pd.DataFrame:
    """Una tabla ``dias`` mínima: el beneficio de cada estrategia cada día."""
    filas = [
        {
            "estrategia": nombre,
            "dia": dia,
            "beneficio_eur": b,
            "valido": True,
            "salida_mwh": salida if nombre != "reposo" else 0.0,
        }
        for nombre, valores in beneficios.items()
        for dia, b in zip(dias, valores, strict=True)
    ]
    return pd.DataFrame(filas)


def sin_periodos() -> pd.DataFrame:
    return pd.DataFrame(columns=["estrategia", "precio_eur_mwh", "prevision_eur_mwh"])


# --- peor_racha ---------------------------------------------------------------


def test_la_peor_racha_es_la_mayor_caida_desde_un_maximo():
    # Acumulado: 10, 30, 25, 5, 15, 40, 35. Del máximo 30 (día 2) baja hasta 5 (día 4).
    racha = peor_racha(D, [10, 20, -5, -20, 10, 25, -5])

    assert racha == Racha(25.0, D[2], D[3])


def test_sin_caidas_la_peor_racha_es_cero():
    assert peor_racha(D, [1, 2, 3, 0, 4, 5, 6]) == Racha(0.0, None, None)


def test_si_pierde_desde_el_principio_la_caida_cuenta_desde_cero():
    racha = peor_racha(D[:3], [-10, -5, 20])

    assert racha == Racha(15.0, D[0], D[1])


def test_dos_caidas_gana_la_mayor_aunque_sea_la_primera():
    # Acumulado: 50, 10, 60, 40. La primera cae 40; la segunda, 20.
    assert peor_racha(D[:4], [50, -40, 50, -20]) == Racha(40.0, D[1], D[1])


# --- error_de_prevision -------------------------------------------------------


def test_el_error_es_la_media_sobre_periodos_no_sobre_dias():
    # Un día con 3 periodos de error 10 y otro con 1 periodo de error 50: la media
    # sobre periodos es 20; la de las medias diarias sería 30.
    periodos = pd.DataFrame(
        {
            "precio_eur_mwh": [100.0, 100.0, 100.0, 100.0],
            "prevision_eur_mwh": [110.0, 90.0, 110.0, 150.0],
        }
    )

    assert error_de_prevision(periodos) == 20.0


def test_sin_prevision_el_error_no_esta_definido():
    periodos = pd.DataFrame({"precio_eur_mwh": [100.0], "prevision_eur_mwh": [math.nan]})

    assert math.isnan(error_de_prevision(periodos))


# --- metricas -----------------------------------------------------------------


def test_la_captura_es_el_cociente_de_las_sumas():
    dias = tabla_dias(
        {
            "oraculo": [100, 100, 100, 100, 100, 100, 100],
            "persistencia": [90, 80, 100, 70, 95, 85, 40],
            "reposo": [0] * 7,
        }
    )

    tabla = metricas(dias, sin_periodos(), ParametrosBateria())

    assert list(tabla.index) == ["oraculo", "persistencia", "reposo"]
    assert tabla.loc["oraculo", "captura"] == 1.0
    assert tabla.loc["persistencia", "captura"] == pytest.approx(560 / 700)
    assert tabla.loc["persistencia", "beneficio_dia_eur"] == pytest.approx(80.0)
    assert tabla.loc["reposo", "captura"] == 0.0


def test_sin_oraculo_o_con_oraculo_a_cero_no_hay_captura():
    sin_oraculo = metricas(tabla_dias({"reposo": [0] * 7}), sin_periodos(), ParametrosBateria())
    oraculo_a_cero = metricas(
        tabla_dias({"oraculo": [0] * 7, "reposo": [0] * 7}), sin_periodos(), ParametrosBateria()
    )

    assert math.isnan(sin_oraculo.loc["reposo", "captura"])
    assert math.isnan(oraculo_a_cero.loc["reposo", "captura"])


def test_peor_racha_ciclos_y_dias_con_perdidas():
    dias = tabla_dias({"oraculo": [10, 20, -5, -20, 10, 25, -5]}, salida=0.8)

    fila = metricas(dias, sin_periodos(), ParametrosBateria()).loc["oraculo"]

    assert fila["peor_racha_eur"] == -25.0
    assert (fila["peor_racha_desde"], fila["peor_racha_hasta"]) == (D[2], D[3])
    assert fila["dias_con_perdidas"] == 3
    # 7 días sacando 0,8 MWh con 1,6 MWh útiles: medio ciclo al día.
    assert fila["ciclos"] == pytest.approx(3.5)
    assert fila["ciclos_dia"] == pytest.approx(0.5)


def test_los_ciclos_dependen_de_la_bateria_configurada():
    dias = tabla_dias({"oraculo": [1] * 7}, salida=3.2)
    grande = ParametrosBateria(capacidad_mwh=4.0)  # 3,2 MWh útiles

    assert metricas(dias, sin_periodos(), grande).loc["oraculo", "ciclos"] == pytest.approx(7.0)


def test_el_orden_de_las_filas_se_puede_dar():
    dias = tabla_dias({"oraculo": [1] * 7, "reposo": [0] * 7})

    tabla = metricas(dias, sin_periodos(), ParametrosBateria(), ["reposo", "oraculo"])

    assert list(tabla.index) == ["reposo", "oraculo"]


# --- Series para el informe --------------------------------------------------


def test_el_beneficio_acumulado():
    dias = tabla_dias({"oraculo": [1, 2, 3, 4, 5, 6, 7], "reposo": [0] * 7})

    acumulado = beneficio_acumulado(dias)

    assert list(acumulado.columns) == ["oraculo", "reposo"]
    assert list(acumulado["oraculo"]) == [1, 3, 6, 10, 15, 21, 28]


def test_la_captura_de_cada_mes_es_su_propio_cociente():
    dias_ = [date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1), date(2026, 11, 2)]
    dias = tabla_dias({"oraculo": [100, 100, 0, 0], "persistencia": [50, 100, 10, -10]}, dias=dias_)

    por_mes = captura_por_mes(dias)

    assert list(por_mes.index) == ["2026-10", "2026-11"]
    assert por_mes.loc["2026-10", "persistencia"] == pytest.approx(0.75)
    # En noviembre el oráculo no ganó nada: la captura no está definida.
    assert math.isnan(por_mes.loc["2026-11", "persistencia"])


# --- cargar lo que guarda el backtest ----------------------------------------


def test_cargar_lee_lo_que_guarda_el_backtest(tmp_path):
    inicio, fin = date(2026, 11, 1), date(2026, 11, 3)
    backtest = ejecutar(inicio, fin, crear(list(ESTRATEGIAS), aleatorios), Bateria(), aleatorios)
    momentos = [datetime(2026, 12, 13, 10, 0, tzinfo=UTC) + timedelta(hours=k) for k in range(2)]
    for ahora in momentos:
        guardar(
            backtest,
            tmp_path,
            Fuente("esios", "600", "ES"),
            ParametrosBateria(),
            14,
            time(12),
            ahora=ahora,
        )

    carpeta = ultima_ejecucion(tmp_path)
    resultados = cargar(carpeta)

    assert carpeta.name.startswith("20261213T110000Z")  # la segunda, la más reciente
    assert resultados.estrategias == list(ESTRATEGIAS)
    assert resultados.bateria == ParametrosBateria()
    pd.testing.assert_frame_equal(
        resultados.metricas(),
        metricas(backtest.dias(), backtest.periodos(), ParametrosBateria(), list(ESTRATEGIAS)),
    )


def test_sin_ejecuciones_guardadas(tmp_path):
    with pytest.raises(FileNotFoundError, match="No hay ningún backtest"):
        ultima_ejecucion(tmp_path)

    assert ejecuciones(tmp_path) == []


# --- el catálogo de ejecuciones guardadas ------------------------------------


def guardar_varias(raiz, cuantas, inicio=date(2026, 11, 1), fin=date(2026, 11, 2)) -> list[str]:
    """Guarda ``cuantas`` ejecuciones de un reposo, una por hora, y devuelve sus nombres."""
    backtest = ejecutar(inicio, fin, crear(["reposo"], aleatorios), Bateria(), aleatorios)
    nombres = []
    for k in range(cuantas):
        carpeta = guardar(
            backtest,
            raiz,
            Fuente("esios", "600", "ES"),
            ParametrosBateria(),
            14,
            time(12),
            ahora=datetime(2026, 12, 13, 10, 0, tzinfo=UTC) + timedelta(hours=k),
        )
        nombres.append(carpeta.name)
    return nombres


def test_las_ejecuciones_salen_de_la_mas_reciente_a_la_mas_antigua(tmp_path):
    nombres = guardar_varias(tmp_path, 3)

    guardadas = ejecuciones(tmp_path)

    assert [e.nombre for e in guardadas] == list(reversed(nombres))
    assert guardadas[0].carpeta == ultima_ejecucion(tmp_path)


def test_la_ficha_dice_con_que_se_calculo_sin_leer_las_tablas(tmp_path):
    guardar_varias(tmp_path, 1, date(2026, 11, 1), date(2026, 11, 2))

    (guardada,) = ejecuciones(tmp_path)

    assert guardada.datos["inicio"] == "2026-11-01"
    assert guardada.datos["fin"] == "2026-11-02"
    assert guardada.datos["estrategias"] == ["reposo"]
    assert guardada.datos["bateria"] == ParametrosBateria().model_dump()
    # Y las tablas siguen estando para quien las quiera.
    assert len(guardada.cargar().dias) == 2


def test_una_ejecucion_a_medias_no_cuenta(tmp_path):
    """Una carpeta sin ejecucion.json es una ejecución que se cortó: no se lista."""
    nombres = guardar_varias(tmp_path, 1)
    (tmp_path / "resultados" / "20261213T120000Z_a_medias").mkdir()

    guardadas = ejecuciones(tmp_path)

    assert [e.nombre for e in guardadas] == nombres
    assert ultima_ejecucion(tmp_path).name == nombres[0]


def test_buscar_una_ejecucion_por_su_nombre(tmp_path):
    nombres = guardar_varias(tmp_path, 2)

    assert ejecucion(tmp_path, nombres[0]).nombre == nombres[0]


@pytest.mark.parametrize("nombre", ["no-existe", "../../otra-carpeta", ""])
def test_un_nombre_que_no_esta_guardado(tmp_path, nombre):
    """Ni siquiera uno que sea una ruta: se busca en la lista, no se construye la ruta."""
    guardar_varias(tmp_path, 1)

    with pytest.raises(FileNotFoundError, match="No hay ningún backtest guardado"):
        ejecucion(tmp_path, nombre)
