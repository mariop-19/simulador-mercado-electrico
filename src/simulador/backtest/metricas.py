"""Las métricas de un backtest: lo que dice si una estrategia es buena (ADR-0001).

============================  ================================================
métrica                       qué dice
============================  ================================================
% de captura                  Σ beneficio / Σ beneficio del oráculo, en los
                              mismos días. **La cifra que se optimiza.**
beneficio total y por día     el resultado económico
error de previsión (MAE)      si falla por prever mal o por decidir mal
peor racha                    la mayor caída del beneficio acumulado desde un
                              máximo (*drawdown*): el riesgo
ciclos equivalentes           energía que ha salido de la batería entre la
                              energía útil: cuánto se desgasta
días con pérdidas             cuántos días perdió dinero
============================  ================================================

Todo se calcula con las tablas que guarda el backtest (``dias.parquet`` y
``periodos.parquet``), así que vale igual para un backtest recién hecho que para
uno guardado hace meses. El notebook del informe solo llama a estas funciones y
dibuja.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from simulador.dominio.bateria import ParametrosBateria
from simulador.estrategias.oraculo import Oraculo


@dataclass(frozen=True)
class Racha:
    """La mayor caída del beneficio acumulado: de un máximo al punto más bajo después.

    Atributos:
        caida_eur: cuánto bajó el acumulado, en € (0 si nunca bajó).
        desde: el primer día de la caída, o ``None`` si no la hubo.
        hasta: el día en que tocó fondo, o ``None`` si no la hubo.
    """

    caida_eur: float
    desde: date | None
    hasta: date | None


@dataclass(frozen=True)
class Resultados:
    """Un backtest guardado: sus tablas y con qué se calculó."""

    carpeta: Path
    dias: pd.DataFrame
    periodos: pd.DataFrame
    ejecucion: dict

    @property
    def estrategias(self) -> list[str]:
        return list(self.ejecucion["estrategias"])

    @property
    def bateria(self) -> ParametrosBateria:
        return ParametrosBateria(**self.ejecucion["bateria"])

    def metricas(self) -> pd.DataFrame:
        return metricas(self.dias, self.periodos, self.bateria, self.estrategias)


@dataclass(frozen=True)
class Ejecucion:
    """La ficha de un backtest guardado: su carpeta y su ``ejecucion.json``.

    Sirve para saber qué hay sin leer los Parquet, que es lo que cuesta: el
    rango, la fuente, las estrategias y las reglas de la batería están en la
    ficha. Para las tablas, ``cargar()``.
    """

    carpeta: Path
    datos: dict

    @property
    def nombre(self) -> str:
        """El nombre de la carpeta, que identifica la ejecución.

        Por ejemplo ``20261213T105803Z_2025-10-01_2026-12-12``: el instante en
        que se lanzó y el rango simulado.
        """
        return self.carpeta.name

    def cargar(self) -> Resultados:
        """Lee sus tablas."""
        return cargar(self.carpeta)


def cargar(carpeta: Path) -> Resultados:
    """Lee un backtest guardado por ``backtest.resultados.guardar``."""
    carpeta = Path(carpeta)
    return Resultados(
        carpeta=carpeta,
        dias=pd.read_parquet(carpeta / "dias.parquet"),
        periodos=pd.read_parquet(carpeta / "periodos.parquet"),
        ejecucion=json.loads((carpeta / "ejecucion.json").read_text(encoding="utf-8")),
    )


def ejecuciones(raiz: Path) -> list[Ejecucion]:
    """Los backtests guardados bajo ``raiz/resultados``, del más reciente al más antiguo.

    El nombre de cada carpeta empieza por el instante de la ejecución, así que
    ordenar por nombre es ordenar por fecha. Una carpeta sin ``ejecucion.json``
    —una ejecución que se quedó a medias— no cuenta como ejecución guardada.

    Es la lista que servirá ``GET /resultados``: saber dónde se guardan los
    backtests es de este módulo, no de la API.
    """
    carpetas = sorted((Path(raiz) / "resultados").glob("*"), reverse=True)
    guardadas = []
    for carpeta in carpetas:
        ficha = carpeta / "ejecucion.json"
        if not (carpeta.is_dir() and ficha.is_file()):
            continue
        guardadas.append(Ejecucion(carpeta, json.loads(ficha.read_text(encoding="utf-8"))))
    return guardadas


def ejecucion(raiz: Path, nombre: str) -> Ejecucion:
    """La ejecución guardada que se llama ``nombre``.

    La busca en la lista en vez de construir la ruta con el nombre: así uno que
    venga de fuera —de una petición a la API, por ejemplo— no puede señalar a
    nada fuera de ``raiz/resultados``.

    Raises:
        FileNotFoundError: si no hay ninguna que se llame así.
    """
    for guardada in ejecuciones(raiz):
        if guardada.nombre == nombre:
            return guardada
    raise FileNotFoundError(f"No hay ningún backtest guardado que se llame {nombre!r}")


def ultima_ejecucion(raiz: Path) -> Path:
    """La carpeta del último backtest guardado bajo ``raiz/resultados``.

    Raises:
        FileNotFoundError: si no hay ninguno.
    """
    guardadas = ejecuciones(raiz)
    if not guardadas:
        raise FileNotFoundError(f"No hay ningún backtest guardado en {Path(raiz) / 'resultados'}")
    return guardadas[0].carpeta


def metricas(
    dias: pd.DataFrame,
    periodos: pd.DataFrame,
    bateria: ParametrosBateria,
    estrategias: Sequence[str] | None = None,
) -> pd.DataFrame:
    """Una fila por estrategia con todas las métricas, en el orden de ``estrategias``.

    Args:
        dias, periodos: las tablas del backtest.
        bateria: los parámetros con que se simuló, para los ciclos equivalentes.
        estrategias: el orden de las filas; por defecto, el de aparición.

    Columnas: ``dias``, ``beneficio_eur``, ``beneficio_dia_eur``, ``captura``
    (``nan`` sin oráculo o si el oráculo no ganó nada), ``error_prevision_eur_mwh``
    (``nan`` si no prevé), ``peor_racha_eur`` (negativa o 0),
    ``peor_racha_desde``, ``peor_racha_hasta``, ``ciclos``, ``ciclos_dia``,
    ``dias_con_perdidas`` e ``incidencias``.
    """
    estrategias = list(estrategias or dict.fromkeys(dias["estrategia"]))
    sumas = dias.groupby("estrategia")["beneficio_eur"].apply(lambda s: math.fsum(s))
    techo = sumas.get(Oraculo.nombre, math.nan)

    filas = []
    for nombre in estrategias:
        suyos = dias[dias["estrategia"] == nombre].sort_values("dia")
        n = len(suyos)
        racha = peor_racha(list(suyos["dia"]), list(suyos["beneficio_eur"]))
        ciclos = math.fsum(suyos["salida_mwh"]) / bateria.energia_util
        filas.append(
            {
                "estrategia": nombre,
                "dias": n,
                "beneficio_eur": sumas[nombre],
                "beneficio_dia_eur": sumas[nombre] / n if n else math.nan,
                "captura": sumas[nombre] / techo if techo else math.nan,
                "error_prevision_eur_mwh": error_de_prevision(
                    periodos[periodos["estrategia"] == nombre]
                ),
                "peor_racha_eur": 0.0 - racha.caida_eur,  # 0.0 y no -0.0
                "peor_racha_desde": racha.desde,
                "peor_racha_hasta": racha.hasta,
                "ciclos": ciclos,
                "ciclos_dia": ciclos / n if n else math.nan,
                "dias_con_perdidas": int((suyos["beneficio_eur"] < 0).sum()),
                "incidencias": int((~suyos["valido"]).sum()),
            }
        )
    return pd.DataFrame(filas).set_index("estrategia")


def peor_racha(dias: Sequence[date], beneficios: Sequence[float]) -> Racha:
    """La mayor caída del beneficio acumulado desde un máximo anterior.

    El acumulado empieza en 0 antes del primer día: si una estrategia pierde
    desde el principio, la caída se cuenta desde 0.
    """
    acumulado = maximo = 0.0
    inicio: date | None = None
    peor = Racha(0.0, None, None)
    for dia, beneficio in zip(dias, beneficios, strict=True):
        acumulado += beneficio
        if acumulado >= maximo:
            maximo, inicio = acumulado, None
            continue
        inicio = inicio or dia
        if maximo - acumulado > peor.caida_eur:
            peor = Racha(maximo - acumulado, inicio, dia)
    return peor


def error_de_prevision(periodos: pd.DataFrame) -> float:
    """El error absoluto medio de la previsión, en €/MWh, sobre todos los periodos previstos.

    Es la media sobre periodos, no la media de las medias de cada día: un día de
    100 cuartos pesa un poco más que uno de 92. ``nan`` si no hay previsión.
    """
    previstos = periodos.dropna(subset=["prevision_eur_mwh"])
    if previstos.empty:
        return math.nan
    return float((previstos["prevision_eur_mwh"] - previstos["precio_eur_mwh"]).abs().mean())


def beneficio_acumulado(dias: pd.DataFrame) -> pd.DataFrame:
    """El beneficio acumulado día a día: una columna por estrategia, un índice por día."""
    por_dia = dias.pivot(index="dia", columns="estrategia", values="beneficio_eur")
    return por_dia[list(dict.fromkeys(dias["estrategia"]))].cumsum()


def captura_por_mes(dias: pd.DataFrame) -> pd.DataFrame:
    """El % de captura de cada mes: una columna por estrategia, un índice ``AAAA-MM``.

    Cada mes es su propio cociente de sumas; ``nan`` si el oráculo no ganó nada
    ese mes.
    """
    mes = pd.to_datetime(dias["dia"]).dt.strftime("%Y-%m")
    sumas = dias.assign(mes=mes).pivot_table(
        index="mes", columns="estrategia", values="beneficio_eur", aggfunc="sum"
    )
    sumas = sumas[list(dict.fromkeys(dias["estrategia"]))]
    techo = sumas[Oraculo.nombre].where(sumas[Oraculo.nombre] != 0)
    return sumas.div(techo, axis=0)
