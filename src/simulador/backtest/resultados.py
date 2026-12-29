"""Guarda el resultado de un backtest en su propia carpeta, sin pisar los anteriores.

Estructura bajo la carpeta de datos::

    data/resultados/<AAAAMMDDTHHMMSSZ>_<inicio>_<fin>/
        dias.parquet       una fila por estrategia y día
        periodos.parquet   una fila por estrategia, día y periodo
        ejecucion.json     con qué se calculó: rango, fuente, batería, código…

``ejecucion.json`` existe porque los resultados solo se comparan entre
ejecuciones con las mismas reglas (ADR-0001): hay que poder saber cuáles eran.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path

from simulador.backtest.motor import Backtest
from simulador.dominio.bateria import ParametrosBateria

# De dónde sale el commit cuando no hay git, como en el contenedor: la imagen la
# lleva puesta desde que se construye. Es la salida de ``git describe --always
# --dirty``, que añade ``-dirty`` si había cambios sin commit.
VARIABLE_DEL_COMMIT = "SIMULADOR_COMMIT"
MARCA_DE_CAMBIOS = "-dirty"


@dataclass(frozen=True)
class Fuente:
    """De dónde salen los precios del backtest (ADR-0002)."""

    fuente: str
    serie: str
    zona: str

    def __str__(self) -> str:
        return f"{self.fuente} {self.serie} {self.zona}"


def guardar(
    backtest: Backtest,
    raiz: Path,
    fuente: Fuente,
    bateria: ParametrosBateria,
    dias_de_historia: int,
    hora_de_cierre: time,
    ahora: datetime | None = None,
) -> Path:
    """Escribe los tres ficheros del backtest en una carpeta nueva y devuelve su ruta.

    Args:
        raiz: la carpeta de datos (``DATA_DIR``); los resultados van en
            ``raiz/resultados``.
        ahora: el instante de la ejecución, que da nombre a la carpeta; por
            defecto, ahora.
    """
    ahora = (ahora or datetime.now(UTC)).astimezone(UTC)
    nombre = f"{ahora:%Y%m%dT%H%M%SZ}_{backtest.inicio}_{backtest.fin}"
    carpeta = _carpeta_nueva(Path(raiz) / "resultados", nombre)

    backtest.dias().to_parquet(carpeta / "dias.parquet", index=False)
    backtest.periodos().to_parquet(carpeta / "periodos.parquet", index=False)
    ejecucion = {
        "inicio": backtest.inicio.isoformat(),
        "fin": backtest.fin.isoformat(),
        "ejecutado": ahora.isoformat(timespec="seconds"),
        "fuente": {"fuente": fuente.fuente, "serie": fuente.serie, "zona": fuente.zona},
        "estrategias": list(backtest.estrategias),
        "bateria": bateria.model_dump(),
        "dias_de_historia": dias_de_historia,
        "hora_de_cierre": hora_de_cierre.isoformat(timespec="minutes"),
        "dias_simulados": backtest.dias_simulados,
        "dias_sin_precios": [
            {"dia": dia.isoformat(), "motivo": motivo} for dia, motivo in backtest.dias_sin_precios
        ],
        "codigo": _version_del_codigo(),
    }
    (carpeta / "ejecucion.json").write_bytes(
        json.dumps(ejecucion, ensure_ascii=False, indent=2).encode("utf-8")
    )
    return carpeta


def _carpeta_nueva(padre: Path, nombre: str) -> Path:
    """Crea ``padre/nombre``; si ya existe (dos ejecuciones en el mismo segundo), con un sufijo."""
    padre.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        carpeta = padre / (nombre if n == 1 else f"{nombre}_{n}")
        try:
            carpeta.mkdir()
        except FileExistsError:
            continue
        return carpeta
    raise FileExistsError(f"Demasiadas carpetas {nombre} en {padre}")


def _version_del_codigo() -> dict[str, object] | None:
    """El commit y si había cambios sin guardar, o ``None`` si no se puede saber.

    Lo dice git y, donde no lo hay, ``SIMULADOR_COMMIT``. Con cambios sin commit, el
    commit no basta para repetir el resultado: por eso se apunta.
    """
    try:
        commit = _git("rev-parse", "--short", "HEAD")
        cambios = _git("status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.SubprocessError):
        apuntado = os.environ.get(VARIABLE_DEL_COMMIT, "")
        if not apuntado:
            return None
        commit = apuntado.removesuffix(MARCA_DE_CAMBIOS)
        cambios = commit != apuntado
    return {"commit": commit, "cambios_sin_commit": bool(cambios)}


def _git(*argumentos: str) -> str:
    salida = subprocess.run(
        ["git", *argumentos], capture_output=True, text=True, check=True, timeout=10
    )
    return salida.stdout.strip()
