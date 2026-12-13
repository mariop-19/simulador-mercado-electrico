# ADR-0006 · La API lee por un puerto inyectado, no del sistema de ficheros

- **Fecha:** 2026-12-13
- **Estado:** aceptada
- **Fase del proyecto:** 3

## Contexto

Los tres endpoints de lectura de la fase 3 —`GET /precios`, `GET /resultados` y
`GET /resultados/{nombre}`— sirven datos que hoy están en el disco:

- Los precios, en `data/canonico/<fuente>/<serie>/<día>.parquet`, que lee `ingesta.Almacen`.
- Los backtests guardados, en `data/resultados/<ejecución>/`, que lista
  `backtest.metricas.ejecuciones`.

En la **fase 4** esos mismos datos pasan a DynamoDB (los precios) y a S3 (el bruto), y la
API pasa a ser una Lambda. Si los endpoints abren ficheros, la fase 4 obliga a reescribir
todos los endpoints; si no los abren, obliga a escribir una implementación nueva y a cambiar
una línea de configuración.

Otros hechos que condicionan la decisión:

- Las claves de DynamoDB todavía no están decididas (es uno de los ADR pendientes), así que
  no se puede diseñar contra ellas.
- FastAPI trae inyección de dependencias (`Depends`), de modo que «de dónde se lee» puede
  decidirse en un único sitio y no en cada endpoint.
- Los nombres de ejecución llegan desde fuera, en la URL. `metricas.ejecucion` ya los busca
  en la lista de lo guardado en vez de construir una ruta con ellos, precisamente para que un
  nombre no pueda señalar fuera de `data/resultados`.
- El volumen es pequeño: el histórico entero son 438 días, unos 42.000 periodos, y la ingesta
  escribe una vez al día.

## Decisión

Los endpoints no conocen rutas ni abren ficheros. Reciben por inyección **dos lectores**, con
la interfaz mínima que necesitan:

- **Precios:** los periodos de un rango de días de una fuente, serie y zona.
- **Resultados:** la lista de ejecuciones guardadas, y una por su nombre.

En la fase 3 la implementación es la que ya existe, la de disco (`Almacen` y el catálogo de
`metricas`). En la fase 4 se añade la de DynamoDB y se cambia dónde se construye el lector,
no los endpoints.

`GET /precios` exige un rango explícito y lo acota, porque pedir el histórico entero son
42.000 periodos en una respuesta.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Cada endpoint usa `Almacen` y `metricas` directamente | Menos código y una indirección menos que leer | La fase 4 toca todos los endpoints, y cada test de la API necesita ficheros de verdad en disco | El ahorro de hoy se paga entero en la fase 4, que es la fase que ya trae bastante trabajo propio |
| Un repositorio genérico, con filtros y paginación, desde ya | Valdría para cualquier backend | Se diseñaría contra unas claves de DynamoDB que aún no existen | Diseñar sobre lo que no se conoce: el puerto se queda en lo que los endpoints usan hoy |
| Una caché delante del lector | Respuestas más rápidas | No hay nada que cachear: pocos datos y una escritura al día | Complejidad sin un problema que resolver |
| Que la API lea de una copia propia de los datos | Aísla la API de la ingesta | Dos copias de la verdad y un sincronizador que mantener | El almacén ya es la copia única |

## Consecuencias

- La fase 4 cambia **la implementación, no el contrato**. Es el valor real de esta decisión y
  lo que se puede enseñar: los mismos endpoints sobre disco o sobre DynamoDB.
- Los tests de los endpoints pueden inyectar un lector de prueba y no tocar el disco, así que
  son rápidos y no dependen de que haya datos descargados. Hará falta además algún test de
  integración contra un almacén real en una carpeta temporal: el lector de prueba no prueba
  que el de disco funcione.
- Hay una indirección más entre el endpoint y el Parquet. Es el coste aceptado.
- El puerto se queda deliberadamente corto: solo lo que los endpoints usan. Cuando haga falta
  algo más (filtrar por zona, agregar por mes), se amplía, y mientras sea pequeño es barato
  implementarlo para otro backend.
- Los nombres de ejecución se siguen resolviendo contra la lista de lo guardado. Un lector
  nuevo tendrá que mantener esa garantía: construir una clave con un nombre que viene de la
  URL es, en cualquier backend, la forma de que te lean lo que no deben.
