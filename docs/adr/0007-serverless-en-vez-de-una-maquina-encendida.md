# ADR-0007 · El simulador corre en AWS sin servidores propios: funciones que se ejecutan y se paran

- **Fecha:** 2026-12-29
- **Estado:** aceptada
- **Fase del proyecto:** 4

## Contexto

Hasta la fase 3 todo corre en un portátil: los precios de mañana solo llegan si alguien lanza
la ingesta. La fase 4 tiene que hacerlo sola, cada día, y la fase 5 añade el simulador y la API.

Hechos y restricciones que aplican:

- El techo de gasto del proyecto es de **1 € al mes**.
- El trabajo es mínimo y a ráfagas: pedir un día de precios y guardarlo. Con cuatro intentos
  diarios son unas 120 ejecuciones al mes.
- Lambda regala [1 millón de peticiones y 400.000 GB-s al mes](https://aws.amazon.com/free/serverless).
  Aunque las 120 ejecuciones agotaran los 60 s de tiempo máximo con 512 MB, serían 3.600 GB-s:
  menos del 1 %.
- Una máquina virtual cobra por estar encendida. Solo la
  [dirección IPv4 pública](https://aws.amazon.com/vpc/pricing/) son 0,005 $ por hora, **3,65 $
  al mes** sin contar la máquina: ya pasa del techo.
- Una sola persona mantiene el sistema, a ratos. Nadie va a instalar parches de seguridad.
- El peor caso de un `POST /backtests` son unos 10 s (ADR-0005), dentro del tiempo máximo de 60 s
  que el diseño fija para cada función.

## Decisión

Todo lo que se ejecuta en la nube lo hace en **AWS Lambda**, y solo mientras hay trabajo. La
ingesta la dispara **EventBridge Scheduler**, con el horario en hora de Madrid. No hay ninguna
máquina que encender, parchear ni vigilar.

La región es `eu-west-1` (Irlanda).

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Una máquina virtual pequeña con `cron` | Lo más parecido al portátil: el mismo código, el mismo disco y sin límites de tamaño ni de tiempo | Cobra las 24 horas por unos minutos de trabajo al día; hay que parchearla; si se cae, nadie lo nota | Pasa del techo de gasto solo con la dirección IP |
| Un `cron` de GitHub Actions que guarde los datos en el repositorio | Gratis y sin cuenta en la nube | El repositorio es público y el proyecto no publica copias en bruto de los datos; los horarios de Actions se pueden retrasar | No sirve para la API de la fase 5 ni enseña lo que esta fase quiere enseñar |
| Contenedores gestionados (Fargate, Cloud Run) | Sirve la imagen de la fase 3 tal cual | Fargate no tiene capa gratuita permanente; Cloud Run sí, pero es otro proveedor | Lambda cubre el caso con lo que ya está en el diseño |
| Seguir en el portátil con el programador de tareas de Windows | Nada que desplegar | Un día con el portátil apagado es un día sin precios a tiempo | Es justo lo que se quiere dejar atrás |

## Consecuencias

- El coste sigue al uso: si nadie usa el sistema, no cuesta nada.
- **Nada se guarda en la máquina.** Una función no conserva el disco entre ejecuciones, así que
  los datos tienen que vivir fuera: es lo que decide el [ADR-0008](0008-dynamodb-con-un-item-por-serie-y-dia.md).
- **Hay límites que en el portátil no existían**: tamaño del paquete
  ([ADR-0010](0010-la-ingesta-se-empaqueta-en-un-zip-sin-pandas.md)), memoria y tiempo máximo.
- Un fallo ya no se ve en un terminal. Por eso la fase 4 incluye alarmas, y no como extra: una
  para cuando la función falla y otra para cuando ni siquiera se ejecuta.
- El código queda atado a Lambda solo en el manejador, que traduce y llama a la misma función que
  la CLI. Volver a una máquina virtual sería ejecutar la CLI con `cron`.
- La cuenta de AWS se abre con el plan Free, que
  [dura 6 meses](https://aws.amazon.com/free/free-tier-faqs/); después AWS suspende la cuenta.
  Hay que pasarla a Paid antes, y los límites gratuitos de esta página se mantienen.
