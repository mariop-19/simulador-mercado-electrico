"""Comando de ingesta: ``python -m simulador.ingesta`` (o ``simulador-ingesta`` si está instalado).

Hay un subcomando por fuente, y todos aceptan las mismas opciones de rango,
carpeta y detalle; lo que cambia es qué se pide y, en ESIOS y OMIE, de qué zona.
El subcomando ``validar`` no descarga nada: cruza lo ya guardado de REData y
ESIOS con OMIE.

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

    # Los ficheros de OMIE, el operador del mercado (sin token)
    python -m simulador.ingesta omie 2026-10-01 2026-10-31

    # Y el cruce: ¿cuadran REData y ESIOS con OMIE en todo octubre?
    python -m simulador.ingesta validar 2026-10-01 2026-10-31

El token de ESIOS **no se pasa por la línea de comandos** a propósito: acabaría
en el historial del terminal y en los registros del sistema. Se lee de
``ESIOS_TOKEN`` (en ``.env`` o en el entorno), que es también como lo leerá la
Lambda de la fase 4 desde el gestor de secretos.

Termina con código 0 si todo fue bien y con 1 si algún tramo falló, para que un
programador de tareas pueda avisar. Los días incompletos no cuentan como error:
se avisan y se vuelven a pedir en la siguiente ejecución. ``validar`` termina con
1 si algún día no cuadra o no se ha podido cruzar.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from simulador.config import Ajustes
from simulador.dominio.canonico import HORA_PENINSULAR
from simulador.ingesta.almacen import Almacen
from simulador.ingesta.descarga import (
    Resumen,
    descargar_esios,
    descargar_omie,
    descargar_redata,
)
from simulador.ingesta.esios import FUENTE as FUENTE_ESIOS
from simulador.ingesta.esios import (
    GEO_POR_ZONA,
    INDICADOR_PRECIO_SPOT,
    ZONA_ESPANA,
    ClienteESIOS,
)
from simulador.ingesta.omie import COLUMNA_POR_ZONA, ClienteOMIE
from simulador.ingesta.omie import FUENTE as FUENTE_OMIE
from simulador.ingesta.redata import FUENTE as FUENTE_REDATA
from simulador.ingesta.redata import SERIE_PRECIO_SPOT, ClienteREData
from simulador.ingesta.validacion import TOLERANCIA, Estado, InformeCruce, cruzar

# Cuántos periodos distintos se muestran por día en el informe del cruce.
DIFERENCIAS_POR_DIA = 5


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. ``argv`` es para los tests; por defecto se leen los argumentos reales."""
    parser = _parser()
    args = parser.parse_args(argv)
    fin = args.fin or args.inicio
    if fin < args.inicio:
        parser.error(f"fin ({fin}) es anterior a inicio ({args.inicio})")
    if args.fuente == "validar" and args.tolerancia < 0:
        parser.error(f"la tolerancia no puede ser negativa: {args.tolerancia}")

    ajustes = Ajustes()
    data_dir = args.data_dir or ajustes.data_dir
    logging.basicConfig(
        level=logging.INFO if args.detalle else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    almacen = Almacen(data_dir)

    if args.fuente == "validar":
        return _validar(args, almacen, fin)

    if args.fuente == "redata":
        # Sin repetidos y en el orden dado; si no se indica ninguna, el spot.
        series = list(dict.fromkeys(args.series or [SERIE_PRECIO_SPOT]))
        with ClienteREData() as cliente:
            resumen = descargar_redata(cliente, almacen, args.inicio, fin, series, args.forzar)
        titulo = f"REData del {args.inicio} al {fin}, series {', '.join(series)}"
        fuente = FUENTE_REDATA
    elif args.fuente == "omie":
        with ClienteOMIE() as cliente:
            resumen = descargar_omie(cliente, almacen, args.inicio, fin, args.zona, args.forzar)
        titulo = f"OMIE del {args.inicio} al {fin}, zona {args.zona}"
        fuente = FUENTE_OMIE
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

    omie = fuentes.add_parser("omie", help="ficheros de precios marginales de OMIE (sin token)")
    _opciones_de_rango(omie)
    omie.add_argument(
        "--zona",
        default="ES",
        choices=sorted(COLUMNA_POR_ZONA),
        help="zona que se guarda; el fichero trae las dos (por defecto, ES)",
    )
    _opciones_comunes(omie)

    validar = fuentes.add_parser(
        "validar", help="cruza los precios guardados de REData y ESIOS con los de OMIE"
    )
    _opciones_de_rango(validar)
    validar.add_argument(
        "--fuente",
        dest="fuentes",
        action="append",
        choices=[FUENTE_REDATA, FUENTE_ESIOS],
        help="fuente que se cruza; se puede repetir (por defecto, redata y esios)",
    )
    validar.add_argument("--zona", default="ES", help="zona que se compara (por defecto, ES)")
    validar.add_argument(
        "--tolerancia",
        type=float,
        default=TOLERANCIA,
        help=f"diferencia de precio que se da por buena, en EUR/MWh (por defecto, {TOLERANCIA})",
    )
    _opciones_de_carpeta(validar)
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
    _opciones_de_carpeta(sub)


def _opciones_de_carpeta(sub: argparse.ArgumentParser) -> None:
    """La carpeta de datos y el detalle, que también usa ``validar``."""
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


def _validar(args: argparse.Namespace, almacen: Almacen, fin: date) -> int:
    """El subcomando ``validar``: cruza lo guardado e imprime el informe."""
    fuentes = list(dict.fromkeys(args.fuentes or [FUENTE_REDATA, FUENTE_ESIOS]))
    informe = cruzar(almacen, args.inicio, fin, fuentes, zona=args.zona, tolerancia=args.tolerancia)
    print(_informe_cruce(informe))
    return 0 if informe.cuadra else 1


def _informe_cruce(informe: InformeCruce) -> str:
    """Texto final del cruce: un resumen por fuente y el detalle de lo que no cuadra."""
    lineas = [
        f"Cruce con {informe.referencia} del {informe.inicio} al {informe.fin}, "
        f"serie {informe.serie}, zona {informe.zona} "
        f"(tolerancia {informe.tolerancia:g} EUR/MWh)"
    ]
    ancho = max(len(f) for f in informe.fuentes) + 1
    for fuente in informe.fuentes:
        cuentas = ", ".join(f"{informe.contar(fuente, e)} {e}" for e in Estado)
        agrupados = informe.agrupados(fuente)
        if agrupados:
            # Días de 2025 que la fuente da en cuartos y el mercado tenía en horas.
            cuentas += f" ({agrupados} agrupados en horas del mercado)"
        lineas.append(f"  {fuente + ':':<{ancho}} {cuentas}")

    problemas = [d for d in informe.dias if d.estado is not Estado.CUADRA]
    if problemas:
        lineas.append("  días que no cuadran:")
    for cruce in problemas:
        lineas.append(f"    {cruce.dia} {cruce.fuente} [{cruce.estado}]: {cruce.motivo}")
        for diferencia in cruce.diferencias[:DIFERENCIAS_POR_DIA]:
            # En hora peninsular y con su desfase: los días de cambio de hora
            # tienen dos "02:00" y así se distinguen.
            hora = diferencia.inicio.astimezone(HORA_PENINSULAR).isoformat(timespec="minutes")
            lineas.append(
                f"      {hora}  {informe.referencia} {diferencia.referencia:.2f}"
                f"  {cruce.fuente} {diferencia.fuente:.2f}"
            )
        resto = len(cruce.diferencias) - DIFERENCIAS_POR_DIA
        if resto > 0:
            lineas.append(f"      … y {resto} periodos más")
    if informe.cuadra:
        lineas.append("  todo cuadra")
    return "\n".join(lineas)


if __name__ == "__main__":
    raise SystemExit(main())
