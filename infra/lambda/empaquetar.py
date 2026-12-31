"""Construye el zip de la Lambda de ingesta: ``python infra/lambda/empaquetar.py``.

Funciona igual en Windows y en Linux: pide a pip las librerías compiladas para la
máquina de Lambda, no para esta. Solo mete el código que usa la ingesta, así que
cambiar la API o una estrategia no obliga a volver a desplegarla.

El mismo código da el mismo zip, con las fechas fijas y los ficheros en orden: Terraform
compara su huella para saber si hay algo que desplegar.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
REQUISITOS = Path(__file__).with_name("requirements.txt")

# Lo que se copia de ``src/simulador``.
CODIGO = ("__init__.py", "dominio", "ingesta", "nube")

# Las etiquetas de los binarios que sirven en Lambda: Python 3.12 sobre Amazon Linux
# 2023, en x86-64.
PLATAFORMAS = ("manylinux2014_x86_64", "manylinux_2_28_x86_64")
VERSION_PYTHON = "3.12"

# AWS admite 250 MB descomprimidos y 50 MB de zip en una subida directa. Se corta
# mucho antes: si el paquete crece de golpe, es que se ha colado algo.
MB = 1024 * 1024
MAXIMO_DESCOMPRIMIDO = 100 * MB
MAXIMO_ZIP = 40 * MB

# Lo que pip deja y la Lambda no usa. Algunos cambian según la máquina que construye.
SOBRAN = ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json")
FECHA_FIJA = (2026, 1, 1, 0, 0, 0)


class PaqueteDemasiadoGrande(Exception):
    """El paquete pasa de los topes de este script, que están por debajo de los de AWS."""


def main() -> int:
    parser = argparse.ArgumentParser(description="Construye el zip de la Lambda de ingesta.")
    parser.add_argument("--salida", type=Path, default=RAIZ / "build" / "ingesta.zip")
    salida = parser.parse_args().salida

    with tempfile.TemporaryDirectory() as temporal:
        carpeta = Path(temporal)
        instalar_dependencias(carpeta)
        copiar_codigo(carpeta)
        limpiar(carpeta)
        descomprimido = comprimir(carpeta, salida)

    huella = hashlib.sha256(salida.read_bytes()).hexdigest()
    print(f"{salida}")
    print(f"  {salida.stat().st_size / MB:.1f} MB, {descomprimido / MB:.1f} MB descomprimido")
    print(f"  sha256 {huella}")
    return 0


def instalar_dependencias(destino: Path) -> None:
    """Instala en ``destino`` las librerías de ``requirements.txt``, para Linux."""
    plataformas = [opcion for p in PLATAFORMAS for opcion in ("--platform", p)]
    subprocess.run(
        [
            *(sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"),
            *("--requirement", str(REQUISITOS), "--no-deps", "--target", str(destino)),
            *("--only-binary=:all:", "--no-compile", "--implementation", "cp"),
            *("--python-version", VERSION_PYTHON, *plataformas),
        ],
        check=True,
    )


def copiar_codigo(destino: Path) -> None:
    """Copia la parte de ``simulador`` que usa la ingesta."""
    origen = RAIZ / "src" / "simulador"
    paquete = destino / "simulador"
    paquete.mkdir()
    for nombre in CODIGO:
        if (origen / nombre).is_dir():
            shutil.copytree(origen / nombre, paquete / nombre)
        else:
            shutil.copy(origen / nombre, paquete / nombre)


def limpiar(carpeta: Path) -> None:
    """Quita los programas de consola, los ``.pyc`` y los apuntes de pip."""
    shutil.rmtree(carpeta / "bin", ignore_errors=True)
    for cache in list(carpeta.rglob("__pycache__")):
        shutil.rmtree(cache)
    for ruta in list(carpeta.glob("*.dist-info/*")):
        if ruta.name in SOBRAN:
            ruta.unlink()


def comprimir(carpeta: Path, salida: Path) -> int:
    """Escribe el zip y devuelve lo que ocupa descomprimido, en bytes.

    Raises:
        PaqueteDemasiadoGrande: si pasa de los topes. No deja ningún zip escrito.
    """
    ficheros = sorted(
        (r for r in carpeta.rglob("*") if r.is_file()),
        key=lambda r: r.relative_to(carpeta).as_posix(),
    )
    descomprimido = sum(r.stat().st_size for r in ficheros)
    salida.unlink(missing_ok=True)
    _comprobar("descomprimido", descomprimido, MAXIMO_DESCOMPRIMIDO)

    salida.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as zip_:
        for ruta in ficheros:
            entrada = zipfile.ZipInfo(ruta.relative_to(carpeta).as_posix(), FECHA_FIJA)
            entrada.create_system = 3  # Unix, aunque se construya en Windows
            entrada.external_attr = 0o644 << 16  # legible por el usuario de Lambda
            entrada.compress_type = zipfile.ZIP_DEFLATED
            zip_.writestr(entrada, ruta.read_bytes())
    try:
        _comprobar("comprimido", salida.stat().st_size, MAXIMO_ZIP)
    except PaqueteDemasiadoGrande:
        salida.unlink()
        raise
    return descomprimido


def _comprobar(que: str, tamano: int, maximo: int) -> None:
    if tamano > maximo:
        raise PaqueteDemasiadoGrande(
            f"El paquete {que} ocupa {tamano / MB:.1f} MB y el tope es {maximo / MB:.0f}. "
            "¿Se ha colado una dependencia que la ingesta no necesita?"
        )


if __name__ == "__main__":
    raise SystemExit(main())
