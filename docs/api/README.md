# La API

Sirve los precios descargados, el catálogo de estrategias y los backtests guardados, y permite
lanzar uno nuevo. El contrato completo está en [`openapi.json`](openapi.json); con la API
levantada, se puede leer y probar en `/docs`. Cómo levantarla está en el
[README del proyecto](../../README.md#servir-la-api).

## Endpoints

| Endpoint | Qué hace |
| --- | --- |
| `GET /salud` | Dice que la API está viva y qué versión corre |
| `GET /precios?desde=…&hasta=…` | Los precios guardados de un rango de días, 31 como mucho |
| `GET /estrategias` | El catálogo de estrategias |
| `GET /resultados` | Los backtests guardados, del más reciente al más antiguo |
| `GET /resultados/{nombre}` | Un backtest: con qué reglas se calculó y las métricas de cada estrategia |
| `POST /backtests` | Lanza un backtest de 92 días como mucho y responde con su resultado |

Los topes están en la sección `[api]` de [`config/simulador.toml`](../../config/simulador.toml).

## Lanzar un backtest

```http
POST /backtests
Content-Type: application/json

{"inicio": "2026-10-01", "fin": "2026-10-31", "estrategias": ["oraculo", "persistencia"]}
```

La respuesta es un `201` con el resultado, y la cabecera `Location` dice dónde queda guardado.

- **Espera a que termine el cálculo**: unos segundos por mes simulado y unos 10 en el caso más
  pesado que se admite ([ADR-0005](../adr/0005-backtests-sincronos-con-el-rango-acotado.md)). Los
  backtests corren de uno en uno, así que con otro en marcha hay que sumar lo que le quede.
- **No descarga precios.** Los días que falten no se simulan y salen en
  `ejecucion.dias_sin_precios`: antes de comparar dos backtests, mira `dias_simulados`.
- **El histórico entero** se lanza con `simulador-backtest`, que no tiene tope.

## Las horas van en UTC

Los días que se piden son peninsulares, pero los instantes de la respuesta van en UTC, como en el
almacén. El 1 de septiembre empieza a las 00:00 en la península, que son las **22:00 UTC del 31 de
agosto**: por eso un mes de precios parece empezar el día anterior. En invierno la diferencia es
de una hora. Los días de cambio de hora traen 92 o 100 cuartos, no 96.

## Errores

Todos tienen el mismo cuerpo: un código estable para el cliente y una frase para quien lo lee.

```json
{"error": "rango_invalido", "detalle": "fin (2026-10-01) es anterior a inicio (2026-10-02)"}
```

| Estado | `error` | Qué ha pasado |
| --- | --- | --- |
| 404 | `no_encontrado` | No existe ese backtest o esa ruta |
| 405 | `metodo_no_permitido` | La ruta existe, pero no con ese método |
| 422 | `parametros_invalidos` | Falta un campo, sobra o no tiene el formato que toca |
| 422 | `rango_invalido` | El rango está al revés o pasa del tope |
| 422 | `peticion_invalida` | Una estrategia que no existe o demasiados días de historia |
| 422 | `sin_precios` | Ningún día del rango tiene precios; el detalle dice cómo descargarlos |
| 500 | `error_interno` | Ha fallado el servidor; el motivo está en su log |

## Si cambias un endpoint

`openapi.json` se genera, no se edita. Un test falla si no coincide con lo que sirve la API:

```powershell
.venv\Scripts\python.exe -m simulador.api.openapi
```
