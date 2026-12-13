"""El motor de backtest: recorre los días, pide un programa a cada estrategia y lo liquida.

Para cada día D del rango:

1. Lee los precios reales de D. Si no los hay, el día no cuenta para ninguna
   estrategia, tampoco para el oráculo: el % de captura compara sumas sobre los
   mismos días (ADR-0001).
2. Construye la foto de D: lo que se sabía a las 12:00 de D-1 (ADR-0003).
3. Pide a cada estrategia su decisión y la liquida con los precios reales.

Una estrategia que falla (lanza una excepción o devuelve un programa de otro
día) se trata como un programa rechazado: 0 € y una incidencia, y las demás
siguen. El oráculo es la excepción: si falla, el backtest se para, porque sin él
el día no se puede medir.

El motor no conoce el almacén: recibe la función que lee los precios de un día.
Los tests le pasan precios inventados, y la fase 5 podrá leerlos de DynamoDB.
Los días son independientes (ADR-0004): simular un día solo o dentro de un rango
da el mismo resultado.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

import pandas as pd

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.estrategia import Decision, Estrategia
from simulador.dominio.foto import DIAS_DE_HISTORIA, FotoMercado, foto_del_dia
from simulador.dominio.liquidacion import Liquidacion, liquidar
from simulador.dominio.precios import ErrorDePrecios, PreciosDia
from simulador.estrategias.oraculo import Oraculo

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultadoDia:
    """Lo que hizo una estrategia un día y lo que ganó."""

    estrategia: str
    liquidacion: Liquidacion
    precios: PreciosDia
    prevision: tuple[float, ...] | None

    @property
    def error_prevision(self) -> float:
        """El error absoluto medio de la previsión, en €/MWh, o ``nan`` si no prevé."""
        if self.prevision is None:
            return math.nan
        errores = [abs(p - r) for p, r in zip(self.prevision, self.precios.valores, strict=True)]
        return math.fsum(errores) / len(errores)


@dataclass(frozen=True)
class FilaResumen:
    """El resultado de una estrategia en todo el rango."""

    estrategia: str
    beneficio_eur: float
    captura: float | None  # None si no hay oráculo o el oráculo no ganó nada
    incidencias: int


@dataclass(frozen=True)
class Backtest:
    """El resultado de un backtest.

    Atributos:
        inicio, fin: el rango pedido, incluidos los dos.
        estrategias: los nombres, en el orden en que se ejecutaron.
        dias_sin_precios: los días que no se simularon y por qué.
        resultados: uno por estrategia y día simulado, por día y luego por estrategia.
    """

    inicio: date
    fin: date
    estrategias: tuple[str, ...]
    dias_sin_precios: tuple[tuple[date, str], ...]
    resultados: tuple[ResultadoDia, ...]

    @property
    def dias_simulados(self) -> int:
        return len({r.liquidacion.dia for r in self.resultados})

    def dias(self) -> pd.DataFrame:
        """Una fila por estrategia y día, con la liquidación y el error de previsión."""
        filas = [
            {
                "estrategia": r.estrategia,
                "dia": r.liquidacion.dia,
                "beneficio_eur": r.liquidacion.beneficio_eur,
                "valido": r.liquidacion.valido,
                "incidencia": r.liquidacion.incidencia,
                "importe_ventas_eur": r.liquidacion.importe_ventas_eur,
                "importe_compras_eur": r.liquidacion.importe_compras_eur,
                "degradacion_eur": r.liquidacion.degradacion_eur,
                "energia_vendida_mwh": r.liquidacion.energia_vendida_mwh,
                "energia_comprada_mwh": r.liquidacion.energia_comprada_mwh,
                "salida_mwh": r.liquidacion.salida_mwh,
                "error_prevision_eur_mwh": r.error_prevision,
            }
            for r in self.resultados
        ]
        return pd.DataFrame(filas, columns=_COLUMNAS_DIAS)

    def periodos(self) -> pd.DataFrame:
        """Una fila por estrategia, día y periodo: precio, orden, previsión y beneficio."""
        filas = [
            {
                "estrategia": r.estrategia,
                "dia": r.liquidacion.dia,
                "inicio": periodo.inicio,
                "duracion": periodo.duracion,
                "precio_eur_mwh": precio,
                "orden_mw": orden,
                "prevision_eur_mwh": math.nan if r.prevision is None else r.prevision[k],
                "beneficio_eur": beneficio,
            }
            for r in self.resultados
            for k, (periodo, precio, orden, beneficio) in enumerate(
                zip(
                    r.precios.periodos,
                    r.precios.valores,
                    r.liquidacion.ordenes,
                    r.liquidacion.beneficios,
                    strict=True,
                )
            )
        ]
        return pd.DataFrame(filas, columns=_COLUMNAS_PERIODOS)

    def resumen(self) -> list[FilaResumen]:
        """El beneficio y el % de captura de cada estrategia en todo el rango.

        El % de captura es el cociente de las sumas (ADR-0001): beneficio de la
        estrategia entre beneficio del oráculo, en los mismos días.
        """
        totales = {nombre: [] for nombre in self.estrategias}
        incidencias = dict.fromkeys(self.estrategias, 0)
        for r in self.resultados:
            totales[r.estrategia].append(r.liquidacion.beneficio_eur)
            incidencias[r.estrategia] += not r.liquidacion.valido
        suma = {nombre: math.fsum(v) for nombre, v in totales.items()}
        techo = suma.get(Oraculo.nombre)
        return [
            FilaResumen(
                estrategia=nombre,
                beneficio_eur=suma[nombre],
                captura=suma[nombre] / techo if techo else None,
                incidencias=incidencias[nombre],
            )
            for nombre in self.estrategias
        ]


_COLUMNAS_DIAS = [
    "estrategia",
    "dia",
    "beneficio_eur",
    "valido",
    "incidencia",
    "importe_ventas_eur",
    "importe_compras_eur",
    "degradacion_eur",
    "energia_vendida_mwh",
    "energia_comprada_mwh",
    "salida_mwh",
    "error_prevision_eur_mwh",
]
_COLUMNAS_PERIODOS = [
    "estrategia",
    "dia",
    "inicio",
    "duracion",
    "precio_eur_mwh",
    "orden_mw",
    "prevision_eur_mwh",
    "beneficio_eur",
]


def ejecutar(
    inicio: date,
    fin: date,
    estrategias: Sequence[Estrategia],
    bateria: Bateria,
    leer_precios: Callable[[date], PreciosDia],
    dias_de_historia: int = DIAS_DE_HISTORIA,
) -> Backtest:
    """Simula las ``estrategias`` cada día de ``inicio`` a ``fin``, los dos incluidos.

    Args:
        leer_precios: da los precios reales de un día o lanza ``ErrorDePrecios``.
            Se usa para liquidar y para construir las fotos. Si no es ya un
            ``LectorConCache``, se envuelve en uno; para que el oráculo comparta
            la caché, créalo fuera y pásaselo también a él.

    Raises:
        ValueError: si el rango está al revés o dos estrategias se llaman igual.
    """
    if fin < inicio:
        raise ValueError(f"fin ({fin}) es anterior a inicio ({inicio})")
    nombres = tuple(e.nombre for e in estrategias)
    if len(set(nombres)) != len(nombres):
        raise ValueError(f"Hay estrategias con el mismo nombre: {', '.join(nombres)}")

    leer = (
        leer_precios if isinstance(leer_precios, LectorConCache) else LectorConCache(leer_precios)
    )
    sin_precios: list[tuple[date, str]] = []
    resultados: list[ResultadoDia] = []
    for n in range((fin - inicio).days + 1):
        dia = inicio + timedelta(days=n)
        try:
            reales = leer(dia)
        except ErrorDePrecios as error:
            log.warning("El %s no se simula: %s", dia, error)
            sin_precios.append((dia, str(error)))
            continue
        foto = foto_del_dia(dia, leer, dias_de_historia)
        for estrategia in estrategias:
            resultados.append(_un_dia(estrategia, foto, bateria, reales))
        log.info("Simulado el %s", dia)

    return Backtest(
        inicio=inicio,
        fin=fin,
        estrategias=nombres,
        dias_sin_precios=tuple(sin_precios),
        resultados=tuple(resultados),
    )


def _un_dia(
    estrategia: Estrategia, foto: FotoMercado, bateria: Bateria, reales: PreciosDia
) -> ResultadoDia:
    """Decide y liquida un día de una estrategia; un fallo de la estrategia es una incidencia."""
    fallo = ""
    try:
        decision = estrategia.decidir(foto, bateria)
        if decision.programa.dia != foto.dia:
            fallo = (
                f"La estrategia devolvió un programa del {decision.programa.dia}, no del {foto.dia}"
            )
    except Exception as error:
        if isinstance(estrategia, Oraculo):
            # Sin oráculo no hay % de captura: mejor parar que dar cifras falsas.
            raise
        fallo = f"La estrategia falló: {type(error).__name__}: {error}"
    if fallo:
        log.warning("%s, el %s: %s", estrategia.nombre, foto.dia, fallo)
        decision = Decision(programa=Programa.reposo(foto.dia))

    liquidacion = liquidar(decision.programa, reales, bateria)
    if fallo:
        liquidacion = replace(liquidacion, valido=False, incidencia=fallo)
    elif not liquidacion.valido:
        log.warning("%s, el %s: %s", estrategia.nombre, foto.dia, liquidacion.incidencia)
    return ResultadoDia(
        estrategia=estrategia.nombre,
        liquidacion=liquidacion,
        precios=reales,
        prevision=decision.prevision,
    )


class LectorConCache:
    """Envuelve ``leer_precios`` para leer cada día una sola vez, también los que fallan.

    Cada foto lleva varios días de historia: sin esto, cada Parquet se leería
    una vez por cada foto en la que sale.
    """

    def __init__(self, leer_precios: Callable[[date], PreciosDia]) -> None:
        self._leer = leer_precios
        self._dias: dict[date, PreciosDia | ErrorDePrecios] = {}

    def __call__(self, dia: date) -> PreciosDia:
        if dia not in self._dias:
            try:
                self._dias[dia] = self._leer(dia)
            except ErrorDePrecios as error:
                self._dias[dia] = error
        resultado = self._dias[dia]
        if isinstance(resultado, ErrorDePrecios):
            raise resultado
        return resultado
