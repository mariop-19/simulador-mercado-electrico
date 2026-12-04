"""Descarga incremental: pide a la API solo los días que faltan en el almacén y los guarda.

Hay una función por fuente, porque cada API se organiza de una forma distinta,
pero las dos comparten el ``Resumen`` y la forma de agrupar los días que
faltan. La diferencia está en qué trae una petición:

- **REData**: una petición trae varias series de una sola zona, así que pedir
  el spot y el PVPC del mismo rango cuesta una sola petición.
- **ESIOS**: una petición trae un indicador con todas sus zonas, así que cada
  indicador se pide aparte, pero el bruto guardado sirve para cualquiera de
  ellas (España, Portugal, Francia, Alemania, Bélgica o Países Bajos).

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
from simulador.ingesta.comun import PuntoPrecio, tramos
from simulador.ingesta.esios import DIAS_MAXIMOS_POR_PETICION as DIAS_MAXIMOS_ESIOS
from simulador.ingesta.esios import FUENTE as FUENTE_ESIOS
from simulador.ingesta.esios import (
    INDICADOR_PRECIO_SPOT,
    ZONA_ESPANA,
    ClienteESIOS,
    ErrorESIOS,
    SinDatosESIOS,
    conjunto_bruto,
)
from simulador.ingesta.esios import serie_desde_brutos as serie_esios
from simulador.ingesta.redata import (
    CONJUNTO_PRECIOS,
    SERIE_PRECIO_SPOT,
    ZONA,
    ClienteREData,
    ErrorREData,
)
from simulador.ingesta.redata import DIAS_MAXIMOS_POR_PETICION as DIAS_MAXIMOS_REDATA
from simulador.ingesta.redata import FUENTE as FUENTE_REDATA
from simulador.ingesta.redata import serie_desde_brutos as serie_redata

log = logging.getLogger(__name__)


@dataclass
class Resumen:
    """Lo que hizo una descarga, para mostrarlo o para decidir si hay que avisar.

    Lo usan las dos fuentes. En los pares, el primer elemento es la serie en
    REData y el indicador en ESIOS: en las dos es lo que va en la columna
    ``serie`` del modelo canónico.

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
        if forzar or not all(almacen.tiene_dia(FUENTE_REDATA, s, dia) for s in series):
            pendientes.append(dia)
        else:
            resumen.ya_estaban.append(dia)

    for racha_inicio, racha_fin in _rachas(pendientes):
        for desde, hasta in tramos(racha_inicio, racha_fin, DIAS_MAXIMOS_REDATA):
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
    resumen.brutos.append(
        almacen.guardar_bruto(FUENTE_REDATA, CONJUNTO_PRECIOS, desde, hasta, bruto)
    )

    for id_serie in series:
        try:
            serie = serie_redata([bruto], id_serie)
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
            if not forzar and almacen.tiene_dia(FUENTE_REDATA, id_serie, dia):
                continue
            puntos = por_dia.get(dia, [])
            if not cubre_el_dia(dia, puntos):
                log.warning("Serie %s del %s incompleta (%d puntos)", id_serie, dia, len(puntos))
                resumen.incompletos.append((id_serie, dia))
                continue
            datos = tabla(FUENTE_REDATA, id_serie, ZONA, serie.unidad, puntos)
            almacen.guardar_dia(FUENTE_REDATA, id_serie, dia, datos)
            resumen.guardados.append((id_serie, dia))


