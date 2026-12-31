"""Almacén local: los datos canónicos en Parquet y las respuestas en bruto de las APIs.

Estructura bajo la carpeta raíz (``DATA_DIR``, por defecto ``./data``)::

    data/
      canonico/<fuente>/<serie>/<AAAA-MM-DD>.parquet
          un fichero por serie y día peninsular, con el esquema canónico
      bruto/<fuente>/<conjunto>/<desde>_<hasta>__<descargado>.<extension>
          cada respuesta de la API, byte a byte, tal como llegó

Un fichero por día hace que saber si un día ya está descargado sea mirar su
fichero, y es la misma unidad que tendrá en la nube: un item por serie y día
(ADR-0008). Los brutos permiten reprocesar el histórico si cambia la
normalización, sin volver a llamar a la API.

Los ficheros se escriben primero con extensión ``.tmp`` y luego se renombran.
Si el proceso se corta a mitad, no queda un Parquet a medias que parezca un día
ya descargado.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from simulador.dominio.canonico import Punto, dia_peninsular
from simulador.dominio.precios import PreciosDia, SinPrecios, al_calendario
from simulador.ingesta.puertos import GuardadoConOtraZona
from simulador.ingesta.tablas import ESQUEMA, tabla, tabla_vacia


class Almacen:
    """Lee y escribe los datos de una carpeta raíz. No sabe nada de ninguna API concreta.

    Para la ingesta es un ``AlmacenDeIngesta``; además, sabe leer lo guardado.
    """

    def __init__(self, raiz: Path) -> None:
        self.raiz = Path(raiz)

    # --- Datos canónicos ----------------------------------------------------

    def ruta_dia(self, fuente: str, serie: str, dia: date) -> Path:
        """Dónde está (o estará) el Parquet de una serie para un día peninsular."""
        return self.raiz / "canonico" / fuente / serie / f"{dia:%Y-%m-%d}.parquet"

    def tiene_dia(self, fuente: str, serie: str, zona: str, dia: date) -> bool:
        """Si ese día ya está guardado para esa zona.

        La ruta no lleva la zona, así que en una carpeta cabe una sola por día.

        Raises:
            GuardadoConOtraZona: si el fichero del día existe, pero es de otra.
        """
        guardadas = self.zonas_del_dia(fuente, serie, dia)
        if guardadas and zona not in guardadas:
            raise GuardadoConOtraZona(
                f"ya está guardado con la zona {', '.join(sorted(guardadas))}; "
                "usa --forzar para sobrescribirlo o otra carpeta de datos"
            )
        return bool(guardadas)

    def zonas_del_dia(self, fuente: str, serie: str, dia: date) -> set[str]:
        """Las zonas que hay dentro del fichero de un día, o un conjunto vacío si no existe.

        La ruta no lleva la zona, así que el fichero de un día guarda la zona (o
        las zonas) que se descargaron. Esto es lo que permite saber cuál es sin
        leer el fichero entero: solo se lee la columna ``zona``.
        """
        ruta = self.ruta_dia(fuente, serie, dia)
        if not ruta.exists():
            return set()
        return set(pd.read_parquet(ruta, columns=["zona"])["zona"])

    def guardar_dia(
        self, fuente: str, serie: str, zona: str, dia: date, unidad: str, puntos: Sequence[Punto]
    ) -> str:
        """Guarda los puntos de un día en su Parquet, sustituyendo el que hubiera.

        Devuelve la ruta del fichero.

        Raises:
            ValueError: si algún punto es de otro día. Protege de guardar datos
                en el fichero equivocado.
        """
        otros = sorted({dia_peninsular(p.inicio) for p in puntos} - {dia})
        if otros:
            raise ValueError(
                f"Los puntos del {dia} traen periodos de otros días: "
                f"{', '.join(str(d) for d in otros)}"
            )

        # ``preserve_index=False`` no guarda el índice de pandas en el fichero.
        datos = pa.Table.from_pandas(
            tabla(fuente, serie, zona, unidad, puntos), schema=ESQUEMA, preserve_index=False
        )
        ruta = self.ruta_dia(fuente, serie, dia)
        _escribir_atomico(ruta, lambda tmp: pq.write_table(datos, tmp))
        return str(ruta)

    def leer(self, fuente: str, serie: str, inicio: date, fin: date) -> pd.DataFrame:
        """Junta los días guardados de ``inicio`` a ``fin`` (incluidos), ordenados por ``inicio``.

        Los días que no estén guardados simplemente no aparecen. Si no hay
        ninguno, devuelve una tabla vacía con el esquema canónico.
        """
        rutas = [
            ruta
            for n in range((fin - inicio).days + 1)
            if (ruta := self.ruta_dia(fuente, serie, inicio + timedelta(days=n))).exists()
        ]
        if not rutas:
            return tabla_vacia()
        datos = pd.concat([pd.read_parquet(r) for r in rutas], ignore_index=True)
        return datos.sort_values("inicio", ignore_index=True)

    def precios_del_dia(self, fuente: str, serie: str, zona: str, dia: date) -> PreciosDia:
        """Los precios guardados de un día y una zona, sobre los periodos del mercado.

        Es como lee los precios el simulador (y el cruce con OMIE): un precio por
        periodo del mercado, aunque la fuente los publicara más finos (ADR-0002).

        Raises:
            SinPrecios: si el día no está guardado, o está guardado con otra zona.
            NoCubreElDia: si los periodos guardados dejan huecos o se repiten.
            NoEncajaEnElCalendario: si no se pueden agrupar en los del mercado.
        """
        ruta = self.ruta_dia(fuente, serie, dia)
        if not ruta.exists():
            raise SinPrecios(f"{fuente} no tiene el {dia}")
        datos = pd.read_parquet(ruta)
        de_la_zona = datos[datos["zona"] == zona]
        if de_la_zona.empty:
            otras = ", ".join(sorted(set(datos["zona"]))) or "ninguna"
            raise SinPrecios(f"{fuente} tiene el {dia} guardado con la zona {otras}, no {zona}")
        # ``itertuples`` da filas con atributos ``inicio``, ``duracion`` y
        # ``valor``: cumplen el protocolo ``Punto`` sin convertir nada.
        return al_calendario(dia, list(de_la_zona.itertuples(index=False)))

    # --- Brutos -------------------------------------------------------------

    def guardar_bruto(
        self,
        fuente: str,
        conjunto: str,
        desde: date,
        hasta: date,
        contenido: bytes,
        extension: str = "json",
        descargado: datetime | None = None,
    ) -> str:
        """Guarda una respuesta de la API tal como llegó.

        El nombre lleva el rango pedido y el instante de la descarga, en UTC. Así
        una segunda descarga del mismo rango (por ejemplo, con ``--forzar``) no
        pisa la anterior y se ve qué cambió entre una y otra. Devuelve la ruta.

        Args:
            fuente: la fuente, por ejemplo ``"redata"``.
            conjunto: el conjunto de datos dentro de la fuente, por ejemplo el widget.
            desde, hasta: el rango de días que se pidió.
            contenido: el cuerpo de la respuesta, sin tocar.
            extension: ``"json"``, o ``"xml"`` para ENTSO-E.
            descargado: cuándo se descargó; por defecto, ahora.
        """
        descargado = (descargado or datetime.now(UTC)).astimezone(UTC)
        nombre = f"{desde:%Y-%m-%d}_{hasta:%Y-%m-%d}__{descargado:%Y%m%dT%H%M%SZ}.{extension}"
        ruta = self.raiz / "bruto" / fuente / conjunto / nombre
        _escribir_atomico(ruta, lambda tmp: tmp.write_bytes(contenido))
        return str(ruta)


def _escribir_atomico(ruta: Path, escribir: Callable[[Path], object]) -> None:
    """Escribe en ``ruta.tmp`` con ``escribir`` y, si todo va bien, lo renombra a ``ruta``.

    El renombrado sustituye el fichero de destino de una vez, así que nadie ve
    nunca un fichero a medio escribir.
    """
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    try:
        escribir(tmp)
        tmp.replace(ruta)
    finally:
        # Si ``escribir`` falló, no deja el temporal tirado.
        tmp.unlink(missing_ok=True)
