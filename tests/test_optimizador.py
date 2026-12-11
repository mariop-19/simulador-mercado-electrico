"""Tests del optimizador: siempre válido, nunca negativo y nunca superado (ADR-0001 y 0004).

El oráculo es la referencia de todas las cifras: si su optimización falla, todos
los % de captura están mal. Por eso, además de casos calculados a mano, se
compara con un competidor independiente: una programación dinámica que prueba
todos los programas cuya energía almacenada se mueve en una rejilla de 0,1 MWh.
"""

import random
from datetime import date, timedelta

import pytest
from ayudas import PARAMETROS, ciclo, precios

from simulador.dominio.bateria import Bateria, ParametrosBateria, Programa
from simulador.dominio.calendario import periodos_del_dia
from simulador.dominio.liquidacion import liquidar
from simulador.dominio.precios import PreciosDia
from simulador.estrategias.optimizador import optimizar

DIA = date(2026, 12, 3)
ETA = PARAMETROS.eficiencia_por_sentido
BENEFICIO_VALLE_Y_PICO = 120.0 * 1.6 * ETA - 10.0 * 1.6 / ETA  # 163,06 €


def valle_y_pico(valle: float, pico: float, resto: float = 50.0):
    """``valle`` de 11:00 a 13:00, ``pico`` de 19:00 a 21:00 y ``resto`` el resto del día."""
    return lambda hora: valle if hora in (11, 12) else pico if hora in (19, 20) else resto


def beneficio_optimo(dia, por_hora, bateria=None):
    """Optimiza con los precios de ``por_hora`` y liquida con esos mismos precios."""
    bateria = bateria or Bateria()
    reales = precios(dia, por_hora)
    programa = optimizar(dia, reales.valores, bateria)
    return liquidar(programa, reales, bateria), programa


def dias_aleatorios(n: int, semilla: int = 2026):
    """``n`` días de 2024 a 2026 con precios entre −50 y 250 €/MWh, siempre los mismos."""
    rnd = random.Random(semilla)
    for _ in range(n):
        dia = date(2024, 1, 1) + timedelta(days=rnd.randrange(3 * 365))
        valores = [rnd.uniform(-50.0, 250.0) for _ in periodos_del_dia(dia)]
        yield PreciosDia(dia=dia, periodos=periodos_del_dia(dia), valores=tuple(valores))


# --- Casos calculados a mano -------------------------------------------------


def test_con_precios_planos_no_hace_nada():
    resultado, programa = beneficio_optimo(DIA, lambda hora: 50.0)

    assert programa == Programa.reposo(DIA)
    assert resultado.beneficio_eur == 0.0


@pytest.mark.parametrize(
    ("pico", "hace_algo"),
    [
        (56.0, False),  # 56 / 50 = 1,12: no cubre las pérdidas (1 / 0,88 = 1,136)
        (58.0, True),  # 58 / 50 = 1,16: sí
    ],
)
def test_solo_arbitra_si_la_diferencia_cubre_las_perdidas(pico, hace_algo):
    resultado, programa = beneficio_optimo(DIA, valle_y_pico(50.0, pico, resto=53.0))

    assert (programa != Programa.reposo(DIA)) is hace_algo
    assert (resultado.beneficio_eur > 0) is hace_algo


@pytest.mark.parametrize(
    "dia",
    [date(2024, 6, 1), date(2026, 3, 29), DIA, date(2026, 10, 25)],  # 24, 92, 96 y 100 periodos
)
def test_carga_en_el_valle_y_descarga_en_el_pico(dia):
    resultado, programa = beneficio_optimo(dia, valle_y_pico(10.0, 120.0))

    assert resultado.valido
    assert resultado.beneficio_eur == pytest.approx(BENEFICIO_VALLE_Y_PICO)
    # Lo mismo que el ciclo hecho a mano, que es el óptimo de estos precios.
    a_mano = liquidar(Programa(dia, ciclo(dia)), precios(dia, valle_y_pico(10.0, 120.0)), Bateria())
    assert resultado.beneficio_eur == pytest.approx(a_mano.beneficio_eur)


def test_con_precios_negativos_le_pagan_por_cargar():
    # Todo el día a −30 €/MWh: cargar cobra, descargar cuesta. Como hay que acabar
    # en el mínimo, lo que carga lo tiene que descargar, pero cobra por más
    # energía (1,706 MWh) de la que paga (1,501 MWh): las pérdidas le dan dinero.
    resultado, _ = beneficio_optimo(DIA, lambda hora: -30.0)

    assert resultado.valido
    assert resultado.beneficio_eur == pytest.approx(30.0 * (1.6 / ETA - 1.6 * ETA))


def test_si_la_degradacion_cuesta_mas_que_la_diferencia_no_hace_nada():
    cara = Bateria(ParametrosBateria(coste_degradacion_eur_mwh=200.0))

    resultado, programa = beneficio_optimo(DIA, valle_y_pico(10.0, 120.0), cara)

    assert programa == Programa.reposo(DIA)
    assert resultado.beneficio_eur == 0.0


def test_una_bateria_el_doble_de_grande_gana_el_doble():
    grande = Bateria(ParametrosBateria(potencia_mw=2.0, capacidad_mwh=4.0))

    resultado, _ = beneficio_optimo(DIA, valle_y_pico(10.0, 120.0), grande)

    assert resultado.beneficio_eur == pytest.approx(2 * BENEFICIO_VALLE_Y_PICO)


