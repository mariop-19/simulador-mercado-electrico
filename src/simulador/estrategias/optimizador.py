"""El mejor programa para unos precios dados: un problema lineal entero mixto (ADR-0004).

Lo usan el oráculo, con los precios reales del día D, y las estrategias que
optimizan sobre una previsión, como la persistencia con los precios de D-1.
Busca el programa de más beneficio que cumple todas las reglas de la batería.

El problema
-----------

Por cada periodo t, con duración Δt (0,25 h o 1 h), hay cuatro variables:

- cₜ ≥ 0: potencia de carga (MW);
- dₜ ≥ 0: potencia de descarga (MW);
- eₜ: energía almacenada al acabar el periodo (MWh);
- bₜ ∈ {0, 1}: 1 si en ese periodo puede descargar, 0 si puede cargar.

Con η = √eficiencia_ida_vuelta, la eficiencia en cada sentido::

    maximizar   Σ pₜ · (dₜ − cₜ) · Δt  −  coste_degradación · Σ dₜ · Δt

    eₜ = eₜ₋₁ + η · cₜ · Δt − dₜ · Δt / η       la energía periodo a periodo
    e₋₁ = e_último = energía mínima               empieza y acaba en el mínimo
    energía mínima ≤ eₜ ≤ energía máxima
    Σ dₜ · Δt / η ≤ salida máxima del día          un ciclo al día
    dₜ ≤ potencia · bₜ,  cₜ ≤ potencia · (1 − bₜ)  nunca carga y descarga a la vez

La orden de cada periodo es xₜ = dₜ − cₜ.

Por qué hace falta bₜ
---------------------

Sin la binaria, el problema sería lineal y más fácil, pero con precios
negativos daría un programa imposible: si la red paga por consumir, lo mejor es
cargar y descargar a la vez y perder energía en la eficiencia, para consumir más
de lo que cabe en la batería. Un programa tiene un solo valor por periodo, así
que eso no se puede ejecutar. Para un día de cuartos son 384 variables, 96 de
ellas binarias, y HiGHS (el motor de ``scipy.optimize.milp``) lo resuelve en
milisegundos.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_array

from simulador.dominio.bateria import Bateria, Programa
from simulador.dominio.calendario import periodos_del_dia

# Hasta dónde se acerca HiGHS al óptimo antes de parar. El valor por defecto
# (0,01 %) dejaría al oráculo un poco por debajo de lo posible: alguna estrategia
# podría superarlo por céntimos y el % de captura pasaría del 100 %.
HOLGURA_DEL_OPTIMO = 1e-9

# Las órdenes se redondean a 9 decimales (un milivatio): quita los restos
# numéricos del optimizador (1e-12 MW en lugar de 0) sin cambiar el programa.
DECIMALES_DE_LAS_ORDENES = 9


class ErrorDeOptimizacion(Exception):
    """El optimizador no encontró un programa, o el que encontró no es válido.

    Nunca debería pasar: el reposo siempre es una solución. Si pasa, es un fallo
    del optimizador y tiene que verse, no liquidarse como un día a 0 €.
    """


def optimizar(dia: date, precios: Sequence[float], bateria: Bateria) -> Programa:
    """El programa de más beneficio para el día ``dia`` si los precios fueran ``precios``.

    Args:
        dia: el día que se programa; da el calendario.
        precios: un precio por periodo del calendario de ``dia``, en €/MWh. Para
            el oráculo, los reales; para otras estrategias, su previsión.
        bateria: la batería, con sus parámetros.

    Raises:
        ValueError: si no hay un precio por periodo, o alguno no es un número.
        ErrorDeOptimizacion: si el optimizador falla (ver la clase).
    """
    periodos = periodos_del_dia(dia)
    n = len(periodos)
    if len(precios) != n:
        raise ValueError(f"El {dia} tiene {n} periodos y hay {len(precios)} precios")
    if not all(math.isfinite(p) for p in precios):
        raise ValueError(f"Los precios del {dia} tienen valores que no son números")

    p = bateria.parametros
    eta = p.eficiencia_por_sentido
    horas = np.array([periodo.horas for periodo in periodos])
    precio = np.asarray(precios, dtype=float)

    # Las variables van en bloques de n: c (carga), d (descarga), e (energía), b (binaria).
    c, d, e, b = (np.arange(n) + k * n for k in range(4))

    # ``milp`` minimiza: el objetivo es el beneficio cambiado de signo.
    objetivo = np.zeros(4 * n)
    objetivo[c] = precio * horas
    objetivo[d] = -(precio - p.coste_degradacion_eur_mwh) * horas

    # Las restricciones, como filas de una matriz dispersa con sus límites.
    filas = 3 * n + 1
    matriz = lil_array((filas, 4 * n))
    minimo, maximo = np.full(filas, -np.inf), np.full(filas, np.inf)
    for t in range(n):
        # eₜ − eₜ₋₁ − η·Δt·cₜ + Δt/η·dₜ = 0, y para t = 0, eₜ₋₁ es el mínimo.
        matriz[t, e[t]] = 1.0
        matriz[t, c[t]] = -eta * horas[t]
        matriz[t, d[t]] = horas[t] / eta
        if t > 0:
            matriz[t, e[t - 1]] = -1.0
        minimo[t] = maximo[t] = p.energia_min if t == 0 else 0.0
        # dₜ − potencia·bₜ ≤ 0: solo descarga si bₜ = 1.
        matriz[n + t, d[t]] = 1.0
        matriz[n + t, b[t]] = -p.potencia_mw
        maximo[n + t] = 0.0
        # cₜ + potencia·bₜ ≤ potencia: solo carga si bₜ = 0.
        matriz[2 * n + t, c[t]] = 1.0
        matriz[2 * n + t, b[t]] = p.potencia_mw
        maximo[2 * n + t] = p.potencia_mw
        # Σ dₜ·Δt/η ≤ salida máxima: la última fila suma la de todos los periodos.
        matriz[3 * n, d[t]] = horas[t] / eta
    maximo[3 * n] = p.salida_max_dia

    inferior, superior = np.zeros(4 * n), np.ones(4 * n)
    superior[c] = superior[d] = p.potencia_mw
    inferior[e], superior[e] = p.energia_min, p.energia_max
    inferior[e[-1]] = superior[e[-1]] = p.energia_min  # acaba en el mínimo
    enteras = np.zeros(4 * n)
    enteras[b] = 1

    resultado = milp(
        objetivo,
        constraints=LinearConstraint(matriz.tocsr(), minimo, maximo),
        integrality=enteras,
        bounds=Bounds(inferior, superior),
        options={"mip_rel_gap": HOLGURA_DEL_OPTIMO},
    )
    if not resultado.success:
        raise ErrorDeOptimizacion(f"El optimizador no resolvió el {dia}: {resultado.message}")

    ordenes = np.round(resultado.x[d] - resultado.x[c], DECIMALES_DE_LAS_ORDENES) + 0.0
    programa = Programa(dia, ordenes.tolist())
    comprobacion = bateria.comprobar(programa)
    if not comprobacion.valido:
        raise ErrorDeOptimizacion(
            f"El optimizador dio un programa no válido para el {dia}: {comprobacion.motivo}"
        )
    return programa
