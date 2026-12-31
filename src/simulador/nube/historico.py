"""Llevar a la nube lo que ya está descargado en disco, y comprobar que ha llegado igual.

Así el histórico no se le vuelve a pedir a REE. Se ejecuta en el portátil, no en la
Lambda: lee los Parquet, y para eso sí hace falta pandas.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from itertools import zip_longest
from pathlib import Path

import pandas as pd

from simulador.ingesta.comun import PuntoPrecio
from simulador.nube.almacen import AlmacenEnLaNube, DiaGuardado


@dataclass
class InformeSubida:
    """Lo que hizo ``subir``. Los días de más que ya estuvieran no se han tocado."""

    subidos: int = 0
    ya_estaban: int = 0
    brutos_subidos: int = 0
    brutos_ya_estaban: int = 0
    errores: list[str] = field(default_factory=list)


@dataclass
class InformeComparacion:
    """El resultado de comparar el disco con la nube, día a día.

    Atributos:
        iguales: días con los mismos periodos, precios y unidad.
        distintos: un texto por día que no coincide, con la primera diferencia.
        faltan: días que están en disco y no en la nube.
        solo_en_la_nube: días que solo tiene la nube. No es un problema: la
            Lambda sigue descargando aunque el portátil esté apagado.
    """

    iguales: int = 0
    distintos: list[str] = field(default_factory=list)
    faltan: list[str] = field(default_factory=list)
    solo_en_la_nube: int = 0

    @property
    def cuadra(self) -> bool:
        """Si todo lo del disco está igual en la nube. Sin nada que comparar, no cuadra."""
        return self.iguales > 0 and not self.distintos and not self.faltan


def subir(raiz: Path, nube: AlmacenEnLaNube) -> InformeSubida:
    """Sube los días y los brutos de una carpeta de datos que no estén ya en la nube.

    Nunca sobrescribe: se puede cortar y repetir, y no pisa lo que haya guardado la
    Lambda. Si un día es distinto en los dos sitios, lo dice ``comparar``.
    """
    informe = InformeSubida()
    for (fuente, serie, zona), dias in _dias_en_disco(raiz).items():
        guardados = {d.dia for d in nube.dias(fuente, serie, zona)}
        for d in dias:
            if d.dia in guardados:
                informe.ya_estaban += 1
                continue
            try:
                nube.guardar_dia(fuente, serie, zona, d.dia, d.unidad, d.puntos, d.descargado)
                informe.subidos += 1
            except ValueError as error:
                informe.errores.append(f"{fuente}/{serie}/{zona}: {error}")

    subidas = nube.claves_de_brutos()
    for ruta, clave in _brutos_en_disco(raiz):
        if clave in subidas:
            informe.brutos_ya_estaban += 1
        else:
            nube.subir_bruto(clave, ruta.read_bytes())
            informe.brutos_subidos += 1
    return informe


def comparar(raiz: Path, nube: AlmacenEnLaNube) -> InformeComparacion:
    """Compara cada día del disco con el de la nube, precio a precio y sin tolerancia."""
    informe = InformeComparacion()
    for (fuente, serie, zona), dias in _dias_en_disco(raiz).items():
        en_la_nube = {d.dia: d for d in nube.dias(fuente, serie, zona)}
        for d in dias:
            nombre = f"{fuente}/{serie}/{zona} {d.dia}"
            otro = en_la_nube.pop(d.dia, None)
            if otro is None:
                informe.faltan.append(nombre)
            elif diferencia := _diferencia(d, otro):
                informe.distintos.append(f"{nombre}: {diferencia}")
            else:
                informe.iguales += 1
        informe.solo_en_la_nube += len(en_la_nube)
    return informe


def _diferencia(disco: DiaGuardado, nube: DiaGuardado) -> str | None:
    """La primera diferencia entre dos versiones de un día, o ``None`` si son iguales."""
    if disco.unidad != nube.unidad:
        return f"la unidad es {disco.unidad} en disco y {nube.unidad} en la nube"
    for a, b in zip_longest(disco.puntos, nube.puntos):
        if a is None or b is None:
            return f"{len(disco.puntos)} periodos en disco y {len(nube.puntos)} en la nube"
        if (a.inicio, a.duracion) != (b.inicio, b.duracion):
            return f"los periodos no coinciden a partir de {a.inicio:%Y-%m-%d %H:%M} UTC"
        if a.valor != b.valor:
            return f"a las {a.inicio:%H:%M} UTC, {a.valor!r} en disco y {b.valor!r} en la nube"
    return None


def _dias_en_disco(raiz: Path) -> dict[tuple[str, str, str], list[DiaGuardado]]:
    """Todos los días guardados en ``canonico/``, agrupados por fuente, serie y zona."""
    dias: dict[tuple[str, str, str], list[DiaGuardado]] = defaultdict(list)
    for ruta in sorted((raiz / "canonico").glob("*/*/*.parquet")):
        fuente, serie = ruta.parts[-3:-1]
        # La tabla no dice cuándo se descargó; la fecha del fichero es lo más parecido.
        descargado = datetime.fromtimestamp(ruta.stat().st_mtime, UTC)
        for (zona, unidad), filas in pd.read_parquet(ruta).groupby(["zona", "unidad"]):
            puntos = tuple(
                PuntoPrecio(
                    inicio=f.inicio.to_pydatetime(),
                    duracion=f.duracion.to_pytimedelta(),
                    valor=f.valor,
                )
                for f in filas.sort_values("inicio").itertuples(index=False)
            )
            dia = DiaGuardado(date.fromisoformat(ruta.stem), unidad, puntos, descargado)
            dias[fuente, serie, zona].append(dia)
    return dias


def _brutos_en_disco(raiz: Path) -> Iterator[tuple[Path, str]]:
    """Cada bruto y la clave que le toca en S3: su ruta dentro de la carpeta de datos."""
    for ruta in sorted((raiz / "bruto").rglob("*")):
        # Un ``.tmp`` es una escritura que se cortó: no es un bruto.
        if ruta.is_file() and ruta.suffix != ".tmp":
            yield ruta, ruta.relative_to(raiz).as_posix()
