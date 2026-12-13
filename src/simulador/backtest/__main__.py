"""Comando de backtest: ``python -m simulador.backtest`` (``simulador-backtest`` instalado).

Simula las estrategias sobre los precios guardados en el almacén, guarda los
resultados en ``data/resultados/`` y muestra el resumen con el % de captura.
No descarga nada: los días que falten se listan con el comando para bajarlos.

Ejemplos::

    # Todas las estrategias, de octubre de 2025 a noviembre de 2026, con ESIOS
    python -m simulador.backtest 2025-10-01 2026-11-30

    # Solo el oráculo y la persistencia, un mes
    python -m simulador.backtest 2026-10-01 2026-10-31 \
        --estrategia oraculo --estrategia persistencia

    # Con otra batería y otra fuente de precios
    python -m simulador.backtest 2026-10-01 2026-10-31 --config config/grande.toml --fuente omie

Termina con 0 si se ha simulado al menos un día, con 1 si no se pudo simular
ninguno y con 2 si los argumentos o la configuración no valen.
"""

from __future__ import annotations

import argparse
import logging
import math
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from simulador.backtest.servicio import (
    FUENTE_POR_DEFECTO,
    SERIE_POR_FUENTE,
    ZONA_POR_DEFECTO,
    ErrorDePeticion,
    Lanzamiento,
    Peticion,
    lanzar,
)
from simulador.config import (
    RUTA_CONFIGURACION,
    ErrorDeConfiguracion,
    leer_configuracion,
)
from simulador.dominio.foto import DIAS_DE_HISTORIA
from simulador.estrategias.registro import ESTRATEGIAS

