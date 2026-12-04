"""Tests del comando ``python -m simulador.ingesta``, sin red."""

import pytest
import respuestas_redata as falso
import respx
from respuestas_redata import URL

from simulador.ingesta.__main__ import main


@pytest.fixture
def api():
    with respx.mock:
        yield respx.get(URL).mock(side_effect=falso.responder_rango)


def test_descarga_un_dia_y_lo_guarda(tmp_path, api, capsys):
    codigo = main(["redata", "2026-11-27", "--data-dir", str(tmp_path)])

    assert codigo == 0
    assert (tmp_path / "canonico" / "redata" / "600" / "2026-11-27.parquet").exists()
    assert len(list((tmp_path / "bruto").rglob("*.json"))) == 1
    salida = capsys.readouterr().out
    assert "guardados:  1" in salida


def test_un_rango_con_varias_series(tmp_path, api):
    codigo = main(
        [
            "redata",
            "2026-11-26",
            "2026-11-27",
            "--serie",
            "600",
            "--serie",
            "1001",
            "--data-dir",
            str(tmp_path),
        ]
    )

    assert codigo == 0
    assert api.calls.call_count == 1
    assert len(list((tmp_path / "canonico").rglob("*.parquet"))) == 4


def test_la_segunda_vez_no_pide_nada(tmp_path, api, capsys):
    main(["redata", "2026-11-27", "--data-dir", str(tmp_path)])
    api.reset()

    main(["redata", "2026-11-27", "--data-dir", str(tmp_path)])

    assert api.calls.call_count == 0
    assert "ya estaban: 1" in capsys.readouterr().out


def test_lee_la_carpeta_de_datos_de_data_dir(tmp_path, api, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "desde-env"))

    main(["redata", "2026-11-27"])

    assert (tmp_path / "desde-env" / "canonico" / "redata" / "600" / "2026-11-27.parquet").exists()


@respx.mock
def test_termina_con_1_si_un_tramo_falla(tmp_path, capsys):
    respx.get(URL).respond(502, json={"errors": [{"detail": "No disponible"}]})

    codigo = main(["redata", "2026-11-30", "--data-dir", str(tmp_path)])

    assert codigo == 1
    assert "No disponible" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argumentos",
    [
        ["redata", "27/11/2026"],
        ["redata", "2026-11-27", "2026-11-26"],
        ["otra-fuente", "2026-11-27"],
    ],
)
def test_argumentos_no_validos_salen_con_2(argumentos, tmp_path):
    with pytest.raises(SystemExit) as salida:
        main([*argumentos, "--data-dir", str(tmp_path)])

    assert salida.value.code == 2


def test_no_toca_la_red_si_los_argumentos_fallan(tmp_path):
    with respx.mock(assert_all_called=False) as mock:
        ruta = mock.get(URL)
        with pytest.raises(SystemExit):
            main(["redata", "2026-11-27", "2026-11-26", "--data-dir", str(tmp_path)])
    assert not ruta.called