def test_respeta_el_ciclo_diario_aunque_haya_dos_oportunidades():
    # Dos valles y dos picos: con un ciclo al día solo aprovecha uno.
    def dos_ciclos(hora):
        return {2: 0.0, 3: 0.0, 7: 200.0, 8: 200.0, 11: 10.0, 12: 10.0, 19: 120.0, 20: 120.0}.get(
            hora, 50.0
        )

    resultado, _ = beneficio_optimo(DIA, dos_ciclos)

    assert resultado.salida_mwh == pytest.approx(1.6)
    assert resultado.beneficio_eur == pytest.approx(200.0 * 1.6 * ETA - 0.0)


# --- Propiedades con precios aleatorios ----------------------------------------


@pytest.mark.parametrize("reales", list(dias_aleatorios(60)), ids=lambda p: str(p.dia))
def test_siempre_valido_nunca_negativo_y_mejor_que_el_ciclo_a_mano(reales):
    bateria = Bateria()

    programa = optimizar(reales.dia, reales.valores, bateria)
    resultado = liquidar(programa, reales, bateria)

    assert resultado.valido, resultado.incidencia
    assert resultado.beneficio_eur >= 0.0
    a_mano = liquidar(Programa(reales.dia, ciclo(reales.dia)), reales, bateria)
    assert resultado.beneficio_eur >= a_mano.beneficio_eur - 1e-9


def programacion_dinamica(reales, parametros=PARAMETROS, paso=0.1):
    """El mejor programa cuya energía almacenada se mueve en saltos de ``paso`` MWh.

    El estado es (energía, energía que ya ha salido), los dos en la rejilla. En
    cada periodo prueba todos los saltos que permite la potencia. Todos los
    programas que recorre cumplen las reglas, así que su óptimo es una cota
    inferior del verdadero: el optimizador nunca puede dar menos.
    """
    eta = parametros.eficiencia_por_sentido
    niveles = round(parametros.energia_util / paso)
    mejor = {(0, 0): (0.0, [])}  # (nivel, salida) -> (beneficio, órdenes)
    for periodo, precio in zip(reales.periodos, reales.valores, strict=True):
        h = periodo.horas
        sube = int(parametros.potencia_mw * h * eta / paso + 1e-9)
        baja = int(parametros.potencia_mw * h / eta / paso + 1e-9)
        siguiente = {}
        for (nivel, salida), (valor, ordenes) in mejor.items():
            for salto in range(-baja, sube + 1):
                nuevo = nivel + salto
                if not 0 <= nuevo <= niveles:
                    continue
                if salto >= 0:  # carga: la red da salto·paso/η
                    orden = -salto * paso / eta / h
                    nueva_salida = salida
                else:  # descarga: la red recibe |salto|·paso·η
                    orden = -salto * paso * eta / h
                    nueva_salida = salida - salto
                if nueva_salida > niveles * parametros.ciclos_por_dia:
                    continue
                total = valor + precio * orden * h
                clave = (nuevo, nueva_salida)
                if clave not in siguiente or total > siguiente[clave][0]:
                    siguiente[clave] = (total, [*ordenes, orden])
        mejor = siguiente
    return max((v for (nivel, _), v in mejor.items() if nivel == 0), key=lambda v: v[0])


@pytest.mark.parametrize(
    "reales",
    [p for p in dias_aleatorios(40, semilla=7) if len(p.valores) <= 24][:4]
    + [next(p for p in dias_aleatorios(40, semilla=8) if len(p.valores) >= 92)],
    ids=lambda p: str(p.dia),
)
def test_ningun_programa_de_la_rejilla_supera_al_optimizador(reales):
    bateria = Bateria()
    valor, ordenes = programacion_dinamica(reales)

    # La programación dinámica es correcta: su programa es válido y vale lo que dice.
    de_la_rejilla = liquidar(Programa(reales.dia, ordenes), reales, bateria)
    assert de_la_rejilla.valido, de_la_rejilla.incidencia
    assert de_la_rejilla.beneficio_eur == pytest.approx(valor)

    optimo = liquidar(optimizar(reales.dia, reales.valores, bateria), reales, bateria)
    assert optimo.beneficio_eur >= valor - 1e-6
    # Y el test dice algo: la rejilla se queda cerca (98-99,8 % en estos días), así
    # que el optimizador está superando a un competidor fuerte, no a uno de paja.
    assert valor >= 0.95 * optimo.beneficio_eur


def test_los_mismos_precios_dan_el_mismo_programa():
    reales = next(dias_aleatorios(1, semilla=3))

    primero = optimizar(reales.dia, reales.valores, Bateria())
    segundo = optimizar(reales.dia, reales.valores, Bateria())

    assert primero == segundo


# --- Errores -----------------------------------------------------------------


def test_sin_un_precio_por_periodo_es_un_error():
    with pytest.raises(ValueError, match="tiene 96 periodos y hay 24 precios"):
        optimizar(DIA, [50.0] * 24, Bateria())


def test_un_precio_que_no_es_un_numero_es_un_error():
    with pytest.raises(ValueError, match="no son números"):
        optimizar(DIA, [50.0] * 95 + [float("nan")], Bateria())
