"""Ayudas para los tests del simulador: programas, precios y almacenes de prueba."""

import random
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from simulador.dominio.bateria import ParametrosBateria
from simulador.dominio.calendario import periodos_del_dia
from simulador.dominio.canonico import tabla
from simulador.dominio.precios import PreciosDia
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.comun import PuntoPrecio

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


def valle_y_pico(valle: float = 10.0, pico: float = 120.0, resto: float = 50.0):
    """Para ``precios``: ``valle`` de 11:00 a 13:00, ``pico`` de 19:00 a 21:00 y ``resto``
    el resto del día. Con los valores por defecto, el ciclo óptimo gana 163,06 €."""
    return lambda hora: valle if hora in (11, 12) else pico if hora in (19, 20) else resto


def aleatorios(dia: date) -> PreciosDia:
    """Precios entre −50 y 250 €/MWh, distintos cada día pero siempre los mismos para un día."""
    rnd = random.Random(dia.toordinal())
    periodos = periodos_del_dia(dia)
    valores = tuple(rnd.uniform(-50.0, 250.0) for _ in periodos)
    return PreciosDia(dia=dia, periodos=periodos, valores=valores)


def por_reloj(dia: date, por_hora: Callable[[int], float]) -> PreciosDia:
    """Como ``precios``, pero ``por_hora(h)`` se aplica a la hora h del reloj peninsular.

    En los días de cambio de hora no es lo mismo: el 25 de octubre de 2026, las
    11:00 del reloj son el cuarto 48, no el 44. Con esta, dos días con la misma
    ``por_hora`` son iguales hora a hora aunque tengan distinto número de periodos.
    """
    periodos = periodos_del_dia(dia)
    valores = tuple(float(por_hora(p.inicio_peninsular.hour)) for p in periodos)
    return PreciosDia(dia=dia, periodos=periodos, valores=valores)


def llenar(raiz: Path, desde: date, hasta: date, fuente: str = "esios", faltan=()) -> None:
    """Guarda en el almacén de ``raiz`` los precios de ``desde`` a ``hasta``.

    Los días de ``faltan`` no se guardan: sirven para probar qué pasa con un día
    que no está.
    """
    almacen = Almacen(raiz)
    dia = desde
    while dia <= hasta:
        if dia not in faltan:
            dados = aleatorios(dia)
            puntos = [
                PuntoPrecio(inicio=p.inicio, duracion=p.duracion, valor=v)
                for p, v in zip(dados.periodos, dados.valores, strict=True)
            ]
            almacen.guardar_dia(fuente, "600", dia, tabla(fuente, "600", "ES", "EUR/MWh", puntos))
        dia += timedelta(days=1)
