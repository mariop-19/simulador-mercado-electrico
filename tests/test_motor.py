"""Tests del motor de backtest: repetible, sin mirar el futuro y tolerante a estrategias rotas."""

import math
from datetime import date, timedelta

import pandas as pd
import pytest
from ayudas import aleatorios, por_reloj, valle_y_pico

from simulador.backtest.motor import LectorConCache, ejecutar
from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Decision
from simulador.dominio.precios import SinPrecios
from simulador.estrategias.horario_fijo import HorarioFijo
from simulador.estrategias.oraculo import Oraculo
from simulador.estrategias.persistencia import Persistencia
from simulador.estrategias.registro import ESTRATEGIAS, crear
from simulador.estrategias.reposo import Reposo

INICIO = date(2026, 11, 1)
FIN = date(2026, 11, 10)


class Lector:
    """Precios aleatorios hasta el día ``hasta`` (después no hay), sin los de ``faltan``.

    Apunta cuántas veces le piden cada día.
    """

    def __init__(self, hasta=date(2030, 1, 1), faltan=()):
        self.hasta, self.faltan = hasta, set(faltan)
        self.pedidos: dict[date, int] = {}

    def __call__(self, dia):
        self.pedidos[dia] = self.pedidos.get(dia, 0) + 1
        if dia > self.hasta or dia in self.faltan:
            raise SinPrecios(f"no hay precios del {dia}")
        return aleatorios(dia)


def todas(lector):
    return crear(list(ESTRATEGIAS), lector)


def simular(inicio=INICIO, fin=FIN, lector=None, estrategias=None):
    lector = lector or Lector()
    return ejecutar(inicio, fin, estrategias or todas(lector), Bateria(), lector)


# --- Lo básico ----------------------------------------------------------------


def test_un_resultado_por_estrategia_y_dia():
    backtest = simular()

    dias = backtest.dias()
    assert backtest.dias_simulados == 10
    assert len(dias) == 40
    assert list(dias["estrategia"].unique()) == list(ESTRATEGIAS)
    assert dias["valido"].all()
    # 96 periodos por día y estrategia.
    assert len(backtest.periodos()) == 40 * 96


def test_el_resumen_es_el_cociente_de_las_sumas():
    backtest = simular()

    dias = backtest.dias()
    sumas = dias.groupby("estrategia")["beneficio_eur"].sum()
    resumen = {f.estrategia: f for f in backtest.resumen()}
    assert resumen["oraculo"].captura == 1.0
    assert resumen["persistencia"].captura == pytest.approx(
        sumas["persistencia"] / sumas["oraculo"]
    )
    assert resumen["reposo"].captura == 0.0
    # Con precios aleatorios no hay valle solar: el horario fijo puede perder dinero.
    assert resumen["horario_fijo"].captura == pytest.approx(
        sumas["horario_fijo"] / sumas["oraculo"]
    )
    assert all(f.captura <= 1.0 for f in resumen.values())


def test_sin_oraculo_no_hay_captura():
    lector = Lector()
    backtest = simular(lector=lector, estrategias=[Persistencia(), Reposo()])

    assert all(f.captura is None for f in backtest.resumen())


def test_el_error_de_prevision():
    # Todos los días iguales: la persistencia acierta y su error es 0.
    def iguales(dia):
        return por_reloj(dia, valle_y_pico())

    backtest = ejecutar(INICIO, FIN, crear(list(ESTRATEGIAS), iguales), Bateria(), iguales)

    errores = backtest.dias().groupby("estrategia")["error_prevision_eur_mwh"].mean()
    assert errores["oraculo"] == 0.0
    assert errores["persistencia"] == pytest.approx(0.0)
    assert math.isnan(errores["horario_fijo"])  # no prevé


def test_cada_dia_se_lee_una_sola_vez():
    espia = Lector(faltan=[date(2026, 10, 25)])
    # Como en la CLI: una caché compartida por el motor y el oráculo.
    lector = LectorConCache(espia)

    ejecutar(INICIO, FIN, todas(lector), Bateria(), lector)

    # Las fotos llevan 14 días de historia, pero cada uno se pide una vez.
    assert set(espia.pedidos.values()) == {1}
    assert min(espia.pedidos) == INICIO - timedelta(days=14)


