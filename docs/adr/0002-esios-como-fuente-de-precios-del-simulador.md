# ADR-0002 · El simulador lee los precios de ESIOS, agrupados según el calendario del mercado; OMIE queda como referencia

- **Fecha:** 2026-12-08
- **Estado:** aceptada
- **Fase del proyecto:** 2

## Contexto

La fase 1 dejó el mismo precio (el marginal del mercado diario español) guardado por tres
caminos, todos con el mismo modelo canónico (serie `600`, zona `ES`):

| Fuente | Acceso | Días por petición | Qué más ofrece |
| --- | --- | --- | --- |
| ESIOS | API REST con token | 15 (con 31, la respuesta se desvía a S3) | Unos 2.000 indicadores, entre ellos las previsiones de demanda, eólica y solar; el precio de seis zonas |
| REData | API REST sin token | 31 | Widgets pensados para gráficos; solo España |
| OMIE | Ficheros de una web, sin API ni token | 1, más un listado de medio MB; zip anual hasta 2022 | Es quien calcula el precio; España y Portugal |

El simulador necesita una sola fuente de la que leer, porque mezclarlas haría que el
resultado de un día dependiera de qué fuente tenía ese día. Además, en la fase 5 esa fuente
se consultará cada día desde una Lambda, sin nadie mirando.

Los precios son los mismos por los tres caminos. El cruce de la fase 1
(`simulador-ingesta validar`) da el mismo resultado para todos los días comprobados: octubre
de 2026 entero, con el cambio de hora del día 25; los días que OMIE corrigió después de
publicarlos (30 de octubre y 27 de noviembre de 2025); y el 1 de junio y el 31 de diciembre
de 2024.

Lo que no siempre coincide es la forma. Comparando ESIOS con OMIE el 8 de diciembre de 2026:

| Días | ESIOS | OMIE (el mercado real) |
| --- | --- | --- |
| Hasta el 31 de diciembre de 2024 | 24 horas | 24 horas |
| Del 1 de enero al 30 de septiembre de 2025 | 96 cuartos de hora: **el precio de cada hora repetido cuatro veces** | 24 horas |
| Desde el 1 de octubre de 2025 | 96 cuartos de hora | 96 cuartos de hora |

Comprobado el 1 de enero, el 17 y el 19 de marzo y el 1 de junio de 2025: los cuatro cuartos
de cada hora de ESIOS son idénticos al precio horario de OMIE. REData se comporta igual.
Durante esos nueve meses el mercado diario era horario: no se podía ofertar por cuartos de
hora, aunque REE lo publique así.

## Decisión

El simulador lee los precios del **indicador 600 de ESIOS**, zona `ES`.

Al leerlos para el simulador, los precios se **agrupan en los periodos del mercado** según el
calendario de [ADR-0003](0003-foto-de-mercado-congelada-al-cierre.md): horas antes del 1 de
octubre de 2025 y cuartos de hora desde entonces. Si un periodo del mercado contiene varios
periodos de la fuente, todos tienen que tener el mismo precio, y ese es el precio del
periodo. Si no lo tienen, es un error y el día no se simula.

**OMIE queda como referencia para validar**: se sigue descargando y cruzando con ESIOS, pero
no alimenta el backtest.

La fuente es un parámetro del motor, con ESIOS por defecto, no un valor fijo en el código.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| OMIE | Es la fuente original; su granularidad es la del mercado; histórico desde 2018 sin token | No es una API: leer una web sin contrato, que puede cambiar sin aviso; una petición por día de histórico y un listado de medio MB cada día | Es la pieza más frágil del sistema, y la fuente del simulador tiene que funcionar sola cada día. Encaja mejor como referencia, que no se consulta a diario |
| REData | API sin token; 31 días por petición | El mismo problema de forma que ESIOS en 2025; solo España; no declara la unidad; no tiene las previsiones de la fase 6 | Ahorra el token, pero obligaría a un segundo cliente para las variables de la fase 6. Se mantiene como alternativa sin token |
| ESIOS sin agrupar, tal como viene | Sin código extra | En 2025 se simularía un mercado de cuartos de hora que no existía: las estrategias podrían cambiar de orden cada 15 minutos con precios repetidos | Daría resultados imposibles de conseguir en el mercado real |
| Simular solo desde octubre de 2025 | No hace falta agrupar nada | Renuncia al histórico anterior, y con él a probar estrategias en años con otros patrones de precio | El agrupado es poco código y deja abierta la puerta |
| La fuente que esté disponible cada día | Más tolerante a caídas | El resultado de un día dependería de qué fuente respondió | Rompe la reproducibilidad del backtest |

## Consecuencias

- Una sola API con contrato para el precio y, en la fase 6, para las previsiones de demanda y
  de renovables y los precios de las zonas vecinas: un cliente, un token y una forma de
  declarar cuándo está disponible cada dato en la foto.
- El histórico es barato: unas 25 peticiones por año.
- **El simulador depende del token de ESIOS.** Sin él no puede actualizar precios. Se
  acepta porque el token ya está gestionado (en `.env` ahora y en Parameter Store en la fase
  4), y REData sirve de sustituta sin token cambiando el parámetro de la fuente.
- ESIOS respondió una vez 403 en plena ráfaga de peticiones grandes. La ingesta de histórico
  tiene que ir despacio y reintentar; la diaria, de una petición, no se ve afectada.
- **Hay que escribir el agrupado por calendario.** Se hace sobre instantes en UTC: como los
  desfases peninsulares son horas enteras, las horas peninsulares empiezan en horas UTC
  exactas, y los días de cambio de hora (92 o 100 cuartos en 2025, que son 23 o 25 horas)
  no necesitan casos especiales. Hace falta un test con un día de 2025 que compruebe que
  sale igual que OMIE, y otro que falle si los cuatro cuartos de una hora no coinciden.
- **Queda pendiente** que `validar` use el mismo agrupado. Hoy marca como «difiere» los días
  de 2025 anteriores a octubre aunque los precios coinciden, porque compara la forma además
  del dato.
- El docstring de `ingesta/redata.py` dice que la serie 600 viene en cuartos de hora en 2025:
  habría que añadir que hasta octubre son horas repetidas. El de `ingesta/esios.py` debería
  decirlo también.
- Cambiar de fuente sigue siendo cambiar un parámetro, pero los resultados de backtests con
  fuentes distintas no se comparan sin volver a cruzarlas: el informe debe indicar de qué
  fuente salieron los precios.
