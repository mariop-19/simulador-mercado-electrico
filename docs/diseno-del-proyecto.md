# Simulador de Trading del Mercado Eléctrico — Diseño del proyecto

Nov 28, 2026 · @Mario

## Resumen

Vas a construir un simulador que cada día descarga los precios reales del mercado diario español, pone a competir estrategias de trading sobre una batería virtual y publica los resultados en tu propia API y en un panel. Todo corre en servicios gratuitos, con un techo de gasto de 1 €/mes vigilado por alertas.

**El resultado que optimizas:** el beneficio (€) de cada estrategia, comparado con el máximo teórico que habría ganado alguien que conociera los precios de antemano. Tu métrica principal es el **% de captura**: beneficio real / beneficio perfecto. Una estrategia ingenua capturará poco; tu trabajo es subirlo semana a semana.

**Qué aprendes y dónde:**

| Habilidad | Dónde la practicas en el proyecto |
| --- | --- |
| Consumir APIs REST (con y sin token) | Ingesta de REData, ESIOS, ENTSO-E y Open-Meteo |
| Integraciones y ETL | Normalizar formatos distintos (JSON, XML, CSV) a un único modelo de datos |
| Diseñar tu propia API | Exponer precios, estrategias y resultados con FastAPI y OpenAPI |
| Cloud serverless | Funciones programadas, almacenamiento, colas, secretos y logs |
| Infraestructura como código | Desplegar todo con Terraform, sin clics en la consola |
| CI/CD | Tests y despliegue automático con GitHub Actions |
| Observabilidad y FinOps | Logs, alarmas, presupuesto y alertas de coste |

El proyecto avanza en 7 fases. Las tres primeras corren en tu portátil; el cloud entra en la fase 4, cuando ya entiendes lo que despliegas.

## El mercado que simulas

Simulas el mercado diario ibérico (MIBEL), que gestiona OMIE dentro del acoplamiento europeo. Cada día, antes de las 12:00, los agentes envían ofertas para el día siguiente; el algoritmo casa oferta y demanda y fija un precio marginal por periodo que cobran o pagan todos los que casan.