def descargar_esios(
    cliente: ClienteESIOS,
    almacen: Almacen,
    inicio: date,
    fin: date,
    indicadores: Sequence[str] = (INDICADOR_PRECIO_SPOT,),
    zona: str = ZONA_ESPANA,
    forzar: bool = False,
) -> Resumen:
    """Trae de ESIOS los días de ``inicio`` a ``fin`` (incluidos) que falten en el almacén.

    A diferencia de REData, cada indicador se pide por separado: una respuesta de
    ESIOS trae un solo indicador (con todas sus zonas). Por eso pedir dos
    indicadores cuesta el doble de peticiones.

    Como la ruta del almacén no lleva la zona, un día ya guardado se considera
    descargado solo si lo está **para esta zona**. Si está guardado con otra, no
    se sobrescribe por sorpresa: se anota como error y se sigue. Para cambiar de
    zona en la misma carpeta hay que usar ``forzar``.

    Args:
        cliente: cliente de ESIOS, abierto y con su token.
        almacen: dónde se miran y se guardan los datos.
        inicio, fin: el rango de días peninsulares.
        indicadores: números de los indicadores que se descargan.
        zona: zona que se extrae de cada respuesta y se guarda.
        forzar: si es verdadero, vuelve a descargar y sobrescribe también los
            días que ya estaban, incluso si están guardados con otra zona.

    Raises:
        ValueError: si ``fin`` es anterior a ``inicio``, no se pide ningún
            indicador o la zona no se conoce.
    """
    if fin < inicio:
        raise ValueError(f"fin ({fin}) es anterior a inicio ({inicio})")
    if not indicadores:
        raise ValueError("Hay que pedir al menos un indicador")

    resumen = Resumen()
    dias = [inicio + timedelta(days=n) for n in range((fin - inicio).days + 1)]
    pendientes: dict[str, list[date]] = {i: [] for i in indicadores}

    for dia in dias:
        # Cuántos indicadores de este día ya están guardados con esta zona. Si
        # lo están todos, el día no se pide, como en REData.
        omitidos = 0
        for indicador in indicadores:
            guardadas = almacen.zonas_del_dia(FUENTE_ESIOS, indicador, dia)
            if forzar or not guardadas:
                pendientes[indicador].append(dia)
            elif zona in guardadas:
                omitidos += 1
            else:
                otras = ", ".join(sorted(guardadas))
                log.warning("Indicador %s del %s ya guardado con la zona %s", indicador, dia, otras)
                resumen.errores.append(
                    f"indicador {indicador}, {dia}: ya está guardado con la zona {otras}; "
                    "usa --forzar para sobrescribirlo o otra carpeta de datos"
                )
        if omitidos == len(indicadores):
            resumen.ya_estaban.append(dia)

    for indicador, dias_pendientes in pendientes.items():
        for racha_inicio, racha_fin in _rachas(dias_pendientes):
            for desde, hasta in tramos(racha_inicio, racha_fin, DIAS_MAXIMOS_ESIOS):
                _procesar_tramo_esios(
                    cliente, almacen, indicador, desde, hasta, zona, forzar, resumen
                )

    return resumen


def _procesar_tramo_esios(
    cliente: ClienteESIOS,
    almacen: Almacen,
    indicador: str,
    desde: date,
    hasta: date,
    zona: str,
    forzar: bool,
    resumen: Resumen,
) -> None:
    """Descarga un tramo de un indicador, guarda su bruto y los días completos de la zona."""
    log.info("Pidiendo a ESIOS el indicador %s del %s al %s", indicador, desde, hasta)
    try:
        bruto = cliente.descargar(indicador, desde, hasta)
    except ErrorESIOS as error:
        log.warning("Falló el indicador %s del %s al %s: %s", indicador, desde, hasta, error)
        resumen.errores.append(f"indicador {indicador}, {desde} a {hasta}: {error}")
        return
    # El bruto se guarda antes de validarlo y con todas sus zonas: si el formato
    # cambió es justo lo que se querrá mirar, y si mañana interesa Portugal no
    # habrá que volver a pedirlo.
    resumen.brutos.append(
        almacen.guardar_bruto(FUENTE_ESIOS, conjunto_bruto(indicador), desde, hasta, bruto)
    )

    try:
        serie = serie_esios([bruto], zona)
    except SinDatosESIOS as aviso:
        # REE responde 200 con la lista de valores vacía cuando aún no ha
        # publicado el dato. No es un error: se anota como incompleto y la
        # siguiente ejecución lo vuelve a pedir.
        log.info("Indicador %s del %s al %s: %s", indicador, desde, hasta, aviso)
        resumen.incompletos += [
            (indicador, desde + timedelta(days=n)) for n in range((hasta - desde).days + 1)
        ]
        return
    except ErrorESIOS as error:
        log.warning("Indicador %s del %s al %s: %s", indicador, desde, hasta, error)
        resumen.errores.append(f"indicador {indicador}, {desde} a {hasta}: {error}")
        return

    por_dia: dict[date, list[PuntoPrecio]] = defaultdict(list)
    for punto in serie.puntos:
        por_dia[dia_peninsular(punto.inicio)].append(punto)

    for n in range((hasta - desde).days + 1):
        dia = desde + timedelta(days=n)
        # El día pudo pedirse por estar en medio de una racha: si ya está con
        # esta zona, no se toca.
        if not forzar and zona in almacen.zonas_del_dia(FUENTE_ESIOS, indicador, dia):
            continue
        puntos = por_dia.get(dia, [])
        if not cubre_el_dia(dia, puntos):
            log.warning("Indicador %s del %s incompleto (%d puntos)", indicador, dia, len(puntos))
            resumen.incompletos.append((indicador, dia))
            continue
        datos = tabla(FUENTE_ESIOS, indicador, zona, serie.unidad, puntos)
        almacen.guardar_dia(FUENTE_ESIOS, indicador, dia, datos)
        resumen.guardados.append((indicador, dia))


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
