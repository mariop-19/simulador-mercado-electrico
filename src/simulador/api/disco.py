"""Lo que hay hoy detrás de los puertos de la API: el disco (ADR-0006).

Aquí no se calcula nada: se traduce. Los precios salen del ``ingesta.Almacen``,
los backtests guardados del catálogo de ``backtest.metricas`` y los nuevos los
corre ``backtest.servicio``, que son los mismos que usan la CLI y el informe.
Aquí solo se les da la forma plana que esperan los puertos.

En la fase 4 habrá otro módulo como este contra DynamoDB, y lo único que cambia
es ``api.dependencias``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pandas as pd

from simulador.api.puertos import (
    MetricasDeEstrategia,
    NingunDiaSimulable,
    PeriodoConPrecio,
    SeriePrecios,
    SinEjecucion,
)
from simulador.backtest.metricas import Ejecucion, ejecucion, ejecuciones
from simulador.backtest.servicio import Lanzamiento, Peticion, lanzar
from simulador.dominio.bateria import ParametrosBateria
from simulador.ingesta.almacen import Almacen

# La unidad que se declara cuando el rango no trae ningún periodo y no hay de
# dónde leerla: es la de todas las series de precios del proyecto.
UNIDAD_POR_DEFECTO = "EUR/MWh"

# Cuántos días sin precios se explican uno a uno en un mensaje de error.
DIAS_SIN_PRECIOS_MOSTRADOS = 5

# El hilo en el que corren todos los backtests de la API: uno, y vive tanto como el
# proceso. HiGHS, el optimizador de SciPy, provoca en Windows un acceso inválido a
# memoria cuando termina un hilo que lo ha usado. No cambia los resultados, pero
# FastAPI crea y retira hilos sin parar, y con este no se retira ninguno que haya
# optimizado. Además, los backtests van de uno en uno y no compiten por la CPU.
_HILO_DE_BACKTESTS = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backtest")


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


class BacktestsEnDisco:
    """Corre backtests con los precios de una carpeta de datos y los guarda en ella.

    La batería la recibe al construirse, no en cada petición: es la de
    ``config/simulador.toml``, la misma que lee la CLI.

    Corren de uno en uno: si llegan dos peticiones a la vez, la segunda espera a
    que acabe la primera.
    """

    def __init__(self, raiz: Path, bateria: ParametrosBateria) -> None:
        self._raiz = Path(raiz)
        self._bateria = bateria

    def lanzar(
        self,
        *,
        inicio: date,
        fin: date,
        estrategias: Sequence[str],
        fuente: str,
        zona: str,
        dias_de_historia: int,
    ) -> str:
        peticion = Peticion(
            inicio=inicio,
            fin=fin,
            estrategias=tuple(estrategias),
            fuente=fuente,
            zona=zona,
            bateria=self._bateria,
            dias_de_historia=dias_de_historia,
            data_dir=self._raiz,
        )
        lanzamiento = _HILO_DE_BACKTESTS.submit(lanzar, peticion).result()
        if lanzamiento.carpeta is None:
            raise NingunDiaSimulable(_por_que_ninguno(lanzamiento))
        return lanzamiento.carpeta.name


def _por_que_ninguno(lanzamiento: Lanzamiento) -> str:
    """Por qué no se simuló ningún día, y el comando que lo arregla."""
    sin_precios = lanzamiento.backtest.dias_sin_precios
    motivos = [f"{dia}: {motivo}" for dia, motivo in sin_precios[:DIAS_SIN_PRECIOS_MOSTRADOS]]
    if len(sin_precios) > DIAS_SIN_PRECIOS_MOSTRADOS:
        motivos.append(f"y {len(sin_precios) - DIAS_SIN_PRECIOS_MOSTRADOS} más")
    return (
        f"No se ha podido simular ningún día. {'; '.join(motivos)}. "
        f"Para descargarlos: {lanzamiento.comando_de_descarga()}"
    )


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