# Cuántos días sin precios se muestran uno a uno en el resumen.
DIAS_SIN_PRECIOS_MOSTRADOS = 5


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. ``argv`` es para los tests; por defecto se leen los argumentos reales.

    Solo traduce: de los argumentos a una ``Peticion``, y del ``Lanzamiento`` al
    resumen. El trabajo lo hace ``backtest.servicio.lanzar``.
    """
    parser = _parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.detalle else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    try:
        configuracion = leer_configuracion(args.config)
        peticion = Peticion(
            inicio=args.inicio,
            fin=args.fin or args.inicio,
            estrategias=tuple(args.estrategias or ()),
            fuente=args.fuente,
            zona=args.zona,
            bateria=configuracion.bateria,
            dias_de_historia=args.dias_de_historia,
            data_dir=args.data_dir,
        )
    except (ErrorDeConfiguracion, ErrorDePeticion) as error:
        parser.error(str(error))  # termina con 2

    lanzamiento = lanzar(peticion)
    print(_informe(lanzamiento))
    return 0 if lanzamiento.backtest.dias_simulados else 1


def _parser() -> argparse.ArgumentParser:
    estrategias = "\n".join(f"  {e.nombre:14} {e.descripcion}" for e in ESTRATEGIAS.values())
    parser = argparse.ArgumentParser(
        prog="python -m simulador.backtest",
        description="Simula las estrategias sobre los precios guardados y mide su % de captura.",
        # El catálogo sale del registro, no de una lista escrita aquí a mano.
        epilog=f"estrategias:\n{estrategias}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("inicio", type=date.fromisoformat, help="primer día, AAAA-MM-DD")
    parser.add_argument(
        "fin",
        type=date.fromisoformat,
        nargs="?",
        help="último día, incluido (por defecto, el mismo que inicio)",
    )
    parser.add_argument(
        "--estrategia",
        dest="estrategias",
        action="append",
        choices=list(ESTRATEGIAS),
        help="estrategia que se simula; se puede repetir (por defecto, todas)",
    )
    parser.add_argument(
        "--fuente",
        default=FUENTE_POR_DEFECTO,
        choices=list(SERIE_POR_FUENTE),
        help=f"de dónde salen los precios (por defecto, {FUENTE_POR_DEFECTO}; ADR-0002)",
    )
    parser.add_argument(
        "--zona",
        default=ZONA_POR_DEFECTO,
        help=f"zona de los precios (por defecto, {ZONA_POR_DEFECTO})",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=RUTA_CONFIGURACION,
        help=f"fichero con los parámetros de la batería (por defecto, {RUTA_CONFIGURACION})",
    )
    parser.add_argument(
        "--dias-de-historia",
        type=int,
        default=DIAS_DE_HISTORIA,
        help=f"días de precios en la foto de cada día (por defecto, {DIAS_DE_HISTORIA})",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="carpeta de datos; los resultados van en resultados/ (por defecto, DATA_DIR)",
    )
    parser.add_argument(
        "-v", "--detalle", action="store_true", help="muestra cada día según se simula"
    )
    return parser


def _informe(lanzamiento: Lanzamiento) -> str:
    """El resumen que se muestra al acabar."""
    backtest, fuente, carpeta = lanzamiento.backtest, lanzamiento.fuente, lanzamiento.carpeta
    dias = backtest.dias_simulados
    sin_precios = backtest.dias_sin_precios
    lineas = [
        f"Backtest del {backtest.inicio} al {backtest.fin} · {fuente} · {dias} días simulados"
        + (f" ({len(sin_precios)} sin precios)" if sin_precios else ""),
        "",
    ]
    if dias:
        tabla = lanzamiento.metricas()
        filas = [_CABECERA]
        for nombre, m in tabla.iterrows():
            filas.append(
                (
                    str(nombre),
                    _euros(m["beneficio_eur"]),
                    _porcentaje(m["captura"]),
                    _numero(m["error_prevision_eur_mwh"]),
                    _euros(m["peor_racha_eur"]),
                    _numero(m["ciclos"], 1),
                    str(m["dias_con_perdidas"]),
                    str(m["incidencias"]),
                )
            )
        anchos = [max(len(f[k]) for f in filas) for k in range(len(_CABECERA))]
        for f in filas:
            celdas = [f[0].ljust(anchos[0])] + [
                c.rjust(a) for c, a in zip(f[1:], anchos[1:], strict=True)
            ]
            lineas.append("   ".join(celdas))
        lineas.append("")

    if sin_precios:
        lineas.append("Días sin precios:")
        for dia, motivo in sin_precios[:DIAS_SIN_PRECIOS_MOSTRADOS]:
            lineas.append(f"  {dia}: {motivo}")
        if len(sin_precios) > DIAS_SIN_PRECIOS_MOSTRADOS:
            lineas.append(f"  y {len(sin_precios) - DIAS_SIN_PRECIOS_MOSTRADOS} más")
        lineas.append(
            "Para descargarlos: python -m simulador.ingesta "
            f"{fuente.fuente} {sin_precios[0][0]} {sin_precios[-1][0]}"
        )
        lineas.append("")

    if carpeta is not None:
        lineas.append(f"Resultados en {carpeta}")
    return "\n".join(lineas).rstrip()


_CABECERA = (
    "estrategia",
    "beneficio",
    "captura",
    "MAE €/MWh",
    "peor racha",
    "ciclos",
    "días en pérdidas",
    "incidencias",
)


def _euros(valor: float) -> str:
    """``120 345,12 €``: miles con espacio y decimales con coma."""
    return f"{valor:,.2f} €".replace(",", " ").replace(".", ",")


def _porcentaje(valor: float) -> str:
    """``88,9 %``, o ``—`` si no está definido (sin oráculo, o el oráculo no ganó nada)."""
    if math.isnan(valor):
        return "—"
    return f"{valor * 100:.1f} %".replace(".", ",")


def _numero(valor: float, decimales: int = 2) -> str:
    """``37,97``, o ``—`` si no está definido (una estrategia que no prevé)."""
    if math.isnan(valor):
        return "—"
    return f"{valor:,.{decimales}f}".replace(",", " ").replace(".", ",")


if __name__ == "__main__":
    raise SystemExit(main())
