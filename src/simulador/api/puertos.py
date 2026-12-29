"""Los puertos por los que la API lee y lanza backtests, y lo que devuelven (ADR-0006).

Un endpoint no sabe de dónde salen los datos: se los pide a un lector. En la
fase 3 hay una sola implementación, la de disco (``api.disco``), que envuelve el
almacén y el catálogo de ejecuciones que ya existen. En la fase 4, cuando los
precios estén en DynamoDB, se escribe otra y cambia quién la construye
(``api.dependencias``); los endpoints no se enteran.

Son ``Protocol``: una implementación no hereda de nada, le basta con tener estos
métodos. Y son deliberadamente cortos, solo lo que los endpoints usan hoy:
cuanto más pequeño es un puerto, más barato es implementarlo para otro backend.

Lo que devuelven no es ni un ``DataFrame`` ni un modelo de la API: son datos
planos, para que ni pandas suba a los endpoints ni el formato de la respuesta
baje a los lectores.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from simulador.dominio.canonico import dia_peninsular


class SinEjecucion(LookupError):
    """No hay ninguna ejecución guardada con ese nombre.

    La lanza el lector, no el almacenamiento: así el endpoint responde 404 sin
    saber si detrás hay ficheros, una tabla o un bucket.
    """


class NingunDiaSimulable(Exception):
    """No hay precios utilizables para ningún día del rango: no hay backtest que guardar.

    La lanza el lanzador, con los motivos y cómo arreglarlo en el mensaje.
    """


@dataclass(frozen=True)
class PeriodoConPrecio:
    """Un periodo de mercado y lo que costó la energía en él."""

    inicio: datetime
    duracion: timedelta
    precio_eur_mwh: float


@dataclass(frozen=True)
class SeriePrecios:
    """Los precios de un rango de días: de qué serie son y sus periodos, en orden."""

    fuente: str
    serie: str
    zona: str
    unidad: str
    periodos: tuple[PeriodoConPrecio, ...]

    @property
    def dias(self) -> int:
        """Cuántos días peninsulares distintos cubren los periodos."""
        return len({dia_peninsular(p.inicio) for p in self.periodos})


@dataclass(frozen=True)
class MetricasDeEstrategia:
    """Lo que hizo una estrategia en un backtest guardado.

    Es una fila de ``backtest.metricas.metricas``. Lo que allí es ``nan`` aquí es
    ``None``, porque JSON no tiene ``nan``: no hay captura sin oráculo y no hay
    error de previsión en una estrategia que no prevé.
    """

    estrategia: str
    dias: int
    beneficio_eur: float
    beneficio_dia_eur: float
    captura: float | None
    error_prevision_eur_mwh: float | None
    peor_racha_eur: float
    peor_racha_desde: date | None
    peor_racha_hasta: date | None
    ciclos: float
    ciclos_dia: float
    dias_con_perdidas: int
    incidencias: int


class LectorDePrecios(Protocol):
    """De dónde saca la API los precios ya guardados."""

    def precios(self, fuente: str, serie: str, zona: str, desde: date, hasta: date) -> SeriePrecios:
        """Los precios de ``desde`` a ``hasta``, los dos incluidos, ordenados por instante.

        Un día que no esté guardado no sale; no es un error.
        """
        ...


class LectorDeResultados(Protocol):
    """De dónde saca la API los backtests guardados."""

    def ejecuciones(self) -> Sequence[dict]:
        """La ficha de cada backtest guardado, de la más reciente a la más antigua.

        Cada ficha es lo que se apuntó al guardarlo —rango, fuente, estrategias,
        batería, días sin precios y versión del código— más su ``nombre``.
        """
        ...

    def ejecucion(self, nombre: str) -> dict:
        """La ficha de una.

        Raises:
            SinEjecucion: si no hay ninguna con ese nombre.
        """
        ...

    def metricas(self, nombre: str) -> Sequence[MetricasDeEstrategia]:
        """Sus métricas, una por estrategia, en el orden en que se ejecutaron.

        Raises:
            SinEjecucion: si no hay ninguna con ese nombre.
        """
        ...


class LanzadorDeBacktests(Protocol):
    """Quién corre los backtests que se piden a la API, y dónde quedan guardados.

    Las reglas de la batería no son un argumento: las pone quien construye el
    lanzador, para que un endpoint no pueda olvidarse de pasarlas y simular con
    otras (ADR-0001).
    """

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
        """Corre el backtest, lo guarda y devuelve su nombre.

        Con ese nombre lo encuentra después el ``LectorDeResultados``.

        Raises:
            ErrorDePeticion: si lo que se pide no se puede ejecutar, por ejemplo
                una estrategia que no existe.
            NingunDiaSimulable: si no se pudo simular ningún día. No guarda nada.
        """
        ...
