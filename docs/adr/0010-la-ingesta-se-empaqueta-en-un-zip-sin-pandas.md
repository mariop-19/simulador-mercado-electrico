# ADR-0010 · La ingesta se empaqueta en un zip, sin pandas ni pyarrow

- **Fecha:** 2026-12-29
- **Estado:** aceptada
- **Fase del proyecto:** 4

## Contexto

Lambda admite el código de dos formas: un zip, de
[250 MB descomprimido como máximo](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html),
o una imagen de contenedor de hasta 10 GB.

Medido el 29 de diciembre de 2026, instalando las dependencias para Linux x86-64 y Python 3.12:

| Dependencias | Tamaño |
| --- | ---: |
| Las que carga hoy la ingesta | **344 MB** |
| — de ellas, pyarrow | 187 MB |
| — pandas | 73 MB |
| — numpy | 67 MB |
| Sin esas tres, y con `boto3` para hablar con AWS | **41 MB** |

Las tres que sobran son el 95 % del tamaño, y la ingesta solo las usa para una cosa: construir la
tabla y escribir el Parquet en disco. En la nube no hay Parquet
([ADR-0008](0008-dynamodb-con-un-item-por-serie-y-dia.md)). Descargar, validar y normalizar se hace
con `httpx`, `pydantic` y la biblioteca estándar.

Además, la descarga recibe hoy el almacén de disco. Para que escriba en DynamoDB hay que separarla
de él en cualquier caso.

## Decisión

La Lambda de ingesta se despliega como un **zip** con lo que necesita y nada más.

Para que quepa, **pandas y pyarrow pasan a ser un detalle del almacén de disco**. La descarga
trabaja con puntos y escribe a través de un puerto, con dos implementaciones: la de disco, que hace
el Parquet, y la de la nube, que escribe en DynamoDB y S3. El dominio deja de importar pandas.

Un test comprueba que importar la descarga no carga pandas, y otro, que el paquete cabe con margen.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Una imagen de contenedor | No hay que tocar el código; caben 10 GB; reutiliza lo aprendido en la fase 3 | Hay que publicarla en un registro, limpiar las versiones viejas y [pagar el almacenamiento](https://aws.amazon.com/ecr/pricing/), aunque sean céntimos | Llevar 327 MB que no se usan para no tocar un código que hay que separar igualmente |
| El zip con pandas en una capa de Lambda | El código no cambia | Las capas cuentan para los mismos 250 MB | No cabe |
| Recortar pyarrow a mano | Mantiene pandas | Un paquete modificado que hay que rehacer con cada versión | Frágil a cambio de nada |
| Pedir los datos en la Lambda sin validarlos y normalizarlos después | Una función diminuta | Dos caminos distintos para el mismo dato | La Lambda y la CLI tienen que compartir código, no parecerse |

## Consecuencias

- La Lambda y la CLI ejecutan **la misma descarga**. Lo que se prueba en el portátil es lo que corre
  en la nube.
- El dominio queda más limpio: sus reglas dejan de depender de una librería de tablas.
- La función arranca con menos que cargar, y hay menos dependencias que vigilar.
- **Hay que mantener la separación.** Un `import pandas` descuidado en la descarga rompería el
  despliegue; por eso hay un test que lo impide.
- Las dependencias tienen que instalarse para Linux aunque se construya desde Windows, porque
  `pydantic` lleva código compilado.
- **No vale para el simulador.** Necesita SciPy, numpy y pandas, y no cabrá en un zip. La fase 5
  decidirá su empaquetado en otro ADR, y ahí la imagen de contenedor es la candidata natural.
