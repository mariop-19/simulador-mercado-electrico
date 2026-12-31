"""Lo propio del almacén de la nube: la forma del item y los días que no admite."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import boto3
import pytest
from ayudas_nube import BUCKET, TABLA, nube_simulada
from respuestas_redata import QUINCE_MIN, UNA_HORA, instantes

from simulador.ingesta.comun import PuntoPrecio
from simulador.nube.almacen import REGION

DIA = date(2026, 11, 28)


@pytest.fixture
def nube():
    with nube_simulada() as (almacen, _):
        yield almacen


def puntos(dia=DIA, paso=QUINCE_MIN):
    return [
        PuntoPrecio(inicio=t, duracion=paso, valor=98.5 + i)
        for i, t in enumerate(instantes(dia, paso))
    ]


def guardar(nube, dia, propios, zona="ES", **extra):
    return nube.guardar_dia("esios", "600", zona, dia, "EUR/MWh", propios, **extra)


def test_el_item_es_el_del_adr_0008(nube):
    descargado = datetime(2026, 11, 27, 12, 30, 4, tzinfo=UTC)

    guardar(nube, DIA, puntos(), descargado=descargado)

    tabla = boto3.resource("dynamodb", region_name=REGION).Table(TABLA)
    [item] = tabla.scan()["Items"]
    assert item.pop("valores")[:2] == [Decimal("98.5"), Decimal("99.5")]
    assert item == {
        "serie": "PRECIO#esios#600#ES",
        "dia": "2026-11-28",
        "inicio": "2026-11-27T23:00:00Z",
        "duracion_min": 15,
        "unidad": "EUR/MWh",
        "descargado": "2026-11-27T12:30:04Z",
    }


def test_espana_y_portugal_conviven(nube):
    guardar(nube, DIA, puntos())
    guardar(nube, DIA, puntos(), zona="PT")

    assert nube.tiene_dia("esios", "600", "ES", DIA) and nube.tiene_dia("esios", "600", "PT", DIA)
    assert len(nube.dias("esios", "600", "ES")) == 1


def test_un_rango_vuelve_en_orden_y_con_los_extremos(nube):
    for n in (3, 0, 2, 1):
        guardar(nube, DIA + timedelta(days=n), puntos(DIA + timedelta(days=n)))

    dias = nube.dias("esios", "600", "ES", DIA + timedelta(days=1), DIA + timedelta(days=2))

    assert [d.dia for d in dias] == [DIA + timedelta(days=1), DIA + timedelta(days=2)]
    assert dias[0].unidad == "EUR/MWh"


def test_una_consulta_partida_en_paginas_se_lee_entera(nube, monkeypatch):
    for n in range(3):
        guardar(nube, DIA + timedelta(days=n), puntos(DIA + timedelta(days=n)))
    consulta = nube._tabla.query
    # Como si solo cupiera un día en cada respuesta de 1 MB.
    monkeypatch.setattr(nube._tabla, "query", lambda **k: consulta(Limit=1, **k), raising=False)

    assert len(nube.dias("esios", "600", "ES")) == 3


def test_un_dia_que_el_item_no_puede_representar_se_rechaza(nube):
    completos = puntos()
    mezclado = puntos(paso=UNA_HORA)[:1] + completos[4:]

    with pytest.raises(ValueError, match="no cubren el 2026-11-28 entero: 95"):
        guardar(nube, DIA, completos[:-1])
    with pytest.raises(ValueError, match="no cubren"):
        guardar(nube, DIA, [])
    with pytest.raises(ValueError, match="no duran todos lo mismo"):
        guardar(nube, DIA, mezclado)
    with pytest.raises(ValueError, match="número entero de minutos"):
        guardar(nube, DIA, _de_treinta_segundos())
    assert nube.dias("esios", "600", "ES") == []


def _de_treinta_segundos():
    paso = timedelta(seconds=30)
    return [PuntoPrecio(inicio=t, duracion=paso, valor=1.0) for t in instantes(DIA, paso)]


def test_el_bruto_va_a_s3_con_la_misma_ruta_que_en_disco(nube):
    momento = datetime(2026, 11, 27, 12, 30, 4, tzinfo=UTC)

    donde = nube.guardar_bruto("esios", "indicador-600", DIA, DIA, b"{}", descargado=momento)

    clave = "bruto/esios/indicador-600/2026-11-28_2026-11-28__20261127T123004Z.json"
    assert donde == f"s3://{BUCKET}/{clave}"
    assert nube.claves_de_brutos() == {clave}
