# ADR-0008 · Los precios se guardan en DynamoDB, con un item por serie y día

- **Fecha:** 2026-12-29
- **Estado:** aceptada
- **Fase del proyecto:** 4

## Contexto

Con funciones que no conservan el disco ([ADR-0007](0007-serverless-en-vez-de-una-maquina-encendida.md)),
los precios necesitan un sitio en la nube. Hoy son un Parquet por fuente, serie y día.

Las consultas que existen son pocas y siempre iguales:

- La ingesta pregunta qué días faltan en un rango y guarda un día.
- El simulador lee un día entero.
- `GET /precios` lee un rango de días de una fuente, serie y zona, de 31 como mucho.

Ninguna pide un cuarto de hora suelto, ni cruza series entre sí.

El dominio pone una condición: **un día está entero o no está**. La ingesta no guarda días
incompletos, porque un día a medias daría un backtest falso.

El diseño inicial proponía un item por cuarto de hora: partición por serie y día, ordenación por
cuarto. Se ha calculado el tamaño de las dos formas con los 452 días de ESIOS guardados (43.396
periodos; días de 92, 96 y 100):

| | Un item por cuarto | Un item por día |
| --- | ---: | ---: |
| Tamaño medio de lo que se guarda por día | 11,5 KB | 0,5 KB |
| Unidades de escritura por día | 96 | 1 |
| Unidades de escritura del histórico | 43.396 | 452 |
| Tamaño del histórico | 5,1 MB | 0,2 MB |
| Consultas para leer un mes | 31 | 1 |

La capa gratuita son [25 GB y 25 unidades de lectura y de escritura](https://aws.amazon.com/dynamodb/pricing/)
por segundo.

## Decisión

Los precios van a una tabla de **DynamoDB** con **un item por serie y día**:

| Atributo | Ejemplo | Qué es |
| --- | --- | --- |
| `serie` (partición) | `PRECIO#esios#600#ES` | Fuente, serie y zona |
| `dia` (ordenación) | `2026-11-28` | El día peninsular |
| `inicio` | `2026-11-27T23:00:00Z` | El primer instante, en UTC |
| `duracion_min` | `15` | Lo que dura cada periodo |
| `valores` | `[98.5, 97.2, …]` | Un precio por periodo, en orden |
| `unidad` | `EUR/MWh` | La unidad de los valores |
| `descargado` | `2026-11-27T12:30:04Z` | Cuándo se descargó |

Las respuestas en bruto van a **S3**, tal como llegan, igual que hoy en `data/bruto`.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Un item por cuarto de hora, como decía el diseño | Se puede leer o corregir un cuarto suelto | 96 veces más escrituras; un mes son 31 consultas; escribir un día son varias peticiones, y si se corta a la mitad queda incompleto | Paga por una consulta que nadie hace y rompe la regla del día entero |
| Un item por día, con la partición en el día (`PRECIO#ES#2026-11-28`) | Una escritura por día | Leer un mes siguen siendo 31 lecturas, porque una consulta no cruza particiones | Con la serie en la partición, el rango es una sola consulta |
| Postgres gestionado (RDS, Supabase) | SQL, y cualquier consulta futura | RDS cobra por hora; el plan gratis de Supabase [se pausa tras una semana sin actividad](https://supabase.com/kb/faqs/platform/database-only-cost), y es otro proveedor y otra credencial | No hay ninguna consulta que necesite SQL |
| Los mismos Parquet en S3 | El formato actual, casi sin cambios | La Lambda necesitaría pyarrow, que no cabe ([ADR-0010](0010-la-ingesta-se-empaqueta-en-un-zip-sin-pandas.md)); saber qué días faltan es listar ficheros | El tamaño decide |

## Consecuencias

- **La base de datos garantiza la regla del dominio**: escribir un item es todo o nada, así que un
  día no puede quedar a medias.
- La zona forma parte de la clave. España y Portugal pueden convivir en la tabla, cosa que en el
  disco obliga a usar dos carpetas.
- Los números de DynamoDB son decimales y el simulador usa `float`. Se guardan como
  `Decimal(repr(x))`. Comprobado con los 43.396 precios: **vuelven todos idénticos**. Es
  imprescindible para que repetir un día dé el mismo resultado.
- El item supone que todos los periodos del día duran lo mismo y van seguidos. Se cumple en los
  452 días; si uno no lo cumpliera, no se guarda y es un error.
- Corregir un precio obliga a reescribir el día entero. Es lo que ya hace la ingesta.
- Un item admite [400 KB](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Constraints.html)
  y el mayor ocupa 0,6 KB: sobra sitio aunque el mercado pase a periodos más cortos.
- **Las consultas nuevas cuestan más que en SQL.** «La media de todos los lunes» exige leer el rango
  y calcular en Python. Con 0,2 MB de histórico no es un problema.
- Cambiar de base de datos es escribir otra implementación del puerto (ADR-0006) y volver a cargar
  el histórico, que sigue entero en disco y en bruto.
