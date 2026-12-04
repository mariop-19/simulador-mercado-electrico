"""Comando de ingesta: ``python -m simulador.ingesta`` (o ``simulador-ingesta`` si está instalado).

Ejemplos::

    # Un día del precio spot
    python -m simulador.ingesta redata 2026-11-27

    # Un rango, el spot y el PVPC
    python -m simulador.ingesta redata 2026-11-01 2026-11-27 --serie 600 --serie 1001

    # En otra carpeta en vez de DATA_DIR
    python -m simulador.ingesta redata 2026-11-27 --data-dir D:/datos

    # Volver a descargar aunque ya estén
    python -m simulador.ingesta redata 2026-11-27 --forzar

Termina con código 0 si todo fue bien y con 1 si algún tramo falló, para que un
programador de tareas pueda avisar. Los días incompletos no cuentan como error:
se avisan y se vuelven a pedir en la siguiente ejecución.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from simulador.config import Ajustes
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.descarga import Resumen, descargar_redata
from simulador.ingesta.redata import FUENTE, SERIE_PRECIO_SPOT, ClienteREData


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. ``argv`` es para los tests; por defecto se leen los argumentos reales."""
    parser = _parser()
    args = parser.parse_args(argv)
    fin = args.fin or args.inicio
    if fin < args.inicio:
        parser.error(f"fin ({fin}) es anterior a inicio ({args.inicio})")
    # Sin repetidos y en el orden dado; si no se indica ninguna, el spot.
    series = list(dict.fromkeys(args.series or [SERIE_PRECIO_SPOT]))
    data_dir = args.data_dir or Ajustes().data_dir

    logging.basicConfig(
        level=logging.INFO if args.detalle else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    almacen = Almacen(data_dir)
    with ClienteREData() as cliente:
        resumen = descargar_redata(cliente, almacen, args.inicio, fin, series, args.forzar)

    print(_informe(resumen, args.inicio, fin, series, almacen))
    return 1 if resumen.errores else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulador.ingesta",
        description="Descarga datos de mercado y los guarda en Parquet con el modelo canónico.",
    )
    fuentes = parser.add_subparsers(dest="fuente", required=True, metavar="FUENTE")

    redata = fuentes.add_parser("redata", help="precios de mercado de REData (sin token)")
    redata.add_argument("inicio", type=_fecha, help="primer día, AAAA-MM-DD")
    redata.add_argument(
        "fin", type=_fecha, nargs="?", help="último día, incluido (por defecto, el de inicio)"
    )
    redata.add_argument(
        "--serie",
        dest="series",
        action="append",
        metavar="ID",
        help=f"serie que se guarda; se puede repetir (por defecto, {SERIE_PRECIO_SPOT})",
    )
    redata.add_argument(
        "--forzar", action="store_true", help="vuelve a descargar los días que ya están"
    )
    redata.add_argument(
        "--data-dir", type=Path, help="carpeta de datos (por defecto, DATA_DIR de .env o ./data)"
    )
    redata.add_argument(
        "-v", "--detalle", action="store_true", help="muestra cada petición que se hace"
    )
    return parser


def _fecha(texto: str) -> date:
    """Convierte ``AAAA-MM-DD`` en fecha, con un mensaje de error en castellano."""
    try:
        return date.fromisoformat(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"fecha no válida: {texto!r} (formato AAAA-MM-DD)"
        ) from None


def _informe(resumen: Resumen, inicio: date, fin: date, series: list[str], almacen: Almacen) -> str:
    """Texto final para la consola."""
    lineas = [f"REData del {inicio} al {fin}, series {', '.join(series)}"]
    lineas.append(f"  guardados:  {len(resumen.guardados)} ficheros Parquet")
    lineas.append(f"  ya estaban: {len(resumen.ya_estaban)} días, no se han pedido")
    lineas.append(f"  brutos:     {len(resumen.brutos)} respuestas guardadas")
    if resumen.incompletos:
        lineas.append("  incompletos (no se guardan; se volverán a pedir):")
        lineas += [f"    serie {s} del {d}" for s, d in resumen.incompletos]
    if resumen.errores:
        lineas.append("  errores:")
        lineas += [f"    {e}" for e in resumen.errores]
    lineas.append(f"  datos en:   {almacen.raiz / 'canonico' / FUENTE}")
    return "\n".join(lineas)


if __name__ == "__main__":
    raise SystemExit(main())
