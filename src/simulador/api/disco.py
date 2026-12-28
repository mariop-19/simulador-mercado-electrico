"""Los lectores de la API sobre el disco: lo que hay hoy detrás de los puertos (ADR-0006).

No calculan ni guardan nada: traducen. Los precios salen del
``ingesta.Almacen`` y los backtests del catálogo de ``backtest.metricas``, que
son los mismos que usan la CLI y el informe. Aquí solo se les da la forma plana
que esperan los puertos.

En la fase 4 habrá otro módulo como este contra DynamoDB, y lo único que cambia
es ``api.dependencias``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pandas as pd

from simulador.api.puertos import (
    MetricasDeEstrategia,
    PeriodoConPrecio,
    SeriePrecios,
    SinEjecucion,
)
from simulador.backtest.metricas import Ejecucion, ejecucion, ejecuciones
from simulador.ingesta.almacen import Almacen

# La unidad que se declara cuando el rango no trae ningún periodo y no hay de
# dónde leerla: es la de todas las series de precios del proyecto.
UNIDAD_POR_DEFECTO = "EUR/MWh"


class PreciosEnDisco:
    """Lee los precios de los Parquet canónicos de una carpeta de datos."""

    def __init__(self, raiz: Path) -> None:
        self._almacen = Almacen(raiz)

    def precios(self, fuente: str, serie: str, zona: str, desde: date, hasta: date) -> SeriePrecios:
        datos = self._almacen.leer(fuente, serie, desde, hasta)
        de_la_zona = datos[datos["zona"] == zona]
        periodos = tuple(
            PeriodoConPrecio(
                inicio=fila.inicio.to_pydatetime(),
                duracion=fila.duracion.to_pytimedelta(),
                precio_eur_mwh=float(fila.valor),
            )
            for fila in de_la_zona.itertuples(index=False)
        )
        unidades = set(de_la_zona["unidad"])
        return SeriePrecios(
            fuente=fuente,
            serie=serie,
            zona=zona,
            # Una serie mezcla de unidades no debería existir; si existe, que se
            # vea en la respuesta en vez de elegir una y callar.
            unidad=", ".join(sorted(unidades)) or UNIDAD_POR_DEFECTO,
            periodos=periodos,
        )


class ResultadosEnDisco:
    """Lee los backtests guardados en ``<raiz>/resultados``."""

    def __init__(self, raiz: Path) -> None:
        self._raiz = Path(raiz)

    def ejecuciones(self) -> Sequence[dict]:
        return [_ficha(guardada) for guardada in ejecuciones(self._raiz)]

    def ejecucion(self, nombre: str) -> dict:
        return _ficha(self._buscar(nombre))

    def metricas(self, nombre: str) -> Sequence[MetricasDeEstrategia]:
        resultados = self._buscar(nombre).cargar()
        return [
            _metricas_de(str(estrategia), fila)
            for estrategia, fila in resultados.metricas().iterrows()
        ]

    def _buscar(self, nombre: str) -> Ejecucion:
        """La ejecución guardada, o ``SinEjecucion``.

        ``metricas.ejecucion`` la busca en la lista de lo guardado, así que un
        nombre que venga de la URL no puede señalar fuera de la carpeta.
        """
        try:
            return ejecucion(self._raiz, nombre)
        except FileNotFoundError as error:
            raise SinEjecucion(str(error)) from error


def _ficha(guardada: Ejecucion) -> dict:
    """La ficha de una ejecución: lo que se apuntó al guardarla, más su nombre."""
    return {"nombre": guardada.nombre, **guardada.datos}


def _metricas_de(estrategia: str, fila: pd.Series) -> MetricasDeEstrategia:
    return MetricasDeEstrategia(
        estrategia=estrategia,
        dias=int(fila["dias"]),
        beneficio_eur=float(fila["beneficio_eur"]),
        beneficio_dia_eur=float(fila["beneficio_dia_eur"]),
        captura=_sin_nan(fila["captura"]),
        error_prevision_eur_mwh=_sin_nan(fila["error_prevision_eur_mwh"]),
        peor_racha_eur=float(fila["peor_racha_eur"]),
        peor_racha_desde=fila["peor_racha_desde"],
        peor_racha_hasta=fila["peor_racha_hasta"],
        ciclos=float(fila["ciclos"]),
        ciclos_dia=float(fila["ciclos_dia"]),
        dias_con_perdidas=int(fila["dias_con_perdidas"]),
        incidencias=int(fila["incidencias"]),
    )


def _sin_nan(valor: float) -> float | None:
    """``None`` donde las métricas ponen ``nan``, que no existe en JSON."""
    return None if math.isnan(valor) else float(valor)
