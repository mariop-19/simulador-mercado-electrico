"""Lanzar un backtest: de una petición a unos resultados guardados.

Es el caso de uso, el trabajo de verdad. Quien lo pide —el comando
``simulador-backtest`` o el ``POST /backtests`` de la API— solo tiene
que traducir lo que recibe a una ``Peticion``, llamar a ``lanzar`` y dar forma a
lo que devuelve. El montaje vive aquí: abrir el almacén, compartir una sola
caché de precios entre el motor y el oráculo, crear las estrategias, recorrer
los días y guardar el resultado en su carpeta.

Está fuera del comando a propósito. Si viviera dentro de ``main()``, la API no
podría llamarlo y tendría que copiarlo, y dos copias del mismo montaje acaban
divergiendo: un backtest lanzado desde la API dejaría de ser comparable con uno
lanzado desde el terminal, que es justo lo que el ADR-0001 no permite.

No sabe nada de argparse, de HTTP ni de cómo se imprime un resumen: recibe datos
y devuelve datos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from simulador.backtest.metricas import metricas
from simulador.backtest.motor import Backtest, LectorConCache, ejecutar
from simulador.backtest.resultados import Fuente, guardar
from simulador.config import Ajustes
from simulador.dominio.bateria import Bateria, ParametrosBateria
from simulador.dominio.foto import DIAS_DE_HISTORIA, HORA_DE_CIERRE
from simulador.estrategias.registro import ESTRATEGIAS, crear
from simulador.ingesta.almacen import Almacen

# De dónde pueden salir los precios del simulador y, de cada fuente, la serie del
# precio spot. Por defecto ESIOS (ADR-0002); las otras sirven para comparar.
SERIE_POR_FUENTE = {"esios": "600", "redata": "600", "omie": "600"}
FUENTE_POR_DEFECTO = "esios"
ZONA_POR_DEFECTO = "ES"


class ErrorDePeticion(ValueError):
    """La petición no se puede ejecutar: el rango al revés, una fuente que no existe…

    Es culpa de quien la pide, no del simulador: la CLI la convierte en un error
    de argumentos y la API, en un 422.
    """


@dataclass(frozen=True)
class Peticion:
    """Qué backtest hay que correr. Solo datos, ya validados.

    Atributos:
        inicio, fin: el rango de días, los dos incluidos.
        estrategias: los nombres, en el orden en que se ejecutan y salen en el
            resumen. Vacío son todas las del catálogo; los repetidos se quitan.
        fuente, zona: de dónde salen los precios (ADR-0002).
        bateria: las reglas del activo. Por defecto las del diseño; quien lanza
            el backtest las lee de ``config/simulador.toml``.
        dias_de_historia: cuántos días de precios lleva la foto de cada día.
        data_dir: la carpeta de datos, con el almacén y los resultados. Por
            defecto, la de los ajustes (``DATA_DIR``).

    Raises:
        ErrorDePeticion: si el rango está al revés, los días de historia son
            negativos, la fuente no da precios o alguna estrategia no existe.
    """

    inicio: date
    fin: date
    estrategias: tuple[str, ...] = ()
    fuente: str = FUENTE_POR_DEFECTO
    zona: str = ZONA_POR_DEFECTO
    bateria: ParametrosBateria = field(default_factory=ParametrosBateria)
    dias_de_historia: int = DIAS_DE_HISTORIA
    data_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.fin < self.inicio:
            raise ErrorDePeticion(f"fin ({self.fin}) es anterior a inicio ({self.inicio})")
        if self.dias_de_historia < 0:
            raise ErrorDePeticion(
                f"los días de historia no pueden ser negativos: {self.dias_de_historia}"
            )
        if self.fuente not in SERIE_POR_FUENTE:
            raise ErrorDePeticion(
                f"No hay precios de {self.fuente}. Las fuentes: {', '.join(SERIE_POR_FUENTE)}"
            )
        # Sin estrategias, todas; y el orden es el de la primera vez que sale
        # cada nombre, no el del catálogo.
        nombres = tuple(dict.fromkeys(self.estrategias)) or tuple(ESTRATEGIAS)
        desconocidas = [n for n in nombres if n not in ESTRATEGIAS]
        if desconocidas:
            raise ErrorDePeticion(
                f"Estrategias desconocidas: {', '.join(desconocidas)}. "
                f"Las que hay: {', '.join(ESTRATEGIAS)}"
            )
        object.__setattr__(self, "estrategias", nombres)


@dataclass(frozen=True)
class Lanzamiento:
    """Un backtest recién corrido: lo que salió y con qué se corrió.

    Atributos:
        peticion: lo que se pidió, ya normalizado.
        backtest: los resultados en memoria.
        fuente: la fuente de precios concreta, con su serie y su zona.
        carpeta: dónde quedaron guardados, o ``None`` si no se simuló ningún día
            y no había nada que guardar.
    """

    peticion: Peticion
    backtest: Backtest
    fuente: Fuente
    carpeta: Path | None

    @property
    def bateria(self) -> ParametrosBateria:
        return self.peticion.bateria

    def metricas(self) -> pd.DataFrame:
        """Una fila por estrategia, la misma tabla que la de un backtest guardado.

        Hay que haber simulado al menos un día: sin días no hay nada que medir.
        """
        return metricas(
            self.backtest.dias(),
            self.backtest.periodos(),
            self.bateria,
            self.backtest.estrategias,
        )

    def comando_de_descarga(self) -> str:
        """El comando que baja los días que faltaron, para enseñárselo a quien lanzó.

        Tiene que haber alguno en ``backtest.dias_sin_precios``. Pide del primero
        al último: la ingesta se salta los que ya están.
        """
        sin_precios = self.backtest.dias_sin_precios
        return (
            f"python -m simulador.ingesta {self.fuente.fuente} "
            f"{sin_precios[0][0]} {sin_precios[-1][0]}"
        )


def lanzar(peticion: Peticion) -> Lanzamiento:
    """Corre el backtest de ``peticion`` con los precios ya guardados y lo guarda.

    No descarga nada: un día que no esté en el almacén, o que esté con huecos, no
    se simula y queda listado con su motivo en ``backtest.dias_sin_precios``. Si
    no se pudo simular ninguno, no se escribe nada y ``carpeta`` es ``None``.
    """
    data_dir = peticion.data_dir or Ajustes().data_dir
    almacen = Almacen(data_dir)
    fuente = Fuente(peticion.fuente, SERIE_POR_FUENTE[peticion.fuente], peticion.zona)

    # Una sola caché para el motor y el oráculo: cada día se lee una vez.
    leer_precios = LectorConCache(
        lambda dia: almacen.precios_del_dia(fuente.fuente, fuente.serie, fuente.zona, dia)
    )

    backtest = ejecutar(
        peticion.inicio,
        peticion.fin,
        crear(peticion.estrategias, leer_precios),
        Bateria(peticion.bateria),
        leer_precios,
        peticion.dias_de_historia,
    )

    carpeta = None
    if backtest.dias_simulados:
        carpeta = guardar(
            backtest,
            data_dir,
            fuente,
            peticion.bateria,
            peticion.dias_de_historia,
            HORA_DE_CIERRE,
        )
    return Lanzamiento(peticion=peticion, backtest=backtest, fuente=fuente, carpeta=carpeta)
