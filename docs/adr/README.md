# Registro de decisiones de arquitectura (ADR)

Un ADR es una página por decisión: el contexto, las alternativas que se consideraron, lo
que se decidió y las consecuencias que se aceptan. Se escriben cuando se toma la decisión,
no después, y no se editan: si una decisión se revierte, se escribe un ADR nuevo que
sustituye al anterior.

Se numeran de forma consecutiva y no se reutilizan números. Usa
[`0000-plantilla.md`](0000-plantilla.md) como punto de partida.

| N.º | Decisión | Estado |
| --- | --- | --- |
| [0001](0001-medir-por-porcentaje-de-captura.md) | El simulador se mide por el % de captura frente a un oráculo con las mismas reglas | aceptada |
| [0002](0002-esios-como-fuente-de-precios-del-simulador.md) | El simulador lee los precios de ESIOS, agrupados según el calendario del mercado; OMIE queda como referencia | aceptada |
| [0003](0003-foto-de-mercado-congelada-al-cierre.md) | Las estrategias solo ven una foto del mercado construida por el motor según la hora de cierre | aceptada |
| [0004](0004-modelo-de-bateria-y-programa.md) | Batería con eficiencia simétrica, días independientes que empiezan y acaban vacíos, y programas que se aceptan o se rechazan enteros | aceptada |
| [0005](0005-backtests-sincronos-con-el-rango-acotado.md) | El `POST /backtests` corre el backtest durante la petición y acota el rango a un trimestre | aceptada |
| [0006](0006-la-api-lee-por-un-puerto-no-del-disco.md) | La API lee por un puerto inyectado, no del sistema de ficheros, para que la fase 4 cambie la implementación y no los endpoints | aceptada |

Decisiones que ya están sobre la mesa y merecen un ADR:

- Serverless frente a una máquina virtual encendida 24/7
- DynamoDB frente a Postgres
- Lambda Function URL frente a API Gateway
- Terraform frente a SAM o CDK
