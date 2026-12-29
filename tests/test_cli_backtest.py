"""Tests del comando de backtest y de cómo guarda los resultados, con un almacén de prueba."""

import json
from datetime import UTC, date, datetime, time

import pandas as pd
import pytest
from ayudas import aleatorios, llenar

from simulador.backtest import resultados as modulo_resultados
from simulador.backtest.__main__ import _euros, _porcentaje, main
from simulador.backtest.motor import ejecutar
from simulador.backtest.resultados import Fuente, guardar
from simulador.dominio.bateria import Bateria, ParametrosBateria
from simulador.estrategias.reposo import Reposo


def resultados(raiz):
    return sorted((raiz / "resultados").iterdir())


def test_simula_guarda_y_muestra_el_resumen(tmp_path, capsys):
    llenar(tmp_path, date(2026, 10, 15), date(2026, 11, 5))

    codigo = main(["2026-11-01", "2026-11-05", "--data-dir", str(tmp_path)])

    salida = capsys.readouterr().out
    assert codigo == 0
    assert "Backtest del 2026-11-01 al 2026-11-05 · esios 600 ES · 5 días simulados" in salida
    assert "oraculo" in salida and "100,0 %" in salida
    for columna in ("MAE €/MWh", "peor racha", "ciclos", "días en pérdidas", "incidencias"):
        assert columna in salida
    (carpeta,) = resultados(tmp_path)
    assert f"Resultados en {carpeta}" in salida
    assert carpeta.name.endswith("_2026-11-01_2026-11-05")

    dias = pd.read_parquet(carpeta / "dias.parquet")
    assert len(dias) == 5 * 4
    assert list(dias["estrategia"].unique()) == [
        "oraculo",
        "persistencia",
        "horario_fijo",
        "reposo",
    ]
    assert len(pd.read_parquet(carpeta / "periodos.parquet")) == 5 * 4 * 96

    ejecucion = json.loads((carpeta / "ejecucion.json").read_text(encoding="utf-8"))
    assert ejecucion["fuente"] == {"fuente": "esios", "serie": "600", "zona": "ES"}
    assert ejecucion["bateria"] == ParametrosBateria().model_dump()
    assert ejecucion["dias_simulados"] == 5
    assert ejecucion["dias_sin_precios"] == []
    assert ejecucion["hora_de_cierre"] == "12:00"
    assert "codigo" in ejecucion


def test_se_pueden_elegir_las_estrategias(tmp_path):
    llenar(tmp_path, date(2026, 11, 1), date(2026, 11, 2))

    argumentos = ["2026-11-02", "--estrategia", "reposo", "--estrategia", "oraculo"]
    main([*argumentos, "--data-dir", str(tmp_path)])

    (carpeta,) = resultados(tmp_path)
    dias = pd.read_parquet(carpeta / "dias.parquet")
    assert list(dias["estrategia"]) == ["reposo", "oraculo"]


def test_otra_fuente_de_precios(tmp_path, capsys):
    llenar(tmp_path, date(2026, 11, 1), date(2026, 11, 2), fuente="redata")

    assert main(["2026-11-02", "--fuente", "redata", "--data-dir", str(tmp_path)]) == 0
    assert "redata 600 ES" in capsys.readouterr().out


def test_otra_bateria(tmp_path):
    llenar(tmp_path, date(2026, 11, 1), date(2026, 11, 2))
    config = tmp_path / "grande.toml"
    config.write_bytes(b"[bateria]\npotencia_mw = 2.0\ncapacidad_mwh = 4.0\n")

    main(["2026-11-02", "--config", str(config), "--data-dir", str(tmp_path)])

    (carpeta,) = resultados(tmp_path)
    ejecucion = json.loads((carpeta / "ejecucion.json").read_text(encoding="utf-8"))
    assert ejecucion["bateria"]["potencia_mw"] == 2.0


def test_los_dias_sin_precios_se_listan_con_como_bajarlos(tmp_path, capsys):
    faltan = [date(2026, 11, 3), date(2026, 11, 4)]
    llenar(tmp_path, date(2026, 10, 20), date(2026, 11, 5), faltan=faltan)

    codigo = main(["2026-11-01", "2026-11-05", "--data-dir", str(tmp_path)])

    salida = capsys.readouterr().out
    assert codigo == 0
    assert "3 días simulados (2 sin precios)" in salida
    assert "  2026-11-03: esios no tiene el 2026-11-03" in salida
    assert "python -m simulador.ingesta esios 2026-11-03 2026-11-04" in salida


