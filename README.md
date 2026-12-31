# Simulador de Trading del Mercado Eléctrico

Simulador que cada día descarga los precios reales del mercado diario español (MIBEL),
pone a competir estrategias de trading sobre una batería virtual y publica los resultados
en una API propia y en un panel. Todo sobre servicios serverless gratuitos, con un techo
de gasto de 1 €/mes vigilado por alertas.

## La métrica de éxito

El resultado que se optimiza es el **% de captura**:

```
% de captura = beneficio de la estrategia / beneficio del oráculo
```

El oráculo es una estrategia que optimiza conociendo los precios reales de antemano: hace
trampa a propósito y marca el 100 %, el techo teórico. Una estrategia ingenua captura
poco; el objetivo del proyecto es subir ese porcentaje semana a semana.

Métricas secundarias: beneficio diario y acumulado (€), error de previsión (MAE, €/MWh),
peor racha (€) y ciclos equivalentes de batería.

## La regla de oro

Ninguna estrategia puede ver datos posteriores a la hora de cierre del mercado. Cada día,
antes de las 12:00, cada estrategia recibe una foto congelada de lo publicado hasta ese
momento y entrega 96 órdenes (los MW a cargar o descargar en cada cuarto de hora del día
siguiente). Cuando salen los precios reales, el simulador las liquida.

Prueba que nunca debe fallar: repetir la simulación de un día pasado da exactamente el
mismo resultado. Si no, hay un dato que cambia o una estrategia que mira el futuro.

## Estado: fase 3 terminada

El simulador funciona en local de punta a punta: descarga los precios, los valida contra
OMIE, simula las estrategias y sirve los resultados en una [API propia](docs/api/README.md), que
también corre en un contenedor. Resultado del backtest del 1 de octubre de 2025 (el primer día
del mercado cuartohorario) al 12 de diciembre de 2026, 438 días:

| Estrategia | Beneficio | % de captura | Error de previsión |
| --- | ---: | ---: | ---: |
| Oráculo (techo) | 78 084 € | 100,0 % | 0 €/MWh |
| Persistencia | 70 550 € | 90,4 % | 22,7 €/MWh |
| Horario fijo | 61 567 € | 78,8 % | — |

La persistencia captura el 96-99 % de abril a septiembre, cuando el valle solar se repite
cada día, y cae al 60 % en diciembre y enero, cuando manda el viento. El análisis completo,
con los gráficos, está en el [informe de la fase 2](notebooks/informe-fase-2.ipynb).

## El activo simulado

| Parámetro | Valor inicial |
| --- | --- |
| Potencia | 1 MW |
| Capacidad | 2 MWh |
| Eficiencia ida y vuelta | 88 % |
| Estado de carga permitido | 10 % – 90 % |
| Límite de uso | 1 ciclo completo al día |
| Coste de degradación | 0 €/MWh |

Los valores están en [config/simulador.toml](config/simulador.toml). Las reglas que los usan
(eficiencia simétrica, días que empiezan y acaban en el 10 %, programas que se aceptan o se
rechazan enteros) están en el [ADR-0004](docs/adr/0004-modelo-de-bateria-y-programa.md).
Dos backtests solo se comparan si usan la misma configuración.

## Stack

Python 3.12 · httpx · pandas · pydantic · SciPy · FastAPI · pytest · Docker
AWS serverless (Lambda, DynamoDB, S3, EventBridge Scheduler) · Terraform · GitHub Actions · Streamlit

## Fuentes de datos

