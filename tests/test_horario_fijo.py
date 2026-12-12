"""Tests del horario fijo: carga de 11 a 15 y descarga de 19 a 23, sin mirar los precios."""

from datetime import date

import pytest
from ayudas import PARAMETROS, aleatorios, precios, valle_y_pico

from simulador.dominio.bateria import Bateria, ParametrosBateria, Programa
from simulador.dominio.estrategia import Estrategia
from simulador.dominio.foto import foto_del_dia
from simulador.dominio.liquidacion import liquidar
from simulador.estrategias.horario_fijo import HorarioFijo
from simulador.estrategias.oraculo import Oraculo

DIA = date(2026, 12, 3)
ETA = PARAMETROS.eficiencia_por_sentido


def decidir(dia=DIA, estrategia=None, bateria=None, lector=precios):
    foto = foto_del_dia(dia, lector, dias_de_historia=2)
    return (estrategia or HorarioFijo()).decidir(foto, bateria or Bateria())


def test_cumple_el_contrato_y_no_preve_precios():
    assert isinstance(HorarioFijo(), Estrategia)
    assert HorarioFijo().nombre == "horario_fijo"
    assert decidir().prevision is None


@pytest.mark.parametrize(
    "dia",
    [
        date(2024, 6, 1),  # 24 horas
        date(2024, 3, 31),  # 23 horas
        date(2024, 10, 27),  # 25 horas
        date(2026, 3, 29),  # 92 cuartos
        DIA,  # 96 cuartos
        date(2026, 10, 25),  # 100 cuartos
    ],
)
def test_un_ciclo_completo_en_las_horas_del_reloj(dia):
    programa = decidir(dia).programa

    comprobacion = Bateria().comprobar(programa)
    assert comprobacion.valido, comprobacion.motivo
    assert comprobacion.salida_mwh == pytest.approx(1.6)
    for periodo, orden in zip(programa.periodos, programa.ordenes, strict=True):
        hora = periodo.inicio_peninsular.hour
        assert (orden < 0) == (11 <= hora < 15)
        assert (orden > 0) == (19 <= hora < 23)


def test_reparte_la_energia_a_potencia_constante():
    ordenes = decidir().programa.ordenes

    # 1,706 MWh comprados en 4 h y 1,501 MWh vendidos en otras 4.
    assert ordenes[44] == pytest.approx(-1.6 / ETA / 4)  # 0,426 MW
    assert ordenes[76] == pytest.approx(1.6 * ETA / 4)  # 0,375 MW
    assert len({round(x, 12) for x in ordenes[44:60]}) == 1


def test_en_el_cambio_de_hora_sigue_cargando_a_las_11_del_reloj():
    # El 25 de octubre de 2026 las 11:00 son el cuarto 48, no el 44.
    ordenes = decidir(date(2026, 10, 25)).programa.ordenes

    assert ordenes[47] == 0.0
    assert ordenes[48] < 0


def test_no_mira_los_precios():
    con_valle = decidir(lector=lambda d: precios(d, valle_y_pico()))
    al_reves = decidir(lector=lambda d: precios(d, valle_y_pico(valle=200.0, pico=-20.0)))

    assert con_valle == al_reves


def test_con_una_bateria_mas_grande_guarda_mas():
    grande = Bateria(ParametrosBateria(potencia_mw=2.0, capacidad_mwh=4.0))

    comprobacion = grande.comprobar(decidir(bateria=grande).programa)

    assert comprobacion.valido
    assert comprobacion.salida_mwh == pytest.approx(3.2)


def test_con_ventanas_cortas_guarda_lo_que_cabe():
    # Una hora a 1 MW solo sube la batería 0,938 MWh: no llega a un ciclo completo.
    decision = decidir(estrategia=HorarioFijo(11, 12, 19, 20))

    comprobacion = Bateria().comprobar(decision.programa)
    assert comprobacion.valido, comprobacion.motivo
    assert comprobacion.salida_mwh == pytest.approx(ETA)
    assert min(decision.programa.ordenes) == pytest.approx(-1.0)


def test_una_ventana_que_el_dia_no_tiene_es_reposo():
    # El 29 de marzo de 2026 el reloj salta de las 02:00 a las 03:00.
    decision = decidir(date(2026, 3, 29), HorarioFijo(2, 3, 19, 23))

    assert decision.programa == Programa.reposo(date(2026, 3, 29))


def test_otras_ventanas_llevan_otro_nombre():
    assert HorarioFijo(10, 14, 18, 22).nombre == "horario_fijo_10-14_18-22"


@pytest.mark.parametrize(
    "ventanas",
    [(15, 11, 19, 23), (11, 15, 14, 23), (11, 15, 19, 25), (-1, 3, 19, 23), (11, 11, 19, 23)],
)
def test_ventanas_imposibles(ventanas):
    with pytest.raises(ValueError, match="Ventanas imposibles"):
        HorarioFijo(*ventanas)


@pytest.mark.parametrize("dia", [DIA, date(2024, 6, 1), date(2025, 7, 14), date(2026, 10, 25)])
def test_gana_dinero_con_un_valle_solar_pero_menos_que_el_oraculo(dia):
    def lector(d):
        return precios(d, valle_y_pico())

    bateria = Bateria()
    foto = foto_del_dia(dia, lector)

    fijo = liquidar(HorarioFijo().decidir(foto, bateria).programa, lector(dia), bateria)
    techo = liquidar(Oraculo(lector).decidir(foto, bateria).programa, lector(dia), bateria)

    assert 0 < fijo.beneficio_eur < techo.beneficio_eur


@pytest.mark.parametrize("n", range(10))
def test_nunca_supera_al_oraculo(n):
    dia = date(2025, 11, 1 + n)
    bateria = Bateria()
    foto = foto_del_dia(dia, aleatorios)

    fijo = liquidar(HorarioFijo().decidir(foto, bateria).programa, aleatorios(dia), bateria)
    techo = liquidar(Oraculo(aleatorios).decidir(foto, bateria).programa, aleatorios(dia), bateria)

    assert fijo.beneficio_eur <= techo.beneficio_eur + 1e-9
