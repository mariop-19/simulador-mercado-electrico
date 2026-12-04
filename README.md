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

## El activo simulado

| Parámetro | Valor inicial |
| --- | --- |
| Potencia | 1 MW |
| Capacidad | 2 MWh |
| Eficiencia ida y vuelta | 88 % |
| Estado de carga permitido | 10 % – 90 % |
| Límite de uso | 1 ciclo completo al día |

## Stack

Python 3.12 · httpx · pandas · pydantic · FastAPI · pytest · Docker
AWS serverless (Lambda, DynamoDB, S3, EventBridge Scheduler) · Terraform · GitHub Actions · Streamlit

## Fuentes de datos

| Fuente | Qué aporta | Acceso |
| --- | --- | --- |
| [REData (REE)](https://www.ree.es/es/apidatos) | Demanda, generación y precios de mercado | Sin token |
| [ESIOS (REE)](https://api.esios.ree.es/) | Indicador 600: precio spot diario | Token gratuito |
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
infra/terraform/  infraestructura como código
docs/adr/         registro de decisiones de arquitectura
tests/            pytest
```

## Puesta en marcha

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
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

Tener el mismo precio por los dos caminos es la forma más barata de comprobar
que la ingesta no se inventa nada: para el 3 de diciembre de 2026, los dos
Parquet traen los mismos 96 instantes, las mismas duraciones y los mismos 96
precios.

Los datos quedan en `DATA_DIR` (por defecto `./data`, fuera de Git):

```text
data/canonico/<fuente>/<serie>/<AAAA-MM-DD>.parquet     un fichero por día peninsular
data/bruto/redata/precios-mercados-tiempo-real/*.json   cada respuesta de la API, tal cual
data/bruto/esios/indicador-600/*.json
```

La ruta no lleva la zona, así que un día guardado es el de la zona que se
descargó: pedir otra zona en la misma carpeta avisa y no sobrescribe nada. Para
tener España y Portugal a la vez, usa una carpeta por zona.

Cada Parquet sigue el modelo canónico, con una fila por periodo. Los días que ya
están no se vuelven a pedir. Los que llegan incompletos (por ejemplo, mañana antes
de que REE lo publique) no se guardan y se piden en la siguiente ejecución. El
comando termina con código 1 si alguna petición falla.

## Documentación

- [Diseño del proyecto](docs/diseno-del-proyecto.md) — alcance, arquitectura, roadmap y control de costes
- [Decisiones de arquitectura (ADR)](docs/adr/)

## Atribución

Datos de precios y generación: Red Eléctrica de España (REData y ESIOS) y ENTSO-E
Transparency Platform. Datos meteorológicos: [Open-Meteo](https://open-meteo.com/) (CC BY 4.0).
El repositorio publica resultados y gráficos, no copias en bruto de los datos de origen.

## Licencia

[MIT](LICENSE)