Desde el [1 de octubre de 2025](https://modoenergy.com/research/es/spain-bess-market-sequence-omie-ree) el mercado diario tiene **96 periodos de 15 minutos** en lugar de 24 horas. El intradiario ya negociaba en cuartos de hora desde el [18 de marzo de 2025](https://www.cnmc.es/sites/default/files/6769030.pdf). Tus datos históricos anteriores a octubre de 2025 son horarios: el simulador tiene que saber tratar ambas granularidades.

Lo mínimo que necesitas para empezar:

- **Precio marginal (€/MWh):** el precio que sale de la casación en cada periodo. Es tu dato central.
- **Tomador de precio:** tu batería virtual es pequeña y no mueve el precio. Esta simplificación hace el simulador viable.
- **Diferencial intradía:** las horas solares suelen ser baratas (a veces negativas) y la tarde cara. Ese diferencial es lo que una batería arbitra: compra barato, vende caro.
- **Decidir a ciegas:** decides el programa del día D antes de conocer sus precios. La regla de oro del simulador es que ninguna estrategia vea datos posteriores a la hora de cierre.

## Fuentes de datos

Empiezas con las dos fuentes de Red Eléctrica y añades las otras cuando el sistema ya funciona. Cada una te enseña un tipo de integración distinto. **Pide hoy los tokens de ESIOS y ENTSO-E:** tardan días en llegar y no bloquean las primeras fases.

| Fuente | Qué te da | Acceso | Formato | Lo que te enseña | Fase |
| --- | --- | --- | --- | --- | --- |
| [REData (REE)](https://www.ree.es/es/apidatos) | Demanda, generación por tecnología, precios de mercado | Sin token, solo peticiones GET | JSON | REST básico, parámetros de fecha y agregación | 1 |
| [ESIOS (REE)](https://api.esios.ree.es/) | Más de 600 indicadores; el 600 es el precio spot diario | Token gratuito que se pide a REE | JSON | Autenticación por cabecera, secretos, zonas horarias | 1 |
| [ENTSO-E Transparency](https://transparencyplatform.zendesk.com/hc/en-us/articles/12845911031188) | Precios diarios de toda Europa, carga y generación | Token gratis: registro y email a transparency@entsoe.eu, respuesta en 3 días hábiles | XML (IEC 62325) | Parsear XML, códigos de zona, todo en UTC | 6 |
| [Open-Meteo](https://open-meteo.com/) | Previsión de viento, radiación solar y temperatura; histórico desde 1940 | Sin clave; gratis para uso no comercial hasta 10.000 llamadas/día, con atribución | JSON | Enriquecer datos y construir variables para prever precios | 6 |

OMIE publica también ficheros diarios con los precios marginales. Úsalos como fuente de verdad para validar que lo que descargas de REE cuadra.

**Modelo canónico de datos.** Todo lo que entra se convierte a una sola forma: una fila por fuente, serie, zona, inicio en UTC, duración, valor y unidad. Guarda en UTC y convierte a hora peninsular solo al mostrar. Ojo con los cambios de hora: esos días tienen 92 o 100 cuartos, no 96.

## Arquitectura

La arquitectura es una tubería serverless: un programador dispara la ingesta, la ingesta avisa al simulador y tu API sirve los resultados. Cada pieza hace una sola cosa, así que puedes cambiar una sin tocar las demás.

&#91;embedded content: arquitectura serverless · 4 fuentes, 3 Lambdas, 1 base de datos\]

La caja destacada es el corazón del proyecto, donde vive tu lógica de trading; todo lo demás es la fontanería que aprendes a montar.

- **Un módulo por fuente dentro de la ingesta.** En la fase 6 los separas con una cola SQS y una cola de errores, para que si ENTSO-E falla, REE siga entrando.
- **Copia en bruto en S3.** Si cambias la normalización, reprocesas el histórico sin volver a llamar a las APIs.
- **Claves de DynamoDB pensadas para tus consultas:** partición por serie (`PRECIO#esios#600#ES`) y ordenación por día, con todos los precios del día en un solo item ([ADR-0008](adr/0008-dynamodb-con-un-item-por-serie-y-dia.md)).
- **Function URL antes que API Gateway.** Es la forma más barata de publicar una Lambda; API Gateway llega en la fase 6, cuando quieras cuotas y claves por cliente.

## Stack y servicios gratuitos

Te recomiendo AWS en modo serverless: es el cloud más pedido en consultoría y todo lo que necesitas cabe en su capa Always Free, que no caduca. Región: eu-west-1 (Irlanda), que tiene todos los servicios y la mayoría de tutoriales.

**Ojo con el plan de la cuenta.** Las cuentas creadas desde el 15 de julio de 2025 eligen plan Free o Paid. El [plan Free](https://aws.amazon.com/about-aws/whats-new/2025/07/aws-free-tier-credits-month-free-plan) da hasta 200 $ en créditos y caduca a los 6 meses o al gastarlos. Los servicios Always Free siguen gratis [en ambos planes](https://aws.amazon.com/free/serverless), así que al pasar a Paid tu coste sigue en 0 si no sales de la tabla.

| Pieza | Servicio | Límite gratuito | Uso previsto | Coste |
| --- | --- | --- | --- | --- |
| Código y CI/CD | GitHub (repo público) + Actions | Runners estándar [gratis en repos públicos](https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions) | Tests y despliegue en cada push | 0 € |
| Programador | EventBridge Scheduler | [14 millones de invocaciones/mes](https://aws.amazon.com/eventbridge/pricing) | Unas 60 al mes | 0 € |
| Cómputo | Lambda | 1 millón de peticiones y 400.000 GB-s al mes | Menos de 1.000 peticiones al mes | 0 € |
| Base de datos | DynamoDB | 25 GB y 25 unidades de lectura y escritura | Menos de 100 MB al año | 0 € |
| Copia en bruto | S3 | Cubierto por los créditos; después, pago por GB | Pocos MB al mes | Céntimos al año (estimación) |
| Secretos | SSM Parameter Store | Parámetros estándar sin coste | 2 tokens | 0 € |
| Logs y alarmas | CloudWatch + SNS | 10 métricas y alarmas personalizadas; emails de aviso | Retención de logs de 7 días | 0 € |
| Tu API | Lambda Function URL | Sin coste aparte del de Lambda | Unas pocas llamadas al día | 0 € |
| Panel | [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app) | Gratis; la app se duerme tras 12 h sin visitas y cualquiera la despierta | 1 app pública | 0 € |
| Infraestructura como código | Terraform CLI | Gratis | Todo el despliegue | 0 € |

En local usarás Python 3.12 con httpx, pandas, pydantic, FastAPI y pytest, más Docker Desktop. Todo gratuito.

**Por qué no una máquina virtual:** un servidor encendido 24/7 consume créditos aunque no haga nada; Lambda solo cuenta cuando se ejecuta.

**Alternativas válidas.** Google Cloud tiene una capa gratuita permanente con [Cloud Run a 2 millones de peticiones/mes](https://cloud.google.com/free/?hl=fa). Si prefieres SQL a DynamoDB, [Supabase](https://supabase.com/kb/faqs/platform/database-only-cost) da un Postgres de 500 MB gratis; se pausa tras una semana sin actividad, pero tu ingesta diaria lo mantiene despierto.

## Roadmap por fases

Son 7 fases y unas 13 semanas hasta tener el simulador operando solo; no pasas a la siguiente hasta cruzar la puerta de la actual. Las cuatro primeras corren en tu portátil, para que al llegar al cloud solo tengas que aprender cloud.

&#91;embedded content: roadmap · 7 fases, 6 puertas\]

Las tareas de cada fase, para ir marcándolas. La fase 0 está en *Primeros pasos esta semana*, al final.

### Fase 1 · Datos en local

- [x] Cliente de REData que descarga precios de un rango de fechas y los guarda en Parquet
- [x] Cliente de ESIOS con el token en un fichero `.env` que nunca entra en Git
- [x] Normalizar ambas fuentes al modelo canónico, en UTC
- [x] Validar: 96 cuartos por día (92 o 100 en cambio de hora), sin huecos ni duplicados
- [x] Cruzar un mes de datos con los ficheros de OMIE

### Fase 2 · Simulador y backtest

- [x] Clase `Bateria` con sus límites y su estado de carga
- [x] Contrato `Estrategia` y las estrategias 0, 1 y 2
- [x] Motor de backtest que recorre días y congela la foto a las 12:00 de D-1
- [x] Liquidación, métricas e informe en un notebook
- [x] Tests con pytest, incluido el de repetir un día y obtener lo mismo

### Fase 3 · Tu propia API

- [x] Endpoints: `GET /precios`, `GET /estrategias`, `GET /resultados`, `POST /backtests`
- [x] Modelos pydantic y documentación OpenAPI automática
- [x] Dockerfile y ejecución en contenedor
- [x] GitHub Actions con tests y lint en cada push

### Fase 4 · Al cloud

- [ ] Cuenta AWS con las comprobaciones de coste hechas
- [ ] Terraform: tabla DynamoDB, bucket S3, parámetros y roles IAM mínimos
- [ ] Lambda de ingesta empaquetada y programada con Scheduler
- [ ] Despliegue desde GitHub Actions con OIDC
- [ ] Alarma si un día no llegan precios

### Fase 5 · Paper trading en vivo

- [ ] Lambda simulador disparada por el evento de datos listos
- [ ] API en Lambda con Function URL (FastAPI con el adaptador Mangum)
- [ ] Panel en Streamlit con beneficio acumulado y % de captura por estrategia
- [ ] Runbook y primer informe de costes

### Fase 6 · Integraciones y optimización

- [ ] ENTSO-E: parsear XML y comparar España con Francia y Portugal
- [ ] Open-Meteo: viento y radiación como variables de previsión
- [ ] Cola SQS con cola de errores entre ingesta y simulador
- [ ] Estrategias 3 y 4
- [ ] API Gateway con claves y cuotas; resumen diario por email o Telegram

## Reglas del simulador y métricas

Cada día, antes de las 12:00, cada estrategia entrega un programa de carga y descarga para mañana; cuando salen los precios reales, el simulador lo liquida. El mismo código corre en dos modos: backtest sobre histórico (fase 2) y en vivo cada día (fase 5).

### El activo: una batería virtual

Son valores de partida para jugar, no los de una batería real. Ponlos en un fichero de configuración y cámbialos cuando quieras.

| Parámetro | Valor inicial |
| --- | --- |
| Potencia | 1 MW |
| Capacidad | 2 MWh |
| Eficiencia ida y vuelta | 88 % |
| Estado de carga permitido | Entre 10 % y 90 % |
| Límite de uso | 1 ciclo completo al día |
| Coste de degradación | 0 €/MWh al principio; súbelo cuando afines |

### El ciclo diario

1. **D-1, antes de las 12:00:** el simulador congela una foto con todo lo publicado hasta esa hora.
2. **Decisión:** cada estrategia recibe la foto y devuelve 96 órdenes, los MW a cargar o descargar en cada cuarto de hora del día D.
3. **Validación:** se rechazan órdenes imposibles, como superar la potencia o vaciar una batería ya vacía.
4. **Precios reales:** tras la casación, la ingesta trae los precios del día D.
5. **Liquidación:** pagas la energía que cargas y cobras la que descargas, cuarto a cuarto.
6. **Clasificación:** se guardan resultados y se actualiza el ranking de estrategias.

El beneficio de un día, con p el precio (€/MWh), d la descarga y c la carga (MW) de cada cuarto de hora:

```latex
\text{Beneficio} = \sum_{t=1}^{96} p_t \,(d_t - c_t) \cdot 0{,}25\ \text{h}
```

### Todas las estrategias cumplen el mismo contrato

Diseñar el contrato antes que las implementaciones es la primera lección de arquitectura del proyecto. Añadir una estrategia nueva no debe tocar nada más.

```python
class Estrategia(Protocol):
    nombre: str
    def decidir(self, foto: FotoMercado, bateria: Bateria) -> Programa: ...
```

| N.º | Estrategia | Idea | Qué aprendes | Fase |
| --- | --- | --- | --- | --- |
| 0 | Oráculo | Optimiza con los precios reales: hace trampa a propósito | Tu techo, el 100 % de captura; programación lineal con SciPy | 2 |
| 1 | Horario fijo | Carga en el valle solar y descarga al anochecer | La línea base que hay que batir | 2 |
| 2 | Persistencia | Supone que mañana será como hoy y optimiza sobre eso | Tu primera previsión | 2 |
| 3 | Optimizador sobre previsión | Programación lineal con tu mejor previsión de precios | Optimización con restricciones | 6 |
| 4 | Previsión con ML | Modelo con meteorología, demanda prevista y calendario | Variables, validación temporal, riesgo de sobreajuste | 6 |

### Lo que mides

| Métrica | Qué te dice |
| --- | --- |
| % de captura | Beneficio / beneficio del oráculo en el mismo periodo. **Es la cifra que optimizas** |
| Beneficio diario y acumulado (€) | El resultado económico |
| Error de previsión (MAE, €/MWh) | Si fallas por prever mal o por decidir mal |
| Peor racha (€) | Cuánto puedes perder seguido: el riesgo |
| Ciclos equivalentes | Cuánto usas la batería |

Una prueba que nunca debe fallar: repetir la simulación de un día pasado da exactamente el mismo resultado. Si no, hay un dato que cambia o una estrategia que mira el futuro.

## Control de costes y riesgos

El coste se queda en 0 si haces estas comprobaciones el primer día en AWS, antes de desplegar nada. Son también buenas prácticas que te preguntarán en cualquier entrevista de arquitectura.

- [ ] MFA en el usuario raíz y un usuario aparte para el día a día; la raíz no se vuelve a usar
- [ ] Presupuesto en AWS Budgets de 1 $ con aviso por email al 50 % y al 100 %
- [ ] Alertas de uso de la capa gratuita activadas en las preferencias de facturación
- [ ] Ninguna clave en el repositorio: GitHub Actions entra en AWS con OIDC y los tokens viven en Parameter Store
- [ ] Retención de logs de CloudWatch a 7 días
- [ ] Cada Lambda con timeout de 60 s y como máximo 2 reintentos
- [ ] Si la API es pública: una clave sencilla en cabecera y una alarma si las invocaciones se disparan
- [ ] `terraform destroy` al acabar cualquier experimento que no vayas a mantener

| Riesgo | Cómo lo cubres |
| --- | --- |
| Una API cambia de formato o se cae | Validación de esquema con pydantic, reintentos con espera y alarma si falta un día de datos |
| Abusar de las APIs públicas | Una descarga al día, caché de lo ya descargado y nunca pedir todo el histórico en cada ejecución |
| Licencias de datos | Atribución a Open-Meteo (CC BY 4.0); publica resultados y gráficos, no copias en bruto de los datos |
| Estrategias que miran el futuro | Foto de datos congelada a la hora de cierre y un test que falla si una estrategia lee algo posterior |
| Abandonar a mitad | Cada fase cierra con un entregable que ya vale por sí solo en tu portfolio |

## Cómo te acerca a arquitecto de soluciones

El código te enseña; los documentos de arquitectura son lo que enseñas tú en una entrevista o a un cliente. Produce cada uno en la fase indicada y guárdalos en la carpeta `docs/` del repo. Es el mismo músculo de integración que usas en ArcherIRM, pero sin depender de un producto concreto.

| Artefacto | Qué demuestra | Fase |
| --- | --- | --- |
| ADR (registro de decisiones) | Que eliges con criterio: una página por decisión, con alternativas y consecuencias | Desde la 0 |
| Diagrama C4 de contexto y contenedores | Que explicas un sistema a distintos públicos | 2 y 4 |
| Especificación OpenAPI | Diseño de contratos entre sistemas | 3 |
| Requisitos no funcionales | Disponibilidad, latencia, seguridad y coste, cada uno con cómo lo cumples | 4 |
| Runbook | Operación: qué hacer si la ingesta falla a las 14:00 | 5 |
| Informe de costes | FinOps: coste estimado frente a real, mes a mes | 5 |
| Revisión Well-Architected | Tu sistema evaluado con los 6 pilares de AWS | 6 |

ADR pendiente: Function URL o API Gateway. Los de serverless, DynamoDB y Terraform ya están en [`adr/`](adr/README.md).

El proyecto cubre buena parte del temario de la certificación AWS Solutions Architect Associate. Plantéatela como hito al terminar la fase 5.

## Primeros pasos esta semana

Esta semana cierras la fase 0 y haces tu primera llamada a una API real. Nada de cloud todavía.

- [X] Pedir el token de ESIOS a REE (desde api.esios.ree.es o escribiendo a consultasios@ree.es)
- [ ] Registrarte en ENTSO-E Transparency y enviar el email con el asunto «RESTful API access»
- [X] Instalar Python 3.12, VS Code, Git y Docker Desktop
- [X] Crear el repo público en GitHub con un README que explique el objetivo y la métrica de éxito
- [x] Primera llamada a REData desde el terminal y, después, desde un script de Python
- [x] Escribir tu primer ADR: qué vas a construir y cómo medirás si funciona

Prueba esta llamada (sin token). Si la respuesta cambia de forma, la documentación de REData tiene la lista de widgets.

```bash
curl "https://apidatos.ree.es/es/datos/mercados/precios-mercados-tiempo-real?start_date=2026-11-27T00:00&end_date=2026-11-27T23:59&time_trunc=hour"
```

## Fuentes

- [REData API, documentación](https://www.ree.es/es/apidatos)
- [ESIOS API](https://api.esios.ree.es/)
- [ENTSO-E: cómo obtener el token](https://transparencyplatform.zendesk.com/hc/en-us/articles/12845911031188)
- [Open-Meteo](https://open-meteo.com/)
- [Modo Energy: secuencia de mercados para baterías en España](https://modoenergy.com/research/es/spain-bess-market-sequence-omie-ree)
- [CNMC: resolución sobre negociación cuartohoraria](https://www.cnmc.es/sites/default/files/6769030.pdf)
- [AWS: nuevo plan Free de julio de 2025](https://aws.amazon.com/about-aws/whats-new/2025/07/aws-free-tier-credits-month-free-plan)
- [AWS: servicios serverless Always Free](https://aws.amazon.com/free/serverless)
- [AWS: precios de EventBridge](https://aws.amazon.com/eventbridge/pricing)
- [GitHub: facturación de Actions](https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions)
- [Streamlit Community Cloud: límites](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app)
- [Google Cloud: capa gratuita](https://cloud.google.com/free/?hl=fa)
- [Supabase: coste de un proyecto solo base de datos](https://supabase.com/kb/faqs/platform/database-only-cost)
