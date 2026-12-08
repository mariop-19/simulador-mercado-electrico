# ADR-0001 · El simulador se mide por el % de captura frente a un oráculo con las mismas reglas

- **Fecha:** 2026-12-08
- **Estado:** aceptada
- **Fase del proyecto:** 0 (qué se construye y cómo se mide), aplicada desde la 2

## Contexto

El simulador pone a competir estrategias que deciden cada día, antes de las 12:00 de D-1,
cuándo cargar y descargar una batería virtual durante el día D. Hace falta una cifra que
diga si una estrategia es buena y que permita compararla con otras y consigo misma semana
a semana.

El beneficio en euros por sí solo no sirve: depende de lo volátil que haya sido el mercado.
Un mes con precios planos da poco beneficio a cualquier estrategia, y uno con precios
negativos al mediodía y picos por la tarde da mucho incluso a una mala. Hace falta una
referencia que se mueva con el mercado.

Esa referencia es el **oráculo**: una estrategia que conoce de antemano los precios reales
del día D y optimiza sobre ellos. Ninguna estrategia puede superarlo si juega con las mismas
reglas. Y como no hacer nada siempre está permitido y da 0 €, su beneficio nunca es
negativo.

## Decisión

La métrica principal es el **% de captura**, calculado como **cociente de sumas** sobre el
periodo evaluado:

```
% de captura = Σ beneficio de la estrategia / Σ beneficio del oráculo
```

El oráculo juega con **exactamente las mismas reglas** que las estrategias: la misma batería,
los mismos límites, la misma validación del programa ([ADR-0004](0004-modelo-de-bateria-y-programa.md))
y la misma liquidación. Solo cambia la información: el oráculo conoce los precios del día D.

Si el oráculo suma 0 € en el periodo, el % de captura no está definido y se muestra como «—».

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Beneficio en € | Es el resultado económico real | Depende de la volatilidad del periodo; no compara meses distintos | Se mantiene como métrica secundaria, no como la principal |
| Media de los % de captura diarios | Cada día pesa lo mismo | Un día plano, con un oráculo de pocos euros, da porcentajes enormes (o negativos) que dominan la media | Inestable justo en los días que menos importan |
| Mediana de los % diarios | Robusta frente a días extremos | Ignora cuánto dinero había en juego cada día | Una estrategia que falla los días buenos sale bien parada |
| Oráculo sin las restricciones de la batería | Más fácil de calcular | El techo deja de ser alcanzable y el % no se puede interpretar | El 100 % tiene que significar «lo mejor posible con esta batería» |

## Consecuencias

- El % de captura pondera cada día por el dinero que había en juego: fallar un día con mucha
  oportunidad cuesta más que fallar uno plano. Es lo que se quiere optimizar.
- Su máximo es el 100 %. Puede ser negativo si una estrategia pierde dinero.
- El oráculo pasa a ser una pieza de primera clase: si su optimización tiene un error, todas
  las cifras están mal. Necesita sus propios tests, entre ellos que nunca dé menos que cero y
  que ninguna otra estrategia lo supere en ningún día.
- Cualquier cambio en las reglas de la batería o de la liquidación cambia también el
  oráculo. Los resultados solo son comparables entre ejecuciones con las mismas reglas, así
  que el informe debe indicar con qué parámetros se ha calculado.
- Siguen como métricas secundarias: el beneficio diario y acumulado, el error de previsión
  (MAE), la peor racha y los ciclos equivalentes.
