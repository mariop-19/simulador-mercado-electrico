"""Lo que comparten las fuentes y los almacenes: rangos, duraciones y nombres de los brutos.

Ninguna de estas funciones hace peticiones ni sabe de ninguna API concreta: son
funciones puras que solo transforman fechas e instantes. Viven aquí, y no dentro
del cliente de una fuente, porque todos los clientes las necesitan: REData parte
los rangos porque la API rechaza más de 31 días, y ESIOS los parte para que cada
respuesta en bruto sea un fichero manejable. Los almacenes comparten las dos
últimas: qué puntos son de un día y cómo se llama un bruto.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel, ConfigDict

from simulador.dominio.canonico import Punto, dia_peninsular


def tramos(inicio: date, fin: date, dias_maximos: int) -> list[tuple[date, date]]:
    """Parte [inicio, fin] en tramos consecutivos de como mucho ``dias_maximos`` días.

    Ejemplo con ``dias_maximos=31``: del 1 de enero al 10 de febrero salen dos
    tramos, ``(1 ene, 31 ene)`` y ``(1 feb, 10 feb)``. Un solo día da un único
    tramo. Los tramos no se solapan ni dejan huecos.

    Raises:
        ValueError: si ``dias_maximos`` no es positivo.
    """
    if dias_maximos < 1:
        raise ValueError(f"dias_maximos tiene que ser al menos 1, y es {dias_maximos}")
    resultado = []
    desde = inicio
    while desde <= fin:
        # El tramo acaba ``dias_maximos - 1`` días después de empezar (así son
        # ``dias_maximos`` contando ambos extremos), o en ``fin`` si llega antes.
        hasta = min(desde + timedelta(days=dias_maximos - 1), fin)
        resultado.append((desde, hasta))
        # El siguiente tramo empieza el día después, sin solaparse ni dejar huecos.
        desde = hasta + timedelta(days=1)
    return resultado


def duraciones(inicios: list[datetime]) -> list[timedelta]:
    """Duración de cada punto: la menor de sus distancias al punto anterior y al siguiente.

    Las APIs publican el instante en que empieza cada periodo, pero no lo que
    dura, y la granularidad cambia con la fecha (horaria antes de octubre de
    2025, cuartohoraria después). Así que la duración se deduce de la distancia
    entre instantes consecutivos.

    Tomar la menor de las dos distancias hace que un hueco en los datos no
    alargue el periodo que lo precede, y que el cambio de datos horarios a
    cuartohorarios quede bien en la frontera. Requiere al menos dos puntos.

    Ejemplo con cuartos de hora y el de las 10:30 perdido::

        inicios:      10:00   10:15   10:45   11:00
        anterior:     15 min  15 min  30 min  15 min   (el primero copia el de su derecha)
        siguiente:    15 min  30 min  15 min  15 min   (el último copia el de su izquierda)
        duración:     15 min  15 min  15 min  15 min   (la menor de las dos)

    Si se usara solo la distancia al siguiente, el punto de las 10:15 duraría
    30 minutos y ocuparía el hueco con un precio que no es el suyo.

    El primer y el último punto de la serie solo tienen una distancia, así que
    un hueco pegado a ellos no se puede detectar: en ``10:00, 10:30, 10:45`` el
    primer punto sale de 30 minutos. No es un problema en la práctica porque la
    ingesta solo guarda días completos (``cubre_el_dia`` los comprueba), y un
    día completo no tiene huecos en los extremos.

    Raises:
        ValueError: si hay menos de dos instantes.
    """
    if len(inicios) < 2:
        raise ValueError(f"Hacen falta al menos dos instantes y hay {len(inicios)}")
    # Distancia entre cada par de puntos consecutivos: n puntos dan n - 1 saltos.
    # ``strict=False`` porque ``inicios[1:]`` tiene a propósito un elemento menos.
    saltos = [b - a for a, b in zip(inicios, inicios[1:], strict=False)]
    # Salto hacia el punto anterior. El primer punto no tiene anterior, así que
    # se le asigna el mismo salto que tiene hacia el siguiente.
    anteriores = [saltos[0], *saltos]
    # Salto hacia el punto siguiente. El último no tiene siguiente, así que se le
    # asigna el mismo salto que tiene desde el anterior.
    siguientes = [*saltos, saltos[-1]]
    return [min(a, s) for a, s in zip(anteriores, siguientes, strict=True)]


class PuntoPrecio(BaseModel):
    """Un periodo de la serie: el precio que rige desde ``inicio`` durante ``duracion``.

    Ejemplo: ``inicio=2026-11-26 23:00 UTC``, ``duracion=15 min``, ``valor=235.43``
    es el precio del cuarto de hora 00:00-00:15 peninsular del 27/11.

    Atributos:
        inicio: instante en que empieza el periodo, siempre en UTC. Se guarda en
            UTC para que los días de cambio de hora no tengan instantes repetidos.
        duracion: lo que dura el periodo: 15 minutos o 1 hora, según la fecha.
        valor: el precio del periodo, en la unidad de la serie (€/MWh). Puede ser
            negativo en horas de mucha generación solar.
    """

    # ``frozen=True`` hace el objeto inmutable: una vez creado no se puede
    # cambiar ningún campo. Evita que una estrategia altere los precios por error.
    model_config = ConfigDict(frozen=True)

    inicio: datetime
    duracion: timedelta
    valor: float


def comprobar_que_son_del_dia(dia: date, puntos: Sequence[Punto]) -> None:
    """Protege de guardar unos datos en el sitio de otro día.

    Raises:
        ValueError: si algún punto es de otro día peninsular.
    """
    otros = sorted({dia_peninsular(p.inicio) for p in puntos} - {dia})
    if otros:
        raise ValueError(
            f"Los puntos del {dia} traen periodos de otros días: {', '.join(map(str, otros))}"
        )


def clave_bruto(
    fuente: str, conjunto: str, desde: date, hasta: date, descargado: datetime, extension: str
) -> str:
    """Dónde va una respuesta en bruto, relativo a la raíz del almacén.

    Es la misma en disco y en S3. El nombre lleva el rango pedido y el instante de
    la descarga, en UTC: una segunda descarga del mismo rango (por ejemplo, con
    ``--forzar``) no pisa la anterior y se ve qué cambió entre una y otra.
    """
    momento = descargado.astimezone(UTC)
    nombre = f"{desde:%Y-%m-%d}_{hasta:%Y-%m-%d}__{momento:%Y%m%dT%H%M%SZ}.{extension}"
    return f"bruto/{fuente}/{conjunto}/{nombre}"
