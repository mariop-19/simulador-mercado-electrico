"""Un AWS de mentira para los tests: ninguna llamada sale a la red."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import boto3
from moto import mock_aws

from simulador.nube.almacen import REGION, AlmacenEnLaNube

TABLA = "precios-de-prueba"
BUCKET = "brutos-de-prueba"


@contextmanager
def nube_simulada() -> Iterator[tuple[AlmacenEnLaNube, Any]]:
    """Una tabla y un bucket vacíos en un AWS de mentira, y el almacén que los usa.

    ``mock_aws`` pone credenciales falsas y corta cualquier llamada real. Las
    claves de la tabla son las del ADR-0008.
    """
    with mock_aws():
        boto3.client("dynamodb", region_name=REGION).create_table(
            TableName=TABLA,
            KeySchema=[
                {"AttributeName": "serie", "KeyType": "HASH"},
                {"AttributeName": "dia", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "serie", "AttributeType": "S"},
                {"AttributeName": "dia", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
        yield AlmacenEnLaNube.conectar(TABLA, BUCKET), s3
