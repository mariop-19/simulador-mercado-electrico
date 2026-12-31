"""Comando de la nube: ``python -m simulador.nube``, para llevar el histórico a AWS.

Ejemplos::

    # Sube los días y los brutos que falten. Se puede repetir: no sobrescribe nada
    python -m simulador.nube subir

    # ¿Está todo lo del disco en la nube, con los mismos precios?
    python -m simulador.nube comparar

La tabla y el bucket se leen de ``TABLA_PRECIOS`` y ``BUCKET_BRUTOS`` (en ``.env`` o en
el entorno). Las credenciales no se pasan por aquí: son las de ``aws login``.

Termina con código 1 si algo no se pudo subir o si la comparación no cuadra.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from simulador.config import Ajustes
from simulador.nube.almacen import AlmacenEnLaNube
from simulador.nube.historico import InformeComparacion, InformeSubida, comparar, subir

# Cuántos días con problemas se listan en el informe.
LINEAS_POR_LISTA = 20


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. ``argv`` es para los tests; por defecto se leen los argumentos reales."""
    ajustes = Ajustes()
    parser = _parser(ajustes)
    args = parser.parse_args(argv)
    if not args.tabla or not args.bucket:
        parser.error("faltan la tabla y el bucket: pon TABLA_PRECIOS y BUCKET_BRUTOS en .env")

    try:
        nube = AlmacenEnLaNube.conectar(args.tabla, args.bucket)
        if args.accion == "subir":
            subida = subir(args.data_dir, nube)
            print(_informe_subida(subida))
            return 1 if subida.errores else 0
        comparacion = comparar(args.data_dir, nube)
        print(_informe_comparacion(comparacion))
        return 0 if comparacion.cuadra else 1
    except (BotoCoreError, ClientError) as error:
        # Sin credenciales, sin permiso o sin red: la traza de boto3 no ayuda.
        print(f"AWS ha respondido con un error: {error}", file=sys.stderr)
        print("Si es de credenciales, entra otra vez con: aws login", file=sys.stderr)
        return 1


def _parser(ajustes: Ajustes) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulador.nube", description="Lleva a AWS los datos ya descargados."
    )
    acciones = parser.add_subparsers(dest="accion", required=True, metavar="ACCION")
    for nombre, ayuda in (
        ("subir", "sube los días y los brutos que falten en la nube"),
        ("comparar", "comprueba que la nube tiene los mismos precios que el disco"),
    ):
        sub = acciones.add_parser(nombre, help=ayuda)
        sub.add_argument("--data-dir", type=Path, default=ajustes.data_dir, help="carpeta de datos")
        sub.add_argument("--tabla", default=ajustes.tabla_precios, help="tabla de DynamoDB")
        sub.add_argument("--bucket", default=ajustes.bucket_brutos, help="bucket de los brutos")
    return parser


def _informe_subida(informe: InformeSubida) -> str:
    lineas = [
        f"días:   {informe.subidos} subidos, {informe.ya_estaban} ya estaban",
        f"brutos: {informe.brutos_subidos} subidos, {informe.brutos_ya_estaban} ya estaban",
        *_lista("no se han podido subir", informe.errores),
    ]
    return "\n".join(lineas)


def _informe_comparacion(informe: InformeComparacion) -> str:
    lineas = [
        f"{informe.iguales} días iguales, {len(informe.distintos)} distintos, "
        f"{len(informe.faltan)} sin subir, {informe.solo_en_la_nube} solo en la nube",
        *_lista("distintos", informe.distintos),
        *_lista("sin subir", informe.faltan),
    ]
    if informe.cuadra:
        lineas.append("todo cuadra")
    return "\n".join(lineas)


def _lista(titulo: str, elementos: list[str]) -> list[str]:
    if not elementos:
        return []
    lineas = [f"{titulo}:", *(f"  {e}" for e in elementos[:LINEAS_POR_LISTA])]
    if (resto := len(elementos) - LINEAS_POR_LISTA) > 0:
        lineas.append(f"  … y {resto} más")
    return lineas


if __name__ == "__main__":
    raise SystemExit(main())
