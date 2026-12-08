# ADR-0004 · Batería con eficiencia simétrica, días independientes que empiezan y acaban vacíos, y programas que se aceptan o se rechazan enteros

- **Fecha:** 2026-12-08
- **Estado:** aceptada
- **Fase del proyecto:** 2

## Contexto

El diseño fija los parámetros de partida de la batería virtual: 1 MW de potencia, 2 MWh de
capacidad, 88 % de eficiencia de ida y vuelta, estado de carga entre el 10 % y el 90 %, un
ciclo completo al día y coste de degradación de 0 €/MWh. Esos números no bastan para
programar: falta decidir dónde se pierde la energía, qué pasa con la carga de un día para
otro, qué es exactamente «un ciclo» y qué se hace con una orden imposible.

Son reglas de juego, no de realismo. Lo que importa es que sean simples, que se puedan
explicar en una frase, que sean iguales para todas las estrategias y para el oráculo
([ADR-0001](0001-medir-por-porcentaje-de-captura.md)) y que no dejen ningún atajo para ganar
dinero sin arbitrar.

## Decisión

**El programa.** Una orden por periodo del día D, según el calendario del mercado
([ADR-0003](0003-foto-de-mercado-congelada-al-cierre.md)): 96 cuartos de hora (92 o 100 en
cambio de hora) desde octubre de 2025, y 24 horas antes. Cada orden es la potencia en MW en
el punto de conexión: **positiva si descarga (vende) y negativa si carga (compra)**, con
|orden| ≤ 1 MW. Un solo valor con signo impide cargar y descargar a la vez.

**La eficiencia, simétrica.** Se pierde √0,88 ≈ 93,8 % al cargar y lo mismo al descargar.
Cargar 1 MWh desde la red sube el estado de carga 0,938 MWh, y entregar 1 MWh a la red lo
baja 1,066 MWh.

**Estado de carga** entre 0,2 y 1,8 MWh (10 % y 90 % de 2 MWh): 1,6 MWh útiles.

**Días independientes.** Cada día **empieza y acaba en el mínimo**, 0,2 MWh. Un programa que
termina el día con energía por encima del mínimo no es válido.

**Un ciclo al día**: la energía que sale de la batería en el día (lo que baja el estado de
carga) no puede pasar de 1,6 MWh. Con la eficiencia, eso son como mucho unos 1,50 MWh
vendidos y 1,71 MWh comprados al día.

**Validación: el programa entero o nada.** Si cualquier orden incumple una regla, el programa
se rechaza completo: ese día la batería no hace nada, se liquida a 0 € y queda anotada una
incidencia con el motivo. Hay una tolerancia numérica de 1 Wh (1e-6 MWh) para los errores de
redondeo.

**Liquidación**, con p el precio de cada periodo, x la orden y Δt la duración del periodo
(0,25 h o 1 h):

```
beneficio = Σ p · x · Δt  −  coste_degradación · Σ max(x, 0) · Δt
```

El coste de degradación se aplica a la energía vendida y empieza en 0 €/MWh.

**Configuración.** Todos estos números van en un fichero de configuración, con los valores
del diseño por defecto, y el informe de cada backtest los muestra.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Toda la pérdida al cargar (o toda al descargar) | Una sola cuenta | El estado de carga deja de representar la energía que se puede vender, y cambia qué programas caben | La simétrica es la convención habitual y no favorece a ningún momento del día |
| Arrastrar el estado de carga de un día al siguiente | Más realista; permite cargar de madrugada para el pico de la mañana siguiente | Los días dejan de ser independientes, el oráculo tendría que optimizar meses de golpe y repetir un día exige reconstruir todos los anteriores | Complica justo las piezas que más hay que poder probar |
| Empezar vacía sin exigir acabar vacía | Menos restricciones para las estrategias | Con precios negativos, cargar y dejar la energía al final del día cobra dinero gratis: al día siguiente la batería vuelve a estar vacía sin haber vendido | Es un atajo para ganar sin arbitrar |
| Empezar y acabar al 50 % | Permite vender en el pico de la mañana antes del valle solar | Añade un número arbitrario y una energía «prestada» que hay que devolver | Sin ventaja clara para las estrategias de la fase 2; se puede revisar con datos |
| Ciclo sobre la capacidad nominal (2 MWh) | Es el número de la ficha | Con 1,6 MWh útiles, nunca se llega a usar | El límite tiene que poder alcanzarse |
| Sin límite de ciclos | Más beneficio posible | Dos ciclos al día (valle de madrugada y valle solar) desgastan la batería al doble sin coste | Lo pide el diseño, y es lo que hace útil el coste de degradación más adelante |
| Recortar las órdenes imposibles | El día no se pierde entero | Esconde errores: una estrategia rota sigue sacando algo y nadie se entera | Un error visible vale más que unos euros salvados |
| Rechazar solo las órdenes imposibles | Intermedio | Quitar una orden cambia el estado de carga de todas las siguientes y puede romperlas | No tiene una definición limpia |

## Consecuencias

- Las estrategias parten siempre del mismo estado, así que un día se simula sin mirar los
  anteriores, el test de «repetir un día da lo mismo» es directo y los días se pueden
  simular en paralelo o en cualquier orden.
- Se pierde el arbitraje entre días (por ejemplo, cargar el domingo por la tarde para vender
  el lunes por la mañana) y cualquier estrategia tiene que vaciar la batería antes de medianoche.
  Es una limitación aceptada para la fase 2; revisarla sería un ADR nuevo.
- Un programa inválido cuesta el día entero. Las estrategias tienen que construir programas
  válidos a propósito, y la `Bateria` debe ofrecer una forma de comprobarlos antes de
  entregarlos.
- **El oráculo no puede ser un programa lineal sin más.** Si carga y descarga se modelan con
  dos variables, con precios negativos el óptimo hace las dos cosas a la vez para quemar
  energía en las pérdidas y cobrar por cargar más. Como el programa tiene un solo valor por
  periodo, eso no sería ejecutable. Hace falta una variable binaria por periodo que impida
  cargar y descargar a la vez: un problema lineal entero mixto (`scipy.optimize.milp`), de
  96 binarias, que se resuelve en milisegundos.
- La métrica de ciclos equivalentes sale directa: energía que sale de la batería entre 1,6 MWh.
- Cambiar cualquier parámetro cambia también el oráculo, así que los resultados solo se
  comparan entre ejecuciones con la misma configuración (ver ADR-0001).
