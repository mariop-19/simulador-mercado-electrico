"""La batería virtual y el programa que le entrega cada estrategia (ADR-0004).

Tres piezas:

- ``ParametrosBateria``: los números de la batería (potencia, capacidad,
  eficiencia…), con los valores del diseño por defecto. Se leen del fichero de
  configuración (``simulador.config.leer_configuracion``).
- ``Programa``: una orden por periodo del mercado del día D, en MW en el punto
  de conexión. **Positiva si descarga (vende), negativa si carga (compra).**
- ``Bateria.comprobar``: dice si la batería puede ejecutar un programa y, si
  no, por qué.

Las reglas, que valen igual para todas las estrategias y para el oráculo:

- |orden| ≤ potencia.
- La eficiencia es simétrica: se pierde √0,88 ≈ 93,8 % al cargar y lo mismo al
  descargar. Cargar 1 MWh de la red sube la energía almacenada 0,938 MWh, y
  entregar 1 MWh a la red la baja 1,066 MWh.
- La energía almacenada se queda entre el mínimo y el máximo (0,2 y 1,8 MWh).
- Cada día **empieza y acaba en el mínimo**: los días son independientes.
- La energía que sale de la batería en el día (lo que baja la energía
  almacenada) no pasa de ``ciclos_por_dia`` × energía útil (1,6 MWh).

El programa se acepta o se rechaza entero: ``comprobar`` no recorta ni corrige
nada. Las estrategias la usan antes de entregar su programa, y el motor del
backtest al recibirlo.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

from simulador.dominio.calendario import Periodo, periodos_del_dia

# Margen para los errores de redondeo al sumar energías: 1 Wh. Un programa que se
# pasa de un límite menos que esto se da por bueno (ADR-0004).
TOLERANCIA_MWH = 1e-6


class ParametrosBateria(BaseModel):
    """Los números de la batería. Los valores por defecto son los del diseño.

    Atributos:
        potencia_mw: potencia máxima, al cargar y al descargar.
        capacidad_mwh: capacidad nominal.
        eficiencia_ida_vuelta: la fracción de la energía comprada que se puede
            volver a vender después de guardarla.
        estado_carga_min, estado_carga_max: los límites de la energía almacenada,
            como fracción de la capacidad.
        ciclos_por_dia: cuántas veces al día puede salir la energía útil.
        coste_degradacion_eur_mwh: lo que cuesta cada MWh vendido por el desgaste.
            Lo usa la liquidación, no la comprobación del programa.
    """

    # ``frozen``: nadie cambia los parámetros a mitad de un backtest.
    # ``extra="forbid"``: una clave mal escrita en el fichero da error en vez de
    # ignorarse y dejar el valor por defecto sin que nadie se entere.
    # ``allow_inf_nan=False``: ``inf`` y ``nan`` no son parámetros.
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    potencia_mw: float = Field(default=1.0, gt=0)
    capacidad_mwh: float = Field(default=2.0, gt=0)
    eficiencia_ida_vuelta: float = Field(default=0.88, gt=0, le=1)
    estado_carga_min: float = Field(default=0.10, ge=0, lt=1)
    estado_carga_max: float = Field(default=0.90, gt=0, le=1)
    ciclos_por_dia: float = Field(default=1.0, gt=0)
    coste_degradacion_eur_mwh: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def _minimo_por_debajo_del_maximo(self) -> ParametrosBateria:
        if self.estado_carga_min >= self.estado_carga_max:
            raise ValueError(
                f"estado_carga_min ({self.estado_carga_min}) tiene que ser menor que "
                f"estado_carga_max ({self.estado_carga_max})"
            )
        return self

    @property
    def eficiencia_por_sentido(self) -> float:
        """La eficiencia al cargar, que es también la de descargar: √0,88 ≈ 0,938."""
        return math.sqrt(self.eficiencia_ida_vuelta)

    @property
    def energia_min(self) -> float:
        """La energía almacenada mínima, en MWh. Cada día empieza y acaba aquí."""
        return self.estado_carga_min * self.capacidad_mwh

    @property
    def energia_max(self) -> float:
        """La energía almacenada máxima, en MWh."""
        return self.estado_carga_max * self.capacidad_mwh

    @property
    def energia_util(self) -> float:
        """La energía que cabe entre el mínimo y el máximo: un ciclo completo."""
        return self.energia_max - self.energia_min

    @property
    def salida_max_dia(self) -> float:
        """Lo máximo que puede bajar la energía almacenada en un día, en MWh."""
        return self.ciclos_por_dia * self.energia_util


@dataclass(frozen=True)
class Programa:
    """Lo que entrega una estrategia: una orden por periodo del mercado del día D.

    Atributos:
        dia: el día peninsular al que se aplica.
        ordenes: la potencia de cada periodo en MW, en el orden de
            ``periodos_del_dia(dia)``. Positiva si descarga (vende), negativa si
            carga (compra). Se acepta cualquier secuencia de números; se guarda
            como tupla de ``float``.

    Raises:
        ValueError: si no hay exactamente una orden por periodo del mercado.
    """

    dia: date
    ordenes: tuple[float, ...]

    def __post_init__(self) -> None:
        # La dataclass es inmutable, así que la conversión se guarda con
        # ``object.__setattr__``: es la forma de hacerlo dentro del constructor.
        object.__setattr__(self, "ordenes", tuple(float(x) for x in self.ordenes))
        n = len(periodos_del_dia(self.dia))
        if len(self.ordenes) != n:
            raise ValueError(
                f"El {self.dia} tiene {n} periodos y el programa trae {len(self.ordenes)} "
                "órdenes: tiene que haber una orden por periodo"
            )

    @classmethod
    def reposo(cls, dia: date) -> Programa:
        """El programa que no hace nada: todas las órdenes a cero.

        Es el que se ejecuta el día que se rechaza el de una estrategia.
        """
        return cls(dia=dia, ordenes=(0.0,) * len(periodos_del_dia(dia)))

    @property
    def periodos(self) -> tuple[Periodo, ...]:
        """Los periodos del mercado a los que corresponde cada orden."""
        return periodos_del_dia(self.dia)


@dataclass(frozen=True)
class Comprobacion:
    """El resultado de comprobar un programa.

    Atributos:
        valido: si la batería lo puede ejecutar tal cual.
        motivo: la primera regla que incumple, con el periodo; vacío si es válido.
        energia: la energía almacenada en MWh al empezar el día y al acabar cada
            periodo (una más que órdenes). Si el programa no es válido, sigue
            las órdenes tal cual aunque se salga de los límites.
        salida_mwh: cuánto ha bajado en total la energía almacenada en el día.
    """

    valido: bool
    motivo: str
    energia: tuple[float, ...]
    salida_mwh: float


class Bateria:
    """Una batería con unos parámetros. No guarda estado: cada día empieza en el mínimo."""

    def __init__(self, parametros: ParametrosBateria | None = None) -> None:
        self.parametros = parametros or ParametrosBateria()

    def comprobar(self, programa: Programa) -> Comprobacion:
        """Simula el programa periodo a periodo y dice si cumple todas las reglas.

        No lanza excepciones por un programa imposible: lo devuelve como no
        válido con el motivo, porque un programa rechazado es parte del juego
        (el día se liquida a 0 € y queda una incidencia).
        """
        p = self.parametros
        eficiencia = p.eficiencia_por_sentido
        energia = p.energia_min
        salida = 0.0
        trayectoria = [energia]
        # Todas las reglas que incumple, en orden; el motivo es la primera.
        incumplimientos: list[str] = []

        for periodo, orden in zip(programa.periodos, programa.ordenes, strict=True):
            en = f"en el periodo de {periodo.inicio_peninsular.isoformat(timespec='minutes')}"

            if not math.isfinite(orden):
                incumplimientos.append(f"La orden {en} no es un número ({orden})")
            elif abs(orden) > p.potencia_mw + TOLERANCIA_MWH:
                incumplimientos.append(
                    f"Orden de {orden:.2f} MW {en}: el máximo es {p.potencia_mw:.2f} MW"
                )

            # Energía en la red en este periodo; la que entra o sale de la batería
            # es menor al cargar y mayor al descargar, por las pérdidas.
            en_red = orden * periodo.horas
            if orden < 0:
                energia -= en_red * eficiencia
            else:
                bajada = en_red / eficiencia
                energia -= bajada
                salida += bajada
            trayectoria.append(energia)

            if energia < p.energia_min - TOLERANCIA_MWH:
                incumplimientos.append(
                    f"La batería bajaría a {energia:.3f} MWh {en}: el mínimo es "
                    f"{p.energia_min:.3f} MWh"
                )
            elif energia > p.energia_max + TOLERANCIA_MWH:
                incumplimientos.append(
                    f"La batería subiría a {energia:.3f} MWh {en}: el máximo es "
                    f"{p.energia_max:.3f} MWh"
                )
            if salida > p.salida_max_dia + TOLERANCIA_MWH:
                incumplimientos.append(
                    f"Habrían salido {salida:.3f} MWh de la batería {en}: el límite es "
                    f"{p.salida_max_dia:.3f} MWh al día ({p.ciclos_por_dia:g} ciclos)"
                )

        if abs(energia - p.energia_min) > TOLERANCIA_MWH:
            incumplimientos.append(
                f"El día acaba con {energia:.3f} MWh en la batería: tiene que acabar en el "
                f"mínimo, {p.energia_min:.3f} MWh"
            )

        return Comprobacion(
            valido=not incumplimientos,
            motivo=incumplimientos[0] if incumplimientos else "",
            energia=tuple(trayectoria),
            salida_mwh=salida,
        )