| Fuente | Qué aporta | Acceso |
| --- | --- | --- |
| [REData (REE)](https://www.ree.es/es/apidatos) | Demanda, generación y precios de mercado | Sin token |
| [ESIOS (REE)](https://api.esios.ree.es/) | Indicador 600: precio spot diario | Token gratuito |
| [OMIE](https://www.omie.es/es/file-access-list?realdir=marginalpdbc) | Ficheros de precios marginales: la referencia para validar | Sin token (ficheros, no API) |
| [ENTSO-E Transparency](https://transparencyplatform.zendesk.com/hc/en-us/articles/12845911031188) | Precios diarios europeos (XML) | Token gratuito |
| [Open-Meteo](https://open-meteo.com/) | Viento, radiación y temperatura | Sin clave |

Todo lo que entra se normaliza a un modelo canónico (fuente, serie, zona, inicio en UTC,
duración, valor, unidad) y se almacena en UTC. Desde el 1 de octubre de 2025 el mercado
diario opera en 96 periodos de 15 minutos; los datos anteriores son horarios y los días de
cambio de hora tienen 92 o 100 cuartos.

## Estructura

```
src/simulador/
  ingesta/      un módulo por fuente de datos
  dominio/      Bateria, Estrategia, Programa, modelo canónico
  estrategias/  implementaciones del contrato Estrategia
  backtest/     motor de backtest y liquidación
  api/          FastAPI
  nube/         almacén en DynamoDB y S3, y la Lambda de ingesta
config/           reglas del simulador: los parámetros de la batería
infra/lambda/     cómo se construye el zip de la Lambda
infra/terraform/  infraestructura como código
docs/adr/         registro de decisiones de arquitectura
tests/            pytest
```

## Puesta en marcha

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev,api,nube]"
Copy-Item .env.example .env   # y rellena los tokens (ESIOS es opcional al principio)
pytest
```

## Descargar precios

Hay un subcomando por fuente. REData no necesita token:

```powershell
simulador-ingesta redata 2026-11-01 2026-11-27            # precio spot (serie 600)
simulador-ingesta redata 2026-11-27 --serie 600 --serie 1001   # spot y PVPC, una sola petición
simulador-ingesta redata 2026-11-27 --forzar              # vuelve a descargar aunque ya esté
```

ESIOS da los mismos precios por otro camino, y necesita `ESIOS_TOKEN` en `.env`:

```powershell
simulador-ingesta esios 2026-11-01 2026-11-27             # indicador 600, zona ES
simulador-ingesta esios 2026-11-27 --indicador 600 --indicador 1001   # una petición por indicador
simulador-ingesta esios 2026-11-27 --zona PT --data-dir ./data-pt     # el precio portugués
```

La diferencia entre las dos fuentes está en qué trae una petición: en REData,
varias series de una sola zona (el spot y el PVPC vienen juntos); en ESIOS, un
indicador con todas sus zonas. El indicador 600 publica seis —España, Portugal,
Francia, Alemania, Bélgica y Países Bajos— en la misma respuesta, así que pedir
dos indicadores cuesta dos peticiones, pero un bruto guardado sirve para
cualquiera de las seis.

OMIE, el operador del mercado, es quien calcula el precio que REE republica. No
tiene API: publica un fichero de texto por día, sin instantes, solo con números
de periodo. El cliente pide primero el listado de la web para saber cómo se
llama cada fichero (el nombre lleva una versión que cambia cuando OMIE corrige
un día) y luego descarga los que faltan. Hasta 2022 los días van en un zip anual:

```powershell
simulador-ingesta omie 2026-10-01 2026-10-31              # precio español
simulador-ingesta omie 2026-12-03 --zona PT --data-dir ./data-pt   # el portugués
```

## Validar contra OMIE

Tener el mismo precio por tres caminos es la forma más barata de comprobar que
la ingesta no se inventa nada. `validar` no descarga nada: cruza, día a día, lo
ya guardado de REData y ESIOS con lo de OMIE. Compara sobre los periodos del
mercado, igual que los lee el simulador: para que un día cuadre, cada periodo
tiene que tener el mismo precio, con una tolerancia de medio céntimo:

```powershell
simulador-ingesta validar 2026-10-01 2026-10-31
simulador-ingesta validar 2026-10-01 2026-10-31 --fuente esios --tolerancia 0
```

```text
Cruce con omie del 2026-10-01 al 2026-10-31, serie 600, zona ES (tolerancia 0.005 EUR/MWh)
  redata: 31 cuadra, 0 difiere, 0 sin datos, 0 inválido
  esios:  31 cuadra, 0 difiere, 0 sin datos, 0 inválido
  todo cuadra
```

Ese es el resultado real de octubre de 2026, con el cambio de hora del día 25
(100 cuartos) incluido. Si algo no cuadra, el informe lista cada periodo
distinto en hora peninsular con los dos precios, y el comando termina con
código 1. Un día que falta en alguna fuente cuenta como no validado.

De enero a septiembre de 2025, REData y ESIOS dan cada hora repetida en cuatro
cuartos, aunque el mercado casaba por horas. El cruce los agrupa en su hora,
comprueba que los cuatro son iguales y lo indica en el resumen:

```text
  esios:  30 cuadra, 0 difiere, 0 sin datos, 0 inválido (30 agrupados en horas del mercado)
```

El porqué está en el [ADR-0002](docs/adr/0002-esios-como-fuente-de-precios-del-simulador.md).

Los datos quedan en `DATA_DIR` (por defecto `./data`, fuera de Git):

```text
data/canonico/<fuente>/<serie>/<AAAA-MM-DD>.parquet     un fichero por día peninsular
data/bruto/redata/precios-mercados-tiempo-real/*.json   cada respuesta de la API, tal cual
data/bruto/esios/indicador-600/*.json
data/bruto/omie/marginalpdbc/*.1                         el fichero de OMIE; la extensión es su versión
```

La ruta no lleva la zona, así que un día guardado es el de la zona que se
descargó: pedir otra zona en la misma carpeta avisa y no sobrescribe nada. Para
tener España y Portugal a la vez, usa una carpeta por zona.

Cada Parquet sigue el modelo canónico, con una fila por periodo. Los días que ya
están no se vuelven a pedir. Los que llegan incompletos (por ejemplo, mañana antes
de que REE lo publique) no se guardan y se piden en la siguiente ejecución. El
comando termina con código 1 si alguna petición falla.

## Simular las estrategias

`simulador-backtest` recorre los días de un rango con los precios ya guardados
(ESIOS por defecto, [ADR-0002](docs/adr/0002-esios-como-fuente-de-precios-del-simulador.md)).
Cada día construye la foto de las 12:00 del día anterior, pide su programa a cada
estrategia y lo liquida con los precios reales:

```powershell
simulador-backtest 2026-10-01 2026-10-31
simulador-backtest 2026-10-01 2026-10-31 --estrategia oraculo --estrategia persistencia
simulador-backtest 2026-10-01 2026-10-31 --config config/otra-bateria.toml --fuente omie
```

```text
Backtest del 2026-10-01 al 2026-10-31 · esios 600 ES · 31 días simulados

estrategia      beneficio   captura   MAE €/MWh   peor racha   ciclos   días en pérdidas   incidencias
oraculo        8 977,88 €   100,0 %        0,00       0,00 €     31,0                  0             0
persistencia   8 271,67 €    92,1 %       38,08       0,00 €     31,0                  0             0
horario_fijo   7 626,87 €    85,0 %           —       0,00 €     31,0                  0             0
reposo             0,00 €     0,0 %           —       0,00 €      0,0                  0             0

Resultados en data/resultados/20261213T105253Z_2026-10-01_2026-10-31
```

Ese es el resultado real de octubre de 2026. Las estrategias:

| Estrategia | Qué hace |
| --- | --- |
| `oraculo` | Optimiza con los precios reales del día: hace trampa a propósito y marca el 100 % |
| `persistencia` | Supone que mañana tendrá los precios de hoy y optimiza sobre eso |
| `horario_fijo` | Carga de 11 a 15 y descarga de 19 a 23, sin mirar precios |
| `reposo` | No hace nada: el suelo, 0 € |

Un día sin precios no cuenta para ninguna estrategia; el resumen lo lista con el
comando para descargarlo. Si una estrategia falla, ese día se liquida a 0 € con
una incidencia y las demás siguen. Cada ejecución se guarda en su propia carpeta,
sin pisar las anteriores:

```text
data/resultados/<ejecutado>_<inicio>_<fin>/
  dias.parquet       una fila por estrategia y día: beneficio, incidencia, energía, error de previsión
  periodos.parquet   una fila por estrategia, día y periodo: precio, orden, previsión, beneficio
  ejecucion.json     rango, fuente, parámetros de la batería y commit del código
```

El resumen también da el error de previsión (MAE), la peor racha (la mayor caída del
beneficio acumulado), los ciclos equivalentes y los días con pérdidas. Las calcula
`simulador.backtest.metricas`, que también usa el informe. Para abrirlo:

```powershell
pip install -e ".[notebook]"
jupyter lab notebooks/informe-fase-2.ipynb
```

## Servir la API

Con el entorno de la puesta en marcha:

```powershell
uvicorn simulador.api.app:crear_app --factory --reload
```

O en un contenedor, sin instalar Python:

```powershell
docker build --build-arg COMMIT=$(git describe --always --dirty) -t simulador-api .
docker run --rm -p 8000:8000 -v ${PWD}/data:/data simulador-api
```

En <http://localhost:8000/docs> se puede probar cada endpoint. Por ejemplo, para lanzar un
backtest desde PowerShell:

```powershell
$peticion = '{"inicio": "2026-10-01", "fin": "2026-10-31"}'
Invoke-RestMethod http://localhost:8000/backtests -Method Post -ContentType application/json -Body $peticion
```

La imagen lleva el código y `config/`, pero no los datos: lee los precios de la carpeta montada en
`/data` y guarda ahí los resultados. `COMMIT` es opcional y queda apuntado en cada backtest, para
saber con qué código se calculó. En Linux, si la carpeta no es del usuario 1000, añade
`--user $(id -u)` para que pueda escribir en ella.

La API no tiene autenticación: es para usarla en local, no para exponerla a internet. Los
endpoints, los topes y los errores están en [docs/api](docs/api/README.md).

## La ingesta en AWS

En construcción: el código está y se prueba con un AWS simulado, pero aún no hay nada desplegado.

La Lambda ejecuta la misma descarga que `simulador-ingesta esios`, varias veces al día. Pide solo lo
que falte entre hace una semana y mañana, y guarda los precios en DynamoDB y las respuestas en bruto
en S3 ([ADR-0008](docs/adr/0008-dynamodb-con-un-item-por-serie-y-dia.md)). Solo avisa si en el último
intento del día sigue faltando algo.

```powershell
python infra/lambda/empaquetar.py     # construye build/ingesta.zip, para Linux
python -m simulador.nube subir        # lleva a AWS lo ya descargado, sin sobrescribir nada
python -m simulador.nube comparar     # comprueba que está igual, precio a precio
```

Los dos últimos necesitan `TABLA_PRECIOS` y `BUCKET_BRUTOS` en `.env`, y una sesión de `aws login`.

## Documentación

- [La API](docs/api/README.md) — endpoints, topes, errores y especificación OpenAPI
- [Diseño del proyecto](docs/diseno-del-proyecto.md) — alcance, arquitectura, roadmap y control de costes
- [Decisiones de arquitectura (ADR)](docs/adr/)
- [Arquitectura: diagramas C4 de contexto y contenedores](docs/arquitectura.md)
- [Informe de la fase 2](notebooks/informe-fase-2.ipynb) — métricas y gráficos del backtest

## Atribución

Datos de precios y generación: Red Eléctrica de España (REData y ESIOS), OMIE y ENTSO-E
Transparency Platform. Datos meteorológicos: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
El repositorio publica resultados y gráficos, no copias en bruto de los datos de origen.

## Licencia

[MIT](LICENSE)
