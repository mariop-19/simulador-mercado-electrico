"""El almacén de la nube: los precios en DynamoDB y las respuestas en bruto en S3 (ADR-0008).

Cumple el mismo puerto que el de disco (``ingesta.puertos``), así que la descarga
es exactamente la misma en el portátil y en la Lambda.

En la tabla hay **un item por serie y día**. Escribir un item es todo o nada, y
por eso un día no puede quedar a medias::

    serie         PRECIO#esios#600#ES       partición: fuente, serie y zona
    dia           2026-11-28                ordenación: el día peninsular
    inicio        2026-11-27T23:00:00Z      el primer instante, en UTC
    duracion_min  15                        lo que dura cada periodo
    valores       [98.5, 97.2, …]           un precio por periodo, en orden
    unidad        EUR/MWh
    descargado    2026-11-27T12:30:04Z

En S3, cada bruto lleva la misma ruta que en ``data/``: ``bruto/<fuente>/…``.

Este módulo va dentro de la Lambda: no puede importar pandas (ADR-0010).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Self

import boto3
from boto3.dynamodb.conditions import Key

from simulador.dominio.canonico import Punto, cubre_el_dia
from simulador.ingesta.comun import PuntoPrecio, clave_bruto, comprobar_que_son_del_dia

# Irlanda (ADR-0007). Fija, para no depender de cómo esté configurada cada máquina.
REGION = "eu-west-1"

UN_MINUTO = timedelta(minutes=1)
FORMATO_INSTANTE = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class DiaGuardado:
    """Un día leído de la tabla, con sus periodos ya reconstruidos."""

    dia: date
    unidad: str
    puntos: tuple[PuntoPrecio, ...]
    descargado: datetime


class AlmacenEnLaNube:
    """Lee y escribe en una tabla de DynamoDB y un bucket de S3. Es un ``AlmacenDeIngesta``.

    Recibe la tabla y el cliente de S3 ya creados, para que los tests le pasen
    los simulados. Fuera de los tests se crea con ``conectar``.
    """

    def __init__(self, tabla: Any, s3: Any, bucket: str) -> None:
        self._tabla = tabla
        self._s3 = s3
        self._bucket = bucket

    @classmethod
    def conectar(cls, tabla: str, bucket: str) -> Self:
        """El almacén de esa tabla y ese bucket, con las credenciales del entorno."""
        return cls(
            boto3.resource("dynamodb", region_name=REGION).Table(tabla),
            boto3.client("s3", region_name=REGION),
            bucket,
        )

    # --- Precios ------------------------------------------------------------

    def tiene_dia(self, fuente: str, serie: str, zona: str, dia: date) -> bool:
        """Si ese día ya está guardado para esa zona.

        La zona va en la clave, así que aquí caben varias a la vez y nunca lanza
        ``GuardadoConOtraZona``.
        """
        respuesta = self._tabla.get_item(
            Key={"serie": _particion(fuente, serie, zona), "dia": dia.isoformat()},
            # Solo la clave: para saber si existe no hace falta traer los precios.
            ProjectionExpression="dia",
        )
        return "Item" in respuesta

    def guardar_dia(
        self,
        fuente: str,
        serie: str,
        zona: str,
        dia: date,
        unidad: str,
        puntos: Sequence[Punto],
        descargado: datetime | None = None,
    ) -> str:
        """Guarda un día como un solo item, sustituyendo el que hubiera.

        ``descargado`` es cuándo se bajó; por defecto, ahora. Devuelve la clave.

        Raises:
            ValueError: si algún punto es de otro día, si no cubren el día entero
                o si no duran todos lo mismo. El item guarda un solo inicio y una
                sola duración, así que un día irregular se leería mal.
        """
        comprobar_que_son_del_dia(dia, puntos)
        if not cubre_el_dia(dia, puntos):
            raise ValueError(f"Los puntos no cubren el {dia} entero: {len(puntos)} periodos")
        duraciones = {p.duracion for p in puntos}
        if len(duraciones) > 1:
            raise ValueError(f"Los periodos del {dia} no duran todos lo mismo")
        minutos, resto = divmod(duraciones.pop(), UN_MINUTO)
        if resto:
            raise ValueError(f"Los periodos del {dia} no duran un número entero de minutos")

        ordenados = sorted(puntos, key=lambda p: p.inicio)
        particion = _particion(fuente, serie, zona)
        self._tabla.put_item(
            Item={
                "serie": particion,
                "dia": dia.isoformat(),
                "inicio": _a_texto(ordenados[0].inicio),
                "duracion_min": minutos,
                # DynamoDB no admite ``float``. ``repr`` da el decimal más corto
                # que vuelve a ser el mismo número, así que no se pierde nada.
                "valores": [Decimal(repr(float(p.valor))) for p in ordenados],
                "unidad": unidad,
                "descargado": _a_texto(descargado or datetime.now(UTC)),
            }
        )
        return f"{particion}/{dia}"

    def dias(
        self,
        fuente: str,
        serie: str,
        zona: str,
        desde: date = date.min,
        hasta: date = date.max,
    ) -> list[DiaGuardado]:
        """Los días guardados de ``desde`` a ``hasta`` (incluidos), en orden.

        Sin rango, todos. Los días que no estén simplemente no aparecen.
        """
        consulta = {
            "KeyConditionExpression": Key("serie").eq(_particion(fuente, serie, zona))
            & Key("dia").between(desde.isoformat(), hasta.isoformat())
        }
        items = []
        while True:
            respuesta = self._tabla.query(**consulta)
            items += respuesta["Items"]
            # Una consulta devuelve 1 MB como mucho y dice por dónde seguir.
            if "LastEvaluatedKey" not in respuesta:
                return [_a_dia(item) for item in items]
            consulta["ExclusiveStartKey"] = respuesta["LastEvaluatedKey"]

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
        """Guarda una respuesta tal como llegó. Devuelve su dirección, ``s3://…``."""
        clave = clave_bruto(
            fuente, conjunto, desde, hasta, descargado or datetime.now(UTC), extension
        )
        return self.subir_bruto(clave, contenido)

    def subir_bruto(self, clave: str, contenido: bytes) -> str:
        """Guarda un bruto con una clave ya decidida: la que tiene en ``data/``."""
        self._s3.put_object(Bucket=self._bucket, Key=clave, Body=contenido)
        return f"s3://{self._bucket}/{clave}"

    def claves_de_brutos(self) -> set[str]:
        """Las claves de todos los brutos que hay en el bucket."""
        paginas = self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix="bruto/"
        )
        return {objeto["Key"] for pagina in paginas for objeto in pagina.get("Contents", [])}


def _particion(fuente: str, serie: str, zona: str) -> str:
    return f"PRECIO#{fuente}#{serie}#{zona}"


def _a_texto(instante: datetime) -> str:
    return instante.astimezone(UTC).strftime(FORMATO_INSTANTE)


def _a_instante(texto: str) -> datetime:
    return datetime.strptime(texto, FORMATO_INSTANTE).replace(tzinfo=UTC)


def _a_dia(item: dict[str, Any]) -> DiaGuardado:
    inicio = _a_instante(item["inicio"])
    duracion = int(item["duracion_min"]) * UN_MINUTO
    return DiaGuardado(
        dia=date.fromisoformat(item["dia"]),
        unidad=item["unidad"],
        puntos=tuple(
            PuntoPrecio(inicio=inicio + i * duracion, duracion=duracion, valor=float(valor))
            for i, valor in enumerate(item["valores"])
        ),
        descargado=_a_instante(item["descargado"]),
    )