def test_muchos_dias_sin_precios_se_resumen(tmp_path, capsys):
    main(["2026-11-01", "2026-11-30", "--data-dir", str(tmp_path)])

    assert "  y 25 más" in capsys.readouterr().out


def test_sin_ningun_dia_sale_con_1_y_no_guarda_nada(tmp_path, capsys):
    codigo = main(["2026-11-01", "2026-11-05", "--data-dir", str(tmp_path)])

    salida = capsys.readouterr().out
    assert codigo == 1
    assert "0 días simulados (5 sin precios)" in salida
    assert "Resultados en" not in salida
    assert not (tmp_path / "resultados").exists()


@pytest.mark.parametrize(
    "argumentos",
    [
        ["2026-11-05", "2026-11-01"],  # al revés
        ["2026-11-01", "--estrategia", "magia"],
        ["2026-11-01", "--fuente", "entsoe"],
        ["2026-11-01", "--dias-de-historia", "-1"],
        ["2026-11-01", "--config", "no-existe.toml"],
        ["el-lunes"],
    ],
)
def test_argumentos_no_validos_salen_con_2(argumentos, tmp_path):
    with pytest.raises(SystemExit) as salida:
        main([*argumentos, "--data-dir", str(tmp_path)])
    assert salida.value.code == 2


# --- guardar ------------------------------------------------------------------


def test_dos_ejecuciones_en_el_mismo_segundo_no_se_pisan(tmp_path):
    def lector(dia):
        return aleatorios(dia)

    backtest = ejecutar(date(2026, 11, 1), date(2026, 11, 1), [Reposo()], Bateria(), lector)
    ahora = datetime(2026, 12, 13, 10, 15, tzinfo=UTC)
    argumentos = (Fuente("esios", "600", "ES"), ParametrosBateria(), 14, time(12))

    primera = guardar(backtest, tmp_path, *argumentos, ahora=ahora)
    segunda = guardar(backtest, tmp_path, *argumentos, ahora=ahora)

    assert primera.name == "20261213T101500Z_2026-11-01_2026-11-01"
    assert segunda.name == "20261213T101500Z_2026-11-01_2026-11-01_2"


@pytest.mark.parametrize(
    ("valor", "texto"),
    [(120345.125, "120 345,12 €"), (-429.669, "-429,67 €"), (0.0, "0,00 €")],
)
def test_los_euros_al_estilo_espanol(valor, texto):
    assert _euros(valor) == texto


def test_el_porcentaje_con_coma():
    assert _porcentaje(0.889) == "88,9 %"


@pytest.mark.parametrize(
    ("variable", "codigo"),
    [
        (None, None),
        ("", None),
        ("0dcfba2", {"commit": "0dcfba2", "cambios_sin_commit": False}),
        ("0dcfba2-dirty", {"commit": "0dcfba2", "cambios_sin_commit": True}),
    ],
)
def test_sin_git_el_commit_sale_de_la_variable(monkeypatch, variable, codigo):
    """En el contenedor no hay git: el commit lo lleva puesto la imagen."""

    def sin_git(*argumentos):
        raise FileNotFoundError("git")

    monkeypatch.setattr(modulo_resultados, "_git", sin_git)
    monkeypatch.delenv("SIMULADOR_COMMIT", raising=False)
    if variable is not None:
        monkeypatch.setenv("SIMULADOR_COMMIT", variable)

    assert modulo_resultados._version_del_codigo() == codigo


def test_con_git_manda_git_y_no_la_variable(monkeypatch):
    monkeypatch.setattr(modulo_resultados, "_git", lambda *a: "abc1234" if "HEAD" in a else "")
    monkeypatch.setenv("SIMULADOR_COMMIT", "0dcfba2-dirty")

    assert modulo_resultados._version_del_codigo() == {
        "commit": "abc1234",
        "cambios_sin_commit": False,
    }
