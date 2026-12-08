# ADR-0003 · Las estrategias solo ven una foto del mercado construida por el motor según la hora de cierre

- **Fecha:** 2026-12-08
- **Estado:** aceptada
- **Fase del proyecto:** 2

## Contexto

La regla de oro del simulador es que ninguna estrategia vea datos posteriores a la hora de
cierre: las 12:00 peninsulares de D-1, cuando se envían las ofertas del día D. Una estrategia
que mira el futuro aunque sea un periodo da resultados que no se pueden conseguir de verdad,
y el error no se ve en las cifras: solo parecen buenas.

Hechos que condicionan cómo se aplica la regla:

- Los precios del día X se casan el día X-1 a las 12:00 y se publican hacia las 13:00. A las
  12:00 de D-1 se conocen, por tanto, los precios hasta el día D-1 incluido, y no los de D.
- El almacén guarda los datos por día, pero **no guarda cuándo se publicó cada dato**. No se
  puede filtrar por hora de publicación.
- En la fase 6 entrarán datos con otros horarios de publicación, como las previsiones
  meteorológicas o la demanda prevista.
- El oráculo ([ADR-0001](0001-medir-por-porcentaje-de-captura.md)) tiene que ver los precios
  del día D a propósito.

## Decisión

El **motor** construye una `FotoMercado` para cada día D y es lo único que recibe una
estrategia. La estrategia no tiene acceso al almacén.

- La foto lleva la hora de cierre (12:00 de D-1), los precios de los días **hasta D-1
  incluido** y el calendario del día D: el inicio y la duración de cada periodo, pero no su
  precio.
- Qué entra en la foto se decide **por regla de disponibilidad de cada fuente**, no por hora
  de publicación. Para los precios del mercado diario, la regla es «el día X está disponible
  desde las 13:00 de X-1». Cada fuente nueva tendrá que declarar su propia regla.
- La foto es inmutable.
- El calendario del día D sale de las reglas del mercado, no de los datos: periodos de una
  hora antes del 1 de octubre de 2025 y de 15 minutos desde ese día, con 92 o 100 cuartos
  (o 23 o 25 horas) los días de cambio de hora.
- El oráculo cumple el mismo contrato `Estrategia` para pasar por la misma validación y
  liquidación, pero **recibe los precios reales al crearlo**, por fuera de la foto. Es la
  única excepción, y su nombre lo dice.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Dar a las estrategias el almacén con un filtro por fecha | Más flexible; cada estrategia lee lo que necesita | Basta un error en una consulta para mirar el futuro, y no hay forma de comprobarlo desde fuera | La regla de oro tiene que garantizarla el motor, no la disciplina de cada estrategia |
| Guardar la hora de publicación de cada dato y filtrar por ella | Exacto para cualquier fuente | Las fuentes no siempre la dan; habría que cambiar el modelo canónico y volver a descargar | Demasiado coste para lo que aporta con los precios, que tienen un horario fijo |
| Calendario del día D a partir de los datos de D | No hay que mantener una tabla de reglas | Es mirar el futuro (el número de periodos de D sale del fichero de D) y, con REData, daría cuartos de hora en 2025 ([ADR-0002](0002-esios-como-fuente-de-precios-del-simulador.md)) | El calendario se conoce de antemano: sale de las reglas |
| Oráculo fuera del contrato, como un cálculo aparte | Separación más pura | Tendría su propia validación y liquidación, y podría saltarse reglas sin que se note | El 100 % solo significa algo si el oráculo pasa por el mismo camino |

## Consecuencias

- La regla de oro se puede **probar**: un test construye la foto de cualquier día y comprueba
  que ningún instante es posterior al inicio del día D, y otro repite la simulación de un día
  y exige el mismo resultado.
- Las estrategias son funciones puras de la foto y la batería. Eso es lo que hace repetible
  el backtest.
- La estrategia de persistencia («mañana será como hoy») usa el último día completo de la
  foto, que es D-1. El 1 de octubre de 2025, D-1 es horario y D cuartohorario: tendrá que
  repetir cada hora en sus cuatro cuartos.
- Añadir una fuente en la fase 6 obliga a escribir su regla de disponibilidad. Si se olvida,
  la fuente no entra en la foto: el fallo es por defecto seguro.
- El oráculo es un punto débil consciente. Hay que excluirlo del test de «no mira el futuro»,
  y su nombre y su documentación tienen que dejar claro que hace trampa a propósito.
- La hora de cierre es un parámetro. Si el mercado la cambia, se cambia en un sitio.
