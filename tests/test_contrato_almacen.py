"""El contrato de ``AlmacenDeIngesta``: los mismos tests para el disco y para la nube.

Si los dos los pasan, la descarga no puede notar en cuál está escribiendo.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from ayudas_nube import BUCKET, nube_simulada
from respuestas_redata import QUINCE_MIN, UNA_HORA, instantes

from simulador.ingesta.almacen import Almacen
from simulador.ingesta.comun import PuntoPrecio
from simulador.ingesta.puertos import GuardadoConOtraZona

DIA = date(2026, 11, 27)


class EnDisco:
    """El almacén de disco y cómo mirar lo que ha guardado."""

    def __init__(self, raiz: Path):
        self.almacen = Almacen(raiz)

    def puntos(self, dia):
        filas = self.almacen.leer("esios", "600", dia, dia).itertuples()
        return [(f.inicio, f.duracion, f.valor) for f in filas]

    def bruto(self, donde):
        return Path(donde).read_bytes()


class EnLaNube:
    """El de la nube, igual."""

    def __init__(self, almacen, s3):
        self.almacen = almacen
        self.s3 = s3

    def puntos(self, dia):
        dias = self.almacen.dias("esios", "600", "ES", dia, dia)
        return [(p.inicio, p.duracion, p.valor) for d in dias for p in d.puntos]

    def bruto(self, donde):
        clave = donde.removeprefix(f"s3://{BUCKET}/")
        return self.s3.get_object(Bucket=BUCKET, Key=clave)["Body"].read()


@pytest.fixture(params=["disco", "nube"])
def caso(request, tmp_path):
    if request.param == "disco":
        yield EnDisco(tmp_path)
    else:
        with nube_simulada() as (almacen, s3):
            yield EnLaNube(almacen, s3)


def puntos(dia: date, paso: timedelta = QUINCE_MIN, base: float = -5.0) -> list[PuntoPrecio]:
    # Entre tercios los hay con todos los decimales de un float: son los difíciles.
    return [
        PuntoPrecio(inicio=t, duracion=paso, valor=base + i / 3)
        for i, t in enumerate(instantes(dia, paso))
    ]


def guardar(caso, dia, propios, zona="ES"):
    return caso.almacen.guardar_dia("esios", "600", zona, dia, "EUR/MWh", propios)


@pytest.mark.parametrize(
    ("dia", "paso", "cuantos"),
    [
        (DIA, QUINCE_MIN, 96),
        (date(2026, 3, 29), QUINCE_MIN, 92),
        (date(2026, 10, 25), QUINCE_MIN, 100),
        (date(2024, 1, 15), UNA_HORA, 24),
    ],
)
def test_lo_guardado_vuelve_identico(caso, dia, paso, cuantos):
    originales = puntos(dia, paso)

    assert guardar(caso, dia, originales)

    assert len(originales) == cuantos
    assert caso.puntos(dia) == [(p.inicio, p.duracion, p.valor) for p in originales]


def test_tiene_dia_solo_si_esta_guardado(caso):
    assert not caso.almacen.tiene_dia("esios", "600", "ES", DIA)

    guardar(caso, DIA, puntos(DIA))

    assert caso.almacen.tiene_dia("esios", "600", "ES", DIA)
    assert not caso.almacen.tiene_dia("esios", "600", "ES", DIA + timedelta(days=1))
    assert not caso.almacen.tiene_dia("omie", "600", "ES", DIA)
    assert not caso.almacen.tiene_dia("esios", "1001", "ES", DIA)


def test_otra_zona_nunca_se_da_por_guardada(caso):
    """La diferencia que permite el puerto: el disco avisa y la nube admite las dos."""
    guardar(caso, DIA, puntos(DIA))

    try:
        assert not caso.almacen.tiene_dia("esios", "600", "PT", DIA)
    except GuardadoConOtraZona:
        assert isinstance(caso, EnDisco)


def test_guardar_otra_vez_sustituye_el_dia(caso):
    guardar(caso, DIA, puntos(DIA))
    guardar(caso, DIA, puntos(DIA, base=50.0))

    assert [valor for _, _, valor in caso.puntos(DIA)] == [p.valor for p in puntos(DIA, base=50.0)]


def test_los_puntos_de_otro_dia_se_rechazan_y_no_cambian_nada(caso):
    guardar(caso, DIA, puntos(DIA))

    with pytest.raises(ValueError, match="otros días: 2026-11-28"):
        guardar(caso, DIA, puntos(DIA + timedelta(days=1)))

    assert caso.puntos(DIA)[0][2] == -5.0


def test_el_bruto_vuelve_byte_a_byte_y_no_pisa_al_anterior(caso):
    contenido = '{"acentos": "á€"}'.encode()
    momento = datetime(2026, 11, 29, 11, 30, 5, tzinfo=UTC)

    def guardar_bruto(datos, cuando):
        return caso.almacen.guardar_bruto(
            "esios", "indicador-600", DIA, DIA, datos, descargado=cuando
        )

    primero = guardar_bruto(contenido, momento)
    segundo = guardar_bruto(b"otro", momento + timedelta(seconds=1))

    assert Path(primero).name == "2026-11-27_2026-11-27__20261129T113005Z.json"
    assert caso.bruto(primero) == contenido and caso.bruto(segundo) == b"otro"
