"""Comando de ingesta: ``python -m simulador.ingesta`` (o ``simulador-ingesta`` si está instalado).

Hay un subcomando por fuente. Los dos aceptan las mismas opciones de rango,
carpeta y detalle; lo que cambia es qué se pide y, en ESIOS, de qué zona.

Ejemplos::

    # Un día del precio spot de REData (sin token)
    python -m simulador.ingesta redata 2026-11-27

    # Un rango, el spot y el PVPC: vienen en la misma respuesta
    python -m simulador.ingesta redata 2026-11-01 2026-11-27 --serie 600 --serie 1001

    # El mismo precio, pero por ESIOS (necesita ESIOS_TOKEN en .env)
    python -m simulador.ingesta esios 2026-11-27

    # El precio portugués del mismo indicador, para ver el desacoplamiento
    python -m simulador.ingesta esios 2026-11-27 --zona PT --data-dir ./data-pt

    # En otra carpeta en vez de DATA_DIR, y volviendo a descargar lo que ya esté
    python -m simulador.ingesta redata 2026-11-27 --data-dir D:/datos --forzar

El token de ESIOS **no se pasa por la línea de comandos** a propósito: acabaría
en el historial del terminal y en los registros del sistema. Se lee de
``ESIOS_TOKEN`` (en ``.env`` o en el entorno), que es también como lo leerá la
Lambda de la fase 4 desde el gestor de secretos.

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
from simulador.ingesta.descarga import Resumen, descargar_esios, descargar_redata
from simulador.ingesta.esios import FUENTE as FUENTE_ESIOS
from simulador.ingesta.esios import (
    GEO_POR_ZONA,
    INDICADOR_PRECIO_SPOT,
    ZONA_ESPANA,
    ClienteESIOS,
)
from simulador.ingesta.redata import FUENTE as FUENTE_REDATA
from simulador.ingesta.redata import SERIE_PRECIO_SPOT, ClienteREData


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. ``argv`` es para los tests; por defecto se leen los argumentos reales."""
    parser = _parser()
    args = parser.parse_args(argv)
    fin = args.fin or args.inicio
    if fin < args.inicio:
        parser.error(f"fin ({fin}) es anterior a inicio ({args.inicio})")

    ajustes = Ajustes()
    data_dir = args.data_dir or ajustes.data_dir
    logging.basicConfig(
        level=logging.INFO if args.detalle else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    almacen = Almacen(data_dir)

    if args.fuente == "redata":
        # Sin repetidos y en el orden dado; si no se indica ninguna, el spot.
        series = list(dict.fromkeys(args.series or [SERIE_PRECIO_SPOT]))
        with ClienteREData() as cliente:
            resumen = descargar_redata(cliente, almacen, args.inicio, fin, series, args.forzar)
        titulo = f"REData del {args.inicio} al {fin}, series {', '.join(series)}"
        fuente = FUENTE_REDATA
    else:
        indicadores = list(dict.fromkeys(args.indicadores or [INDICADOR_PRECIO_SPOT]))
        # El token se comprueba aquí, antes de abrir el cliente, para dar un
        # mensaje que explique qué hacer en vez de una excepción.
        token = ajustes.esios_token.get_secret_value()
        if not token.strip():
            parser.error(
                "falta el token de ESIOS: copia .env.example a .env y pon ESIOS_TOKEN "
                "(se pide en https://www.esios.ree.es/es/token)"
            )
        with ClienteESIOS(token) as cliente:
            resumen = descargar_esios(
                cliente, almacen, args.inicio, fin, indicadores, args.zona, args.forzar
            )
        titulo = (
            f"ESIOS del {args.inicio} al {fin}, indicadores {', '.join(indicadores)}, "
            f"zona {args.zona}"
        )
        fuente = FUENTE_ESIOS

    print(_informe(titulo, resumen, almacen, fuente))
    return 1 if resumen.errores else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulador.ingesta",
        description="Descarga datos de mercado y los guarda en Parquet con el modelo canónico.",
    )
    fuentes = parser.add_subparsers(dest="fuente", required=True, metavar="FUENTE")

    redata = fuentes.add_parser("redata", help="precios de mercado de REData (sin token)")
    _opciones_de_rango(redata)
    redata.add_argument(
        "--serie",
        dest="series",
        action="append",
        metavar="ID",
        help=f"serie que se guarda; se puede repetir (por defecto, {SERIE_PRECIO_SPOT})",
    )
    _opciones_comunes(redata)

    esios = fuentes.add_parser("esios", help="indicadores de ESIOS (necesita ESIOS_TOKEN)")
    _opciones_de_rango(esios)
    esios.add_argument(
        "--indicador",
        dest="indicadores",
        action="append",
        metavar="ID",
        help=(
            "indicador que se descarga; se puede repetir, una petición por cada uno "
            f"(por defecto, {INDICADOR_PRECIO_SPOT})"
        ),
    )
    esios.add_argument(
        "--zona",
        default=ZONA_ESPANA,
        choices=sorted(GEO_POR_ZONA),
        help=f"zona que se extrae de la respuesta (por defecto, {ZONA_ESPANA})",
    )
    _opciones_comunes(esios)
    return parser


def _opciones_de_rango(sub: argparse.ArgumentParser) -> None:
    """Los dos argumentos de fecha, iguales en todas las fuentes."""
    sub.add_argument("inicio", type=_fecha, help="primer día, AAAA-MM-DD")
    sub.add_argument(
        "fin", type=_fecha, nargs="?", help="último día, incluido (por defecto, el de inicio)"
    )


def _opciones_comunes(sub: argparse.ArgumentParser) -> None:
    """Las opciones que no dependen de la fuente."""
    sub.add_argument(
        "--forzar", action="store_true", help="vuelve a descargar los días que ya están"
    )
    sub.add_argument(
        "--data-dir", type=Path, help="carpeta de datos (por defecto, DATA_DIR de .env o ./data)"
    )
    sub.add_argument(
        "-v", "--detalle", action="store_true", help="muestra cada petición que se hace"
    )


def _fecha(texto: str) -> date:
    """Convierte ``AAAA-MM-DD`` en fecha, con un mensaje de error en castellano."""
    try:
        return date.fromisoformat(texto)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"fecha no válida: {texto!r} (formato AAAA-MM-DD)"
        ) from None


def _informe(titulo: str, resumen: Resumen, almacen: Almacen, fuente: str) -> str:
    """Texto final para la consola."""
    lineas = [titulo]
    lineas.append(f"  guardados:  {len(resumen.guardados)} ficheros Parquet")
    lineas.append(f"  ya estaban: {len(resumen.ya_estaban)} días, no se han pedido")
    lineas.append(f"  brutos:     {len(resumen.brutos)} respuestas guardadas")
    if resumen.incompletos:
        lineas.append("  incompletos (no se guardan; se volverán a pedir):")
        lineas += [f"    serie {s} del {d}" for s, d in resumen.incompletos]
    if resumen.errores:
        lineas.append("  errores:")
        lineas += [f"    {e}" for e in resumen.errores]
    lineas.append(f"  datos en:   {almacen.raiz / 'canonico' / fuente}")
    return "\n".join(lineas)


if __name__ == "__main__":
    raise SystemExit(main())
