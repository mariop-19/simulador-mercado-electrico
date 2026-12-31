"""Dónde guarda la ingesta lo que descarga, en abstracto.

La descarga no sabe si detrás hay una carpeta o una base de datos: escribe por
este puerto. ``ingesta.almacen`` lo cumple con Parquet en disco, y en la nube lo
hará una tabla de DynamoDB con los brutos en S3 (ADR-0008). Es la misma idea que
los puertos de lectura de la API (ADR-0006).

Habla de puntos, no de tablas, y este módulo no importa pandas: así la descarga
cabe en el zip de una Lambda (ADR-0010).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from simulador.dominio.canonico import Punto


class GuardadoConOtraZona(Exception):
    """El día está guardado, pero con otra zona, y guardar esta borraría la que hay.

    Solo la lanza un almacén que no puede tener las dos a la vez, como el de
    disco. El mensaje dice qué puede hacer quien lo lee.
    """


class AlmacenDeIngesta(Protocol):
    """Lo que una descarga necesita de un almacén, y nada más."""

    def tiene_dia(self, fuente: str, serie: str, zona: str, dia: date) -> bool:
        """Si ese día ya está guardado para esa zona, y por tanto no hay que pedirlo.

        Raises:
            GuardadoConOtraZona: si el almacén solo admite una zona por día y
                tiene otra.
        """
        ...

    def guardar_dia(
        self, fuente: str, serie: str, zona: str, dia: date, unidad: str, puntos: Sequence[Punto]
    ) -> str:
        """Guarda los puntos de un día completo, sustituyendo los que hubiera.

        Todo o nada: si falla, el día queda como estaba. Devuelve dónde ha
        quedado, solo para enseñarlo.

        Raises:
            ValueError: si algún punto es de otro día.
        """
        ...

    def guardar_bruto(
        self,
        fuente: str,
        conjunto: str,
        desde: date,
        hasta: date,
        contenido: bytes,
        extension: str = "json",
    ) -> str:
        """Guarda una respuesta tal como llegó, sin pisar las anteriores.

        Devuelve dónde ha quedado, solo para enseñarlo.
        """
        ...
