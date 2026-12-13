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

from simulador.backtest.metricas import metricas
from simulador.backtest.motor import Backtest, LectorConCache, ejecutar
from simulador.backtest.resultados import Fuente, guardar
from simulador.config import (
    RUTA_CONFIGURACION,
    Ajustes,
    ErrorDeConfiguracion,
    leer_configuracion,
)
from simulador.dominio.bateria import Bateria, ParametrosBateria
from simulador.dominio.foto import DIAS_DE_HISTORIA, HORA_DE_CIERRE
from simulador.estrategias.registro import ESTRATEGIAS, crear
from simulador.ingesta.almacen import Almacen

# La fuente de los precios del simulador y, de cada una, la serie del precio
# spot. Por defecto ESIOS (ADR-0002); las otras sirven para comparar.
SERIE_POR_FUENTE = {"esios": "600", "redata": "600", "omie": "600"}
FUENTE_POR_DEFECTO = "esios"

# Cuántos días sin precios se muestran uno a uno en el resumen.
DIAS_SIN_PRECIOS_MOSTRADOS = 5


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada. ``argv`` es para los tests; por defecto se leen los argumentos reales."""
    parser = _parser()
    args = parser.parse_args(argv)
    fin = args.fin or args.inicio
    if fin < args.inicio:
        parser.error(f"fin ({fin}) es anterior a inicio ({args.inicio})")
    if args.dias_de_historia < 0:
        parser.error(f"--dias-de-historia no puede ser negativo: {args.dias_de_historia}")
    try:
        configuracion = leer_configuracion(args.config)
    except ErrorDeConfiguracion as error:
        parser.error(str(error))

    logging.basicConfig(
        level=logging.INFO if args.detalle else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    data_dir = args.data_dir or Ajustes().data_dir
    almacen = Almacen(data_dir)
    fuente = Fuente(args.fuente, SERIE_POR_FUENTE[args.fuente], args.zona)

    # Una sola caché para el motor y el oráculo: cada día se lee una vez.
    leer_precios = LectorConCache(
        lambda dia: almacen.precios_del_dia(fuente.fuente, fuente.serie, fuente.zona, dia)
    )

    nombres = list(dict.fromkeys(args.estrategias or ESTRATEGIAS))
    bateria = Bateria(configuracion.bateria)
    backtest = ejecutar(
        args.inicio,
        fin,
        crear(nombres, leer_precios),
        bateria,
        leer_precios,
        args.dias_de_historia,
    )

    carpeta = None
    if backtest.dias_simulados:
        carpeta = guardar(
            backtest,
            data_dir,
            fuente,
            configuracion.bateria,
            args.dias_de_historia,
            HORA_DE_CIERRE,
        )
    print(_informe(backtest, fuente, configuracion.bateria, carpeta))
    return 0 if backtest.dias_simulados else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulador.backtest",
        description="Simula las estrategias sobre los precios guardados y mide su % de captura.",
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
    parser.add_argument("--zona", default="ES", help="zona de los precios (por defecto, ES)")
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


def _informe(
    backtest: Backtest, fuente: Fuente, bateria: ParametrosBateria, carpeta: Path | None
) -> str:
    """El resumen que se muestra al acabar."""
    dias = backtest.dias_simulados
    sin_precios = backtest.dias_sin_precios
    lineas = [
        f"Backtest del {backtest.inicio} al {backtest.fin} · {fuente} · {dias} días simulados"
        + (f" ({len(sin_precios)} sin precios)" if sin_precios else ""),
        "",
    ]
    if dias:
        tabla = metricas(backtest.dias(), backtest.periodos(), bateria, backtest.estrategias)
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
