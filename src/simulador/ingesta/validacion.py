"""Cruce de fuentes: comprueba que los precios guardados de REData y ESIOS cuadran con OMIE.

OMIE calcula el precio y REE lo republica. Si la ingesta de REE se equivoca al
pasar a UTC, desplaza un periodo, toma Portugal por España o redondea, el
Parquet sigue pareciendo correcto: tiene 96 filas, sin huecos y con precios
razonables. Solo se nota comparándolo con una fuente independiente. OMIE lo es:
otro organismo, otro formato (texto sin instantes, solo números de periodo) y
otra cuenta para llegar a UTC.

El cruce trabaja **solo con lo guardado en el almacén**, no llama a ninguna API:
primero se descarga cada fuente con su subcomando y después se cruza. Así se
puede repetir cuantas veces haga falta sin gastar peticiones.

Se compara **sobre los periodos del mercado** (``dominio.calendario``), igual
que los lee el simulador (ADR-0002). De enero a septiembre de 2025, ESIOS y
REData traen cada hora repetida en cuatro cuartos y OMIE trae la hora: los
cuatro cuartos se agrupan en su hora y se comparan con OMIE. Si no se pueden
agrupar (porque no son iguales, o porque la fuente trae horas en un mercado de
cuartos), el día no cuadra.

Para cada día y cada fuente, el resultado es uno de cuatro estados:

- **cuadra**: el mismo precio en cada periodo del mercado, con una tolerancia de
  medio céntimo (los precios se publican con dos decimales, así que cualquier
  diferencia real es de al menos un céntimo).
- **difiere**: algún precio no coincide, o los periodos de la fuente no encajan
  en los del mercado. Se guarda cada periodo distinto, para ver dónde está el
  problema.
- **sin datos**: falta el día en la fuente o en la referencia, o está guardado
  con otra zona. No es un error de los datos, pero el día queda sin validar.
- **inválido**: el día guardado no cubre de 00:00 a 24:00 sin huecos ni
  periodos repetidos. No debería pasar, porque la ingesta no guarda días
  incompletos, pero un Parquet copiado a mano o de otra versión podría.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from simulador.dominio.precios import (
    NoCubreElDia,
    NoEncajaEnElCalendario,
    PreciosDia,
    SinPrecios,
)
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.esios import FUENTE as FUENTE_ESIOS
from simulador.ingesta.omie import FUENTE as FUENTE_OMIE
from simulador.ingesta.omie import SERIE_PRECIO_SPOT
from simulador.ingesta.redata import FUENTE as FUENTE_REDATA

# Medio céntimo: por debajo de lo que se publica (dos decimales) y por encima
# del ruido de leer el mismo decimal por dos caminos.
TOLERANCIA = 0.005


class Estado(StrEnum):
    """Cómo ha ido el cruce de un día de una fuente."""

    CUADRA = "cuadra"
    DIFIERE = "difiere"
    SIN_DATOS = "sin datos"
    INVALIDO = "inválido"


@dataclass(frozen=True)
class Diferencia:
    """Un periodo del mercado en el que la fuente no da el precio de la referencia."""

    inicio: datetime
    referencia: float
    fuente: float


@dataclass(frozen=True)
class CruceDia:
    """El resultado de cruzar un día de una fuente con la referencia.

    Atributos:
        dia: el día peninsular.
        fuente: la fuente que se comprueba (``redata``, ``esios``).
        estado: cómo ha ido.
        motivo: explicación en una línea; vacía si cuadra.
        periodos: periodos del mercado comparados (0 si no se ha podido comparar).
        agrupado: si la fuente traía periodos más cortos que los del mercado y
            se han agrupado antes de comparar.
        diferencias: los periodos que no coinciden, ordenados.
    """

    dia: date
    fuente: str
    estado: Estado
    motivo: str = ""
    periodos: int = 0
    agrupado: bool = False
    diferencias: tuple[Diferencia, ...] = ()


@dataclass(frozen=True)
class InformeCruce:
    """Todos los días cruzados de un rango, con lo necesario para mostrarlos."""

    referencia: str
    fuentes: tuple[str, ...]
    serie: str
    zona: str
    inicio: date
    fin: date
    tolerancia: float
    dias: tuple[CruceDia, ...]

    @property
    def cuadra(self) -> bool:
        """Si todos los días de todas las fuentes cuadran. Un día sin datos no está validado."""
        return bool(self.dias) and all(d.estado is Estado.CUADRA for d in self.dias)

    def contar(self, fuente: str, estado: Estado) -> int:
        """Cuántos días de ``fuente`` acabaron en ``estado``."""
        return sum(1 for d in self.dias if d.fuente == fuente and d.estado is estado)

    def agrupados(self, fuente: str) -> int:
        """Cuántos días de ``fuente`` se han agrupado en los periodos del mercado."""
        return sum(1 for d in self.dias if d.fuente == fuente and d.agrupado)


def cruzar(
    almacen: Almacen,
    inicio: date,
    fin: date,
    fuentes: Sequence[str] = (FUENTE_REDATA, FUENTE_ESIOS),
    referencia: str = FUENTE_OMIE,
    serie: str = SERIE_PRECIO_SPOT,
    zona: str = "ES",
    tolerancia: float = TOLERANCIA,
) -> InformeCruce:
    """Cruza, día a día, cada fuente con la referencia usando los Parquet guardados.

    Args:
        almacen: de dónde se leen los datos.
        inicio, fin: el rango de días peninsulares, ambos incluidos.
        fuentes: las fuentes que se comprueban.
        referencia: la fuente que se da por buena.
        serie: la serie que se compara; la misma en todas las fuentes.
        zona: la zona que se compara.
        tolerancia: diferencia máxima de precio que se considera igual.

    Raises:
        ValueError: si el rango está al revés, no hay fuentes, la referencia está
            entre ellas o la tolerancia es negativa.
    """
    if fin < inicio:
        raise ValueError(f"fin ({fin}) es anterior a inicio ({inicio})")
    if not fuentes:
        raise ValueError("Hay que cruzar al menos una fuente")
    if referencia in fuentes:
        raise ValueError(f"La referencia ({referencia}) no puede ser también una de las fuentes")
    if tolerancia < 0:
        raise ValueError(f"La tolerancia no puede ser negativa: {tolerancia}")

    resultados = []
    for n in range((fin - inicio).days + 1):
        dia = inicio + timedelta(days=n)
        precios_ref, problema_ref = _cargar(almacen, referencia, serie, zona, dia)
        for fuente in fuentes:
            precios, problema = _cargar(almacen, fuente, serie, zona, dia)
            resultados.append(
                _cruzar_dia(dia, fuente, precios, problema, precios_ref, problema_ref, tolerancia)
            )

    return InformeCruce(
        referencia=referencia,
        fuentes=tuple(fuentes),
        serie=serie,
        zona=zona,
        inicio=inicio,
        fin=fin,
        tolerancia=tolerancia,
        dias=tuple(resultados),
    )


# Lo que devuelve ``_cargar`` cuando algo falla: el estado y el motivo.
_Problema = tuple[Estado, str]


def _cargar(
    almacen: Almacen, fuente: str, serie: str, zona: str, dia: date
) -> tuple[PreciosDia | None, _Problema | None]:
    """Los precios de un día de una fuente sobre los periodos del mercado, o su problema."""
    try:
        return almacen.precios_del_dia(fuente, serie, zona, dia), None
    except SinPrecios as error:
        return None, (Estado.SIN_DATOS, str(error))
    except NoCubreElDia as error:
        return None, (Estado.INVALIDO, f"{fuente}: {error}")
    except NoEncajaEnElCalendario as error:
        return None, (Estado.DIFIERE, f"{fuente}: {error}")


def _cruzar_dia(
    dia: date,
    fuente: str,
    precios: PreciosDia | None,
    problema: _Problema | None,
    precios_ref: PreciosDia | None,
    problema_ref: _Problema | None,
    tolerancia: float,
) -> CruceDia:
    """Compara un día de una fuente con el de la referencia, ya cargados."""
    # Un problema de la fuente pesa más que uno de la referencia: es lo que se valida.
    for problema_de in (problema, problema_ref):
        if problema_de is not None:
            estado, motivo = problema_de
            return CruceDia(dia=dia, fuente=fuente, estado=estado, motivo=motivo)
    assert precios is not None and precios_ref is not None

    # Los dos están sobre el mismo calendario, así que van periodo a periodo.
    diferencias = tuple(
        Diferencia(inicio=periodo.inicio, referencia=ref, fuente=valor)
        for periodo, ref, valor in zip(
            precios.periodos, precios_ref.valores, precios.valores, strict=True
        )
        if abs(ref - valor) > tolerancia
    )
    base = {
        "dia": dia,
        "fuente": fuente,
        "periodos": len(precios.periodos),
        "agrupado": precios.agrupado,
    }
    if not diferencias:
        return CruceDia(**base, estado=Estado.CUADRA)
    maxima = max(abs(d.referencia - d.fuente) for d in diferencias)
    return CruceDia(
        **base,
        estado=Estado.DIFIERE,
        motivo=f"{len(diferencias)} periodos con otro precio (máx. {maxima:.2f})",
        diferencias=diferencias,
    )
