"""La liquidación de un día: cuánto se gana con un programa a los precios reales (ADR-0004).

Con p el precio de cada periodo (€/MWh), x la orden (MW, positiva si vende) y Δt
la duración del periodo (0,25 h o 1 h)::

    beneficio = Σ p · x · Δt  −  coste_degradación · Σ max(x, 0) · Δt

Antes se comprueba el programa con la batería. Si no es válido, no se ejecuta
nada: ese día se liquida el reposo (0 €) y queda una incidencia con el motivo.

Los precios negativos no necesitan nada especial: cargar (x < 0) a un precio
negativo hace p · x positivo, y la batería cobra por consumir.

Es la misma para todas las estrategias y para el oráculo (ADR-0001), y la usarán
igual el backtest y el modo en vivo de la fase 5.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.precios import PreciosDia


@dataclass(frozen=True)
class Liquidacion:
    """El resultado económico de un día.

    Los importes llevan signo: con precios negativos, ``importe_compras_eur``
    puede ser negativo (cobrar por cargar) y ``importe_ventas_eur`` también
    (pagar por descargar).

    Atributos:
        dia: el día liquidado.
        valido: si el programa entregado pasó la comprobación de la batería.
        incidencia: el motivo del rechazo, o vacío si era válido.
        ordenes: las órdenes ejecutadas: las del programa, o todo ceros si se
            rechazó.
        beneficios: el beneficio de cada periodo, en €, ya con la degradación.
        beneficio_eur: el beneficio del día, la suma de ``beneficios``.
        importe_ventas_eur: Σ p · x · Δt de los periodos en que descarga.
        importe_compras_eur: Σ p · |x| · Δt de los periodos en que carga.
        degradacion_eur: el coste de degradación de la energía vendida.
        energia_vendida_mwh, energia_comprada_mwh: la energía en el punto de
            conexión, sin signo.
        salida_mwh: cuánto ha bajado la energía almacenada; entre la energía útil
            da los ciclos equivalentes.
    """

    dia: date
    valido: bool
    incidencia: str
    ordenes: tuple[float, ...]
    beneficios: tuple[float, ...]
    beneficio_eur: float
    importe_ventas_eur: float
    importe_compras_eur: float
    degradacion_eur: float
    energia_vendida_mwh: float
    energia_comprada_mwh: float
    salida_mwh: float


def liquidar(programa: Programa, precios: PreciosDia, bateria: Bateria) -> Liquidacion:
    """Liquida ``programa`` con los precios reales de su día.

    Raises:
        ValueError: si los precios no son del mismo día o no tienen los mismos
            periodos que el programa. Es un error del motor, no de la
            estrategia: por eso es una excepción y no una incidencia.
    """
    if precios.dia != programa.dia:
        raise ValueError(f"El programa es del {programa.dia} y los precios del {precios.dia}")
    if precios.periodos != programa.periodos:
        raise ValueError(f"Los precios del {precios.dia} no están en el calendario del mercado")

    comprobacion = bateria.comprobar(programa)
    ejecutado = programa if comprobacion.valido else Programa.reposo(programa.dia)
    coste = bateria.parametros.coste_degradacion_eur_mwh

    beneficios = []
    ventas = compras = vendida = comprada = 0.0
    for periodo, orden, precio in zip(
        ejecutado.periodos, ejecutado.ordenes, precios.valores, strict=True
    ):
        energia = orden * periodo.horas  # en la red, con signo: + vende, − compra
        if energia > 0:
            ventas += precio * energia
            vendida += energia
        else:
            compras += precio * -energia
            comprada += -energia
        beneficios.append(precio * energia - coste * max(energia, 0.0))

    return Liquidacion(
        dia=programa.dia,
        valido=comprobacion.valido,
        incidencia=comprobacion.motivo,
        ordenes=ejecutado.ordenes,
        beneficios=tuple(beneficios),
        # ``fsum`` suma sin acumular errores de redondeo: el total no depende del
        # orden de los periodos.
        beneficio_eur=math.fsum(beneficios),
        importe_ventas_eur=ventas,
        importe_compras_eur=compras,
        degradacion_eur=coste * vendida,
        energia_vendida_mwh=vendida,
        energia_comprada_mwh=comprada,
        salida_mwh=comprobacion.salida_mwh if comprobacion.valido else 0.0,
    )
