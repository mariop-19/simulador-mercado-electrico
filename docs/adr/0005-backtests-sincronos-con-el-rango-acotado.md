# ADR-0005 · El `POST /backtests` corre el backtest durante la petición y acota el rango

- **Fecha:** 2026-12-13
- **Estado:** aceptada
- **Fase del proyecto:** 3

## Contexto

La fase 3 publica el simulador en una API propia, y uno de sus endpoints lanza backtests.
Un backtest no es una consulta: es un cálculo que puede durar. Hay que decidir si la
petición espera a que termine o si devuelve un resguardo y el trabajo sigue por detrás.

Hechos medidos y restricciones que aplican:

- Medido en este portátil, con las cuatro estrategias del catálogo y de punta a punta
  (arranque del proceso incluido): **un mes de 31 días, 3,4 s; un trimestre de 92 días, de los
  que 73 tienen precios descargados, 9,7 s; los 438 días del histórico entero, 27,1 s**. Son del orden de 0,06 a 0,1 s por día simulado, y el
  coste crece con los días: el oráculo y la persistencia resuelven un MILP por día cada uno.
- El histórico disponible empieza el 1 de octubre de 2025, el primer día del mercado
  cuartohorario, y crece un día cada día. Hoy son 438.
- El control de costes del proyecto fija **60 s de timeout** para cada Lambda. En la fase 5
  la API corre en Lambda, así que el peor caso de una petición tiene que caber ahí con
  margen.
- Un trabajo diferido necesita tres cosas que en la fase 3 no existen: dónde guardar su
  estado, quién lo ejecuta fuera de la petición y un endpoint para consultarlo. En la fase 5
  las tres llegan de serie (DynamoDB, Lambda disparada por el evento de datos listos y
  EventBridge).
- La API no es la única puerta de entrada: el comando `simulador-backtest` y el endpoint
  llaman al mismo caso de uso (`backtest.servicio.lanzar`), así que lo que no quepa en la
  API se sigue pudiendo lanzar desde el terminal.

## Decisión

`POST /backtests` **ejecuta el backtest durante la petición** y responde con la ejecución ya
guardada: su nombre, sus métricas y el enlace a `GET /resultados/{nombre}`. No hay estado de
trabajo, ni sondeo, ni identificador que guardar.

El rango va **acotado a 92 días por petición** —un trimestre—, con el límite en el fichero de
configuración y no escrito en el código del endpoint. Una petición más larga se rechaza con
`422` diciendo cuál es el límite y cuántos días se pidieron. El peor caso queda así en unos
10 s con las cuatro estrategias, bastante dentro de los 60 s.

Los backtests del histórico completo, los del informe, se siguen lanzando con la CLI, que no
tiene límite.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Diferido: `202` con un identificador y un endpoint de estado | La petición nunca se queda esperando; es lo que hará la fase 5 | Hay que inventar una tabla de trabajos, un ejecutor y un endpoint de estado, y montarlo en local sin cola ni programador | Es trabajo de la fase 5 hecho con las piezas equivocadas: se tiraría al llegar al cloud |
| Síncrono sin límite de rango | No hay que elegir un número ni justificarlo | Pedir el histórico entero cuelga la petición 27 s hoy y un poco más cada día; en Lambda, con 60 s, acabaría cortándose sin avisar | El límite es lo que hace que el endpoint pueda prometer algo |
| Sin `POST`: la API solo lee lo que lanzó la CLI | La API sería trivial y siempre rápida | No se puede probar una estrategia sin entrar en la máquina; el entregable de la fase lo incluye | La API dejaría de servir para lo que es |
| Devolver el progreso por streaming | Respuesta inmediata y progreso visible | Complica el contrato y el cliente | Demasiado para un cálculo que dura segundos |

## Consecuencias

- El endpoint puede prometer un tiempo máximo: **el contrato dice cuánto tarda como mucho**.
  Es un requisito no funcional medible, de los que la fase 4 pondrá por escrito.
- El cliente es simple: una petición, un resultado. No hay identificadores de trabajo que
  guardar ni estados intermedios que interpretar.
- El límite hay que documentarlo en la propia API (OpenAPI) y en el README, para que quede
  claro que el histórico completo es trabajo de la CLI.
- **La fase 5 cambia esto.** Cuando el simulador corra en Lambda disparado por el evento de
  datos listos, el camino normal será diferido y `POST /backtests` quedará para resimular
  rangos cortos. Revertir esta decisión es escribir un ADR que sustituya a este, no editar
  este.
- Si 92 días se quedan cortos, se sube el número en la configuración; si el cálculo se
  vuelve más caro (más estrategias, una batería con más restricciones), hay que volver a
  medir, porque el límite depende de lo medido y no al revés.
- El tiempo medido es el de este portátil. La fase 5 tendrá que repetir la medida sobre la
  Lambda, que no es la misma máquina.
