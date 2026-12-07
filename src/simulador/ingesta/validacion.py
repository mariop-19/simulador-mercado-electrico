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

Para cada día y cada fuente, el resultado es uno de cuatro estados:

- **cuadra**: los mismos instantes, las mismas duraciones y los mismos precios,
  con una tolerancia de medio céntimo (los precios se publican con dos
  decimales, así que cualquier diferencia real es de al menos un céntimo).
- **difiere**: algún instante, duración o precio no coincide. Se guarda cada
  periodo distinto, para ver dónde está el problema.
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

import pandas as pd

from simulador.dominio.canonico import cubre_el_dia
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
    """Un periodo que no coincide. ``None`` si el periodo falta en ese lado."""

    inicio: datetime
    referencia: float | None
    fuente: float | None


@dataclass(frozen=True)
class CruceDia:
    """El resultado de cruzar un día de una fuente con la referencia.

    Atributos:
        dia: el día peninsular.
        fuente: la fuente que se comprueba (``redata``, ``esios``).
        estado: cómo ha ido.
        motivo: explicación en una línea; vacía si cuadra.
        periodos: filas de la fuente ese día (0 si no hay datos).
        periodos_referencia: filas de la referencia ese día.
        diferencias: los periodos que no coinciden, ordenados.
    """

    dia: date
    fuente: str
    estado: Estado
    motivo: str = ""
    periodos: int = 0
    periodos_referencia: int = 0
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
        datos_ref, problema_ref = _cargar(almacen, referencia, serie, zona, dia)
        for fuente in fuentes:
            datos, problema = _cargar(almacen, fuente, serie, zona, dia)
            resultados.append(
                _cruzar_dia(
                    dia, fuente, referencia, datos, problema, datos_ref, problema_ref, tolerancia
                )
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
) -> tuple[pd.DataFrame, _Problema | None]:
    """Los periodos de un día de una fuente, y el problema que tengan si lo hay."""
    if not almacen.tiene_dia(fuente, serie, dia):
        return _vacio(), (Estado.SIN_DATOS, f"{fuente} no tiene el día")
    datos = almacen.leer(fuente, serie, dia, dia)
    if zona not in set(datos["zona"]):
        otras = ", ".join(sorted(set(datos["zona"])))
        return _vacio(), (Estado.SIN_DATOS, f"{fuente} lo tiene guardado con la zona {otras}")
    datos = datos[datos["zona"] == zona].sort_values("inicio", ignore_index=True)
    if datos["inicio"].duplicated().any():
        return datos, (Estado.INVALIDO, f"{fuente} tiene periodos repetidos")
    # ``itertuples`` da filas con atributos ``inicio``, ``duracion`` y ``valor``:
    # cumplen el protocolo ``Punto`` sin convertir nada.
    if not cubre_el_dia(dia, list(datos.itertuples(index=False))):
        return datos, (Estado.INVALIDO, f"{fuente} no cubre el día entero sin huecos")
    return datos, None


def _cruzar_dia(
    dia: date,
    fuente: str,
    referencia: str,
    datos: pd.DataFrame,
    problema: _Problema | None,
    datos_ref: pd.DataFrame,
    problema_ref: _Problema | None,
    tolerancia: float,
) -> CruceDia:
    """Compara un día de una fuente con el de la referencia, ya cargados."""
    base = {"dia": dia, "fuente": fuente}
    cuentas = {"periodos": len(datos), "periodos_referencia": len(datos_ref)}
    # Un problema de la fuente pesa más que uno de la referencia: es lo que se valida.
    for problema_de in (problema, problema_ref):
        if problema_de is not None:
            estado, motivo = problema_de
            return CruceDia(**base, estado=estado, motivo=motivo, **cuentas)

    # Unión por instante: un periodo que solo está en un lado sale con el otro vacío.
    cruce = pd.merge(
        datos_ref[["inicio", "duracion", "valor"]],
        datos[["inicio", "duracion", "valor"]],
        on="inicio",
        how="outer",
        suffixes=("_ref", ""),
        sort=True,
    )
    falta = cruce["valor_ref"].isna() | cruce["valor"].isna()
    otra_duracion = ~falta & (cruce["duracion_ref"] != cruce["duracion"])
    otro_precio = ~falta & ((cruce["valor_ref"] - cruce["valor"]).abs() > tolerancia)
    distintos = cruce[falta | otra_duracion | otro_precio]
    if distintos.empty:
        return CruceDia(**base, estado=Estado.CUADRA, **cuentas)

    diferencias = tuple(
        Diferencia(
            inicio=fila.inicio.to_pydatetime(),
            referencia=None if pd.isna(fila.valor_ref) else float(fila.valor_ref),
            fuente=None if pd.isna(fila.valor) else float(fila.valor),
        )
        for fila in distintos.itertuples(index=False)
    )
    return CruceDia(
        **base,
        estado=Estado.DIFIERE,
        motivo=_motivo(fuente, referencia, cuentas, falta, otra_duracion, otro_precio, cruce),
        diferencias=diferencias,
        **cuentas,
    )


def _motivo(
    fuente: str,
    referencia: str,
    cuentas: dict[str, int],
    falta: pd.Series,
    otra_duracion: pd.Series,
    otro_precio: pd.Series,
    cruce: pd.DataFrame,
) -> str:
    """Una línea que resume en qué difiere el día, de lo más grave a lo menos."""
    partes = []
    if falta.any():
        partes.append(
            f"{fuente} trae {cuentas['periodos']} periodos y {referencia} "
            f"{cuentas['periodos_referencia']}; {int(falta.sum())} instantes no coinciden"
        )
    if otra_duracion.any():
        partes.append(f"{int(otra_duracion.sum())} periodos con otra duración")
    if otro_precio.any():
        maxima = (cruce["valor_ref"] - cruce["valor"]).abs()[otro_precio].max()
        partes.append(f"{int(otro_precio.sum())} periodos con otro precio (máx. {maxima:.2f})")
    return "; ".join(partes)


def _vacio() -> pd.DataFrame:
    return pd.DataFrame({"inicio": [], "duracion": [], "valor": []})