def test_rango_al_reves():
    with pytest.raises(ValueError, match="anterior"):
        simular(inicio=FIN, fin=INICIO)


def test_dos_estrategias_con_el_mismo_nombre():
    with pytest.raises(ValueError, match="mismo nombre"):
        simular(estrategias=[Reposo(), Reposo()])


# --- Repetible y sin mirar el futuro --------------------------------------------


def test_repetir_el_backtest_da_lo_mismo():
    primero, segundo = simular(), simular()

    pd.testing.assert_frame_equal(primero.dias(), segundo.dias())
    pd.testing.assert_frame_equal(primero.periodos(), segundo.periodos())


def test_un_dia_solo_da_lo_mismo_que_dentro_de_un_rango():
    dia = date(2026, 11, 6)

    solo = simular(inicio=dia, fin=dia).dias()
    en_rango = simular().dias()
    en_rango = en_rango[en_rango["dia"] == dia].reset_index(drop=True)

    pd.testing.assert_frame_equal(solo, en_rango)


def test_los_datos_del_futuro_no_cambian_el_pasado():
    # El mismo día, con el almacén lleno solo hasta ese día y con un mes más.
    dia = date(2026, 11, 6)

    sin_futuro = simular(inicio=dia, fin=dia, lector=Lector(hasta=dia))
    con_futuro = simular(inicio=dia, fin=dia, lector=Lector(hasta=dia + timedelta(days=30)))

    pd.testing.assert_frame_equal(sin_futuro.dias(), con_futuro.dias())
    pd.testing.assert_frame_equal(sin_futuro.periodos(), con_futuro.periodos())


# --- Días sin precios y estrategias rotas ---------------------------------------


def test_un_dia_sin_precios_no_cuenta_para_nadie():
    falta = date(2026, 11, 4)

    backtest = simular(lector=Lector(faltan=[falta]))

    assert backtest.dias_simulados == 9
    assert falta not in set(backtest.dias()["dia"])
    assert backtest.dias_sin_precios == ((falta, f"no hay precios del {falta}"),)


class Rota:
    nombre = "rota"

    def decidir(self, foto, bateria):
        raise RuntimeError("se ha roto")


class Despistada:
    nombre = "despistada"

    def decidir(self, foto, bateria):
        return Decision(Programa.reposo(foto.dia + timedelta(days=1)))


@pytest.mark.parametrize(
    ("estrategia", "incidencia"),
    [
        (Rota(), "La estrategia falló: RuntimeError: se ha roto"),
        (Despistada(), "La estrategia devolvió un programa del 2026-11-02, no del 2026-11-01"),
    ],
)
def test_una_estrategia_rota_es_una_incidencia_y_las_demas_siguen(estrategia, incidencia):
    lector = Lector()

    backtest = simular(lector=lector, estrategias=[Oraculo(lector), estrategia, HorarioFijo()])

    dias = backtest.dias()
    rota = dias[dias["estrategia"] == estrategia.nombre]
    assert (rota["beneficio_eur"] == 0.0).all()
    assert not rota["valido"].any()
    assert rota["incidencia"].iloc[0] == incidencia
    otras = dias[dias["estrategia"] != estrategia.nombre]
    assert otras["valido"].all()
    resumen = {f.estrategia: f for f in backtest.resumen()}
    assert resumen[estrategia.nombre].incidencias == 10


def test_si_el_oraculo_falla_el_backtest_se_para():
    def roto(dia):
        raise RuntimeError("el oráculo no puede leer")

    with pytest.raises(RuntimeError, match="el oráculo no puede leer"):
        simular(estrategias=[Oraculo(roto), Reposo()])


# --- El registro --------------------------------------------------------------


def test_el_registro_crea_cada_estrategia_con_su_nombre():
    estrategias = crear(list(ESTRATEGIAS), Lector())

    assert [e.nombre for e in estrategias] == list(ESTRATEGIAS)


def test_una_estrategia_desconocida():
    with pytest.raises(KeyError, match="desconocidas: magia"):
        crear(["oraculo", "magia"], Lector())
