"""Descarga incremental: pide a la API solo los días que faltan en el almacén y los guarda.

Recorrido de ``descargar_redata(cliente, almacen, inicio, fin)``::

    1. Días pendientes: los del rango a los que les falta el Parquet de alguna serie.
       Los que ya están completos no se vuelven a pedir.
    2. Los pendientes se agrupan en rachas de días seguidos, y cada racha en
       tramos de ≤ 31 días. Una petición por tramo.
    3. Por cada tramo:
         a. descarga el JSON y lo guarda en bruto, antes de tocarlo;
         b. lo normaliza para cada serie pedida (las dos vienen en la misma respuesta);
         c. reparte los puntos por día peninsular y guarda un Parquet canónico por
            día, pero solo si el día está completo. Un día a medias no se guarda,
            así que la próxima ejecución lo vuelve a pedir.
    4. Si un tramo falla (por ejemplo, un 502 porque el día aún no está publicado),
       se anota y se sigue con los demás.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from simulador.dominio.canonico import cubre_el_dia, dia_peninsular, tabla
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.redata import (
    CONJUNTO_PRECIOS,
    FUENTE,
    SERIE_PRECIO_SPOT,
    ZONA,
    ClienteREData,
    ErrorREData,
    PuntoPrecio,
    serie_desde_brutos,
    tramos,
)

log = logging.getLogger(__name__)


@dataclass
class Resumen:
    """Lo que hizo una descarga, para mostrarlo o para decidir si hay que avisar.

    Atributos:
        guardados: pares (serie, día) que se han escrito en Parquet.
        ya_estaban: días que no se pidieron porque ya estaban todas sus series.
        incompletos: pares (serie, día) que llegaron a medias y no se guardaron.
        errores: un mensaje por cada tramo o serie que falló.
        brutos: las respuestas en bruto guardadas.
    """

    guardados: list[tuple[str, date]] = field(default_factory=list)
    ya_estaban: list[date] = field(default_factory=list)
    incompletos: list[tuple[str, date]] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)
    brutos: list[Path] = field(default_factory=list)


def descargar_redata(
    cliente: ClienteREData,
    almacen: Almacen,
    inicio: date,
    fin: date,
    series: Sequence[str] = (SERIE_PRECIO_SPOT,),
    forzar: bool = False,
) -> Resumen:
    """Trae de REData los días de ``inicio`` a ``fin`` (incluidos) que falten en el almacén.

    Args:
        cliente: cliente de REData, abierto.
        almacen: dónde se miran y se guardan los datos.
        inicio, fin: el rango de días peninsulares.
        series: ids de las series que se guardan. Vienen todas en la misma
            respuesta, así que pedir varias no hace más peticiones.
        forzar: si es verdadero, vuelve a descargar y sobrescribe también los
            días que ya estaban.

    Raises:
        ValueError: si ``fin`` es anterior a ``inicio`` o no se pide ninguna serie.
    """
    if fin < inicio:
        raise ValueError(f"fin ({fin}) es anterior a inicio ({inicio})")
    if not series:
        raise ValueError("Hay que pedir al menos una serie")

    resumen = Resumen()
    dias = [inicio + timedelta(days=n) for n in range((fin - inicio).days + 1)]
    pendientes = []
    for dia in dias:
        if forzar or not all(almacen.tiene_dia(FUENTE, s, dia) for s in series):
            pendientes.append(dia)
        else:
            resumen.ya_estaban.append(dia)

    for racha_inicio, racha_fin in _rachas(pendientes):
        for desde, hasta in tramos(racha_inicio, racha_fin):
            _procesar_tramo(cliente, almacen, desde, hasta, series, forzar, resumen)

    return resumen


def _procesar_tramo(
    cliente: ClienteREData,
    almacen: Almacen,
    desde: date,
    hasta: date,
    series: Sequence[str],
    forzar: bool,
    resumen: Resumen,
) -> None:
    """Descarga un tramo, guarda su bruto y guarda en Parquet los días completos de cada serie."""
    log.info("Pidiendo a REData del %s al %s", desde, hasta)
    try:
        bruto = cliente.descargar(desde, hasta)
    except ErrorREData as error:
        log.warning("Falló el tramo %s a %s: %s", desde, hasta, error)
        resumen.errores.append(f"{desde} a {hasta}: {error}")
        return
    # El bruto se guarda antes de validarlo: si el formato cambió, es justo lo
    # que se querrá mirar.
    resumen.brutos.append(almacen.guardar_bruto(FUENTE, CONJUNTO_PRECIOS, desde, hasta, bruto))

    for id_serie in series:
        try:
            serie = serie_desde_brutos([bruto], id_serie)
        except ErrorREData as error:
            log.warning("Serie %s del %s al %s: %s", id_serie, desde, hasta, error)
            resumen.errores.append(f"serie {id_serie}, {desde} a {hasta}: {error}")
            continue

        por_dia: dict[date, list[PuntoPrecio]] = defaultdict(list)
        for punto in serie.puntos:
            por_dia[dia_peninsular(punto.inicio)].append(punto)

        for n in range((hasta - desde).days + 1):
            dia = desde + timedelta(days=n)
            # El día pudo pedirse solo porque le faltaba otra serie: esta no se toca.
            if not forzar and almacen.tiene_dia(FUENTE, id_serie, dia):
                continue
            puntos = por_dia.get(dia, [])
            if not cubre_el_dia(dia, puntos):
                log.warning("Serie %s del %s incompleta (%d puntos)", id_serie, dia, len(puntos))
                resumen.incompletos.append((id_serie, dia))
                continue
            datos = tabla(FUENTE, id_serie, ZONA, serie.unidad, puntos)
            almacen.guardar_dia(FUENTE, id_serie, dia, datos)
            resumen.guardados.append((id_serie, dia))


def _rachas(dias: Sequence[date]) -> list[tuple[date, date]]:
    """Agrupa días ordenados en rachas de días seguidos.

    Ejemplo: 1, 2, 3, 7, 8 de enero dan ``[(1 ene, 3 ene), (7 ene, 8 ene)]``.
    Así los días que ya se tienen en medio del rango no se vuelven a pedir.
    """
    rachas: list[tuple[date, date]] = []
    for dia in dias:
        if rachas and dia == rachas[-1][1] + timedelta(days=1):
            rachas[-1] = (rachas[-1][0], dia)
        else:
            rachas.append((dia, dia))
    return rachas
