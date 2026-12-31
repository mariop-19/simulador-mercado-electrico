"""Subir el histórico a la nube y compararlo, con AWS simulado."""

from datetime import date, timedelta

import pytest
from ayudas_nube import BUCKET, TABLA, nube_simulada
from respuestas_redata import QUINCE_MIN, instantes

from simulador.ingesta.almacen import Almacen
from simulador.ingesta.comun import PuntoPrecio
from simulador.nube.__main__ import main
from simulador.nube.historico import comparar, subir

DIA = date(2026, 10, 24)  # el siguiente es el de 100 cuartos


def puntos(dia, base=1.0):
    return [
        PuntoPrecio(inicio=t, duracion=QUINCE_MIN, valor=base + i / 3)
        for i, t in enumerate(instantes(dia, QUINCE_MIN))
    ]


@pytest.fixture
def nube(monkeypatch):
    monkeypatch.setenv("TABLA_PRECIOS", TABLA)
    monkeypatch.setenv("BUCKET_BRUTOS", BUCKET)
    with nube_simulada() as (almacen, _):
        yield almacen


@pytest.fixture
def raiz(tmp_path):
    """Una carpeta de datos con tres días de ESIOS, uno de OMIE y un bruto."""
    disco = Almacen(tmp_path)
    for n in range(3):
        dia = DIA + timedelta(days=n)
        disco.guardar_dia("esios", "600", "ES", dia, "EUR/MWh", puntos(dia))
    disco.guardar_dia("omie", "600", "PT", DIA, "EUR/MWh", puntos(DIA))
    disco.guardar_bruto("esios", "indicador-600", DIA, DIA, b"{}")
    (tmp_path / "bruto" / "esios" / "indicador-600" / "cortado.tmp").write_bytes(b"a medias")
    return tmp_path


def test_sube_todo_cuadra_y_repetir_no_hace_nada(nube, raiz):
    primera = subir(raiz, nube)
    segunda = subir(raiz, nube)

    assert (primera.subidos, primera.brutos_subidos, primera.errores) == (4, 1, [])
    assert (segunda.subidos, segunda.ya_estaban) == (0, 4)
    assert (segunda.brutos_subidos, segunda.brutos_ya_estaban) == (0, 1)
    [bruto] = nube.claves_de_brutos()
    assert (raiz / bruto).read_bytes() == b"{}"
    informe = comparar(raiz, nube)
    assert informe.cuadra and informe.iguales == 4
    assert [len(d.puntos) for d in nube.dias("esios", "600", "ES")] == [96, 100, 96]


def test_subir_no_pisa_lo_que_hay_y_comparar_lo_dice(nube, raiz):
    cambiados = puntos(DIA)
    cambiados[4] = cambiados[4].model_copy(update={"valor": 99.0})
    nube.guardar_dia("esios", "600", "ES", DIA, "EUR/MWh", cambiados)

    assert subir(raiz, nube).ya_estaban == 1

    informe = comparar(raiz, nube)
    assert not informe.cuadra and informe.iguales == 3
    [distinto] = informe.distintos
    assert distinto.startswith("esios/600/ES 2026-10-24: a las 23:00 UTC, 2.333")
    assert distinto.endswith("99.0 en la nube")


def test_comparar_distingue_lo_que_falta_de_lo_que_sobra(nube, raiz):
    otro = DIA + timedelta(days=9)
    nube.guardar_dia("esios", "600", "ES", otro, "EUR/MWh", puntos(otro))

    informe = comparar(raiz, nube)

    assert len(informe.faltan) == 4 and informe.solo_en_la_nube == 1
    assert not informe.cuadra


def test_un_dia_incompleto_en_disco_no_corta_la_subida(nube, raiz):
    malo = DIA + timedelta(days=5)
    Almacen(raiz).guardar_dia("esios", "600", "ES", malo, "EUR/MWh", puntos(malo)[:-1])

    informe = subir(raiz, nube)

    assert informe.subidos == 4
    assert informe.errores == [
        "esios/600/ES: Los puntos no cubren el 2026-10-29 entero: 95 periodos"
    ]


def test_el_comando_sube_y_compara(nube, raiz, capsys):
    assert main(["comparar", "--data-dir", str(raiz)]) == 1
    assert "4 sin subir" in capsys.readouterr().out
    assert main(["subir", "--data-dir", str(raiz)]) == 0
    assert "días:   4 subidos, 0 ya estaban" in capsys.readouterr().out
    assert main(["comparar", "--data-dir", str(raiz)]) == 0
    assert "4 días iguales" in capsys.readouterr().out


def test_el_comando_explica_lo_que_falta(nube, raiz, capsys, monkeypatch):
    assert main(["subir", "--data-dir", str(raiz), "--tabla", "no-existe"]) == 1
    assert "aws login" in capsys.readouterr().err

    monkeypatch.setenv("TABLA_PRECIOS", "")
    with pytest.raises(SystemExit) as salida:
        main(["subir", "--data-dir", str(raiz)])
    assert salida.value.code == 2 and "TABLA_PRECIOS" in capsys.readouterr().err
