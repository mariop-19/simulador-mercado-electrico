"""El script que construye el zip de la Lambda. La instalación real la prueba la CI."""

import importlib.util
import zipfile
from pathlib import Path

import pytest

RUTA = Path(__file__).resolve().parents[1] / "infra" / "lambda" / "empaquetar.py"


@pytest.fixture
def empaquetar():
    # No es un módulo de ``simulador``: se carga por su ruta.
    spec = importlib.util.spec_from_file_location("empaquetar", RUTA)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_lleva_la_ingesta_y_no_el_resto(empaquetar, tmp_path):
    empaquetar.copiar_codigo(tmp_path)
    empaquetar.limpiar(tmp_path)

    copiados = {r.relative_to(tmp_path).as_posix() for r in tmp_path.rglob("*") if r.is_file()}
    assert "simulador/nube/manejador.py" in copiados
    assert "simulador/ingesta/descarga.py" in copiados
    assert not any(c.startswith(("simulador/api", "simulador/backtest")) for c in copiados)
    assert all(c.endswith(".py") for c in copiados)


def test_el_mismo_contenido_da_el_mismo_zip(empaquetar, tmp_path):
    zips = []
    for nombre in ("uno", "dos"):
        carpeta = tmp_path / nombre
        (carpeta / "b").mkdir(parents=True)
        (carpeta / "b" / "x.py").write_text("x = 1")
        (carpeta / "a.py").write_text("a = 1")
        zips.append(tmp_path / f"{nombre}.zip")
        assert empaquetar.comprimir(carpeta, zips[-1]) == 10

    assert zips[0].read_bytes() == zips[1].read_bytes()
    with zipfile.ZipFile(zips[0]) as zip_:
        assert zip_.namelist() == ["a.py", "b/x.py"]
        assert zip_.getinfo("a.py").external_attr >> 16 == 0o644


@pytest.mark.parametrize("tope", ["MAXIMO_DESCOMPRIMIDO", "MAXIMO_ZIP"])
def test_un_paquete_que_se_pasa_no_se_escribe(empaquetar, tmp_path, monkeypatch, tope):
    monkeypatch.setattr(empaquetar, tope, 10)
    carpeta = tmp_path / "paquete"
    carpeta.mkdir()
    (carpeta / "grande.py").write_text("x" * 1000)
    salida = tmp_path / "build" / "ingesta.zip"

    with pytest.raises(empaquetar.PaqueteDemasiadoGrande, match="Se ha colado"):
        empaquetar.comprimir(carpeta, salida)
    assert not salida.exists()
