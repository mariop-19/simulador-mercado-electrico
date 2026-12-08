"""Ayudas para los tests del simulador: programas y precios de un día hechos a mano."""

from collections.abc import Callable
from datetime import date

from simulador.dominio.bateria import ParametrosBateria
from simulador.dominio.calendario import periodos_del_dia
from simulador.dominio.precios import PreciosDia

PARAMETROS = ParametrosBateria()


def ciclo(
    dia: date, parametros: ParametrosBateria = PARAMETROS, carga: int = 11, descarga: int = 19
) -> list[float]:
    """Las órdenes de un ciclo completo: llena la batería a partir de la hora ``carga``
    y la vacía a partir de la hora ``descarga`` (contadas desde las 00:00).

    Carga a plena potencia la energía que hace falta para subir del mínimo al
    máximo, y descarga lo que sale al bajar del máximo al mínimo. El último
    periodo de cada tramo lleva lo que sobra, a menos potencia.
    """
    periodos = periodos_del_dia(dia)
    ordenes = [0.0] * len(periodos)
    eta = parametros.eficiencia_por_sentido

    def tramo(desde: int, energia_en_red: float, signo: int) -> None:
        i = desde
        while energia_en_red > 1e-12:
            horas = periodos[i].horas
            potencia = min(parametros.potencia_mw, energia_en_red / horas)
            ordenes[i] = signo * potencia
            energia_en_red -= potencia * horas
            i += 1

    n = len(periodos)
    tramo(n * carga // 24, parametros.energia_util / eta, -1)  # compra 1,705 MWh
    tramo(n * descarga // 24, parametros.energia_util * eta, +1)  # vende 1,501 MWh
    return ordenes


def precios(dia: date, por_hora: Callable[[int], float] = lambda hora: 50.0) -> PreciosDia:
    """Los precios de un día sobre su calendario: ``por_hora(h)`` da el precio de la
    hora ``h`` (0 a 23, contadas como en ``ciclo``) y vale para todos sus periodos.
    """
    periodos = periodos_del_dia(dia)
    n = len(periodos)
    # La hora h son los periodos desde n·h//24, como en ``ciclo``: en los días de
    # 92 o 100 cuartos no son las horas del reloj, pero coinciden con el ciclo.
    valores = tuple(
        float(por_hora(h)) for h in range(24) for _ in range(n * h // 24, n * (h + 1) // 24)
    )
    return PreciosDia(dia=dia, periodos=periodos, valores=valores)
