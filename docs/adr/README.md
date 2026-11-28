# Registro de decisiones de arquitectura (ADR)

Un ADR es una página por decisión: el contexto, las alternativas que se consideraron, lo
que se decidió y las consecuencias que se aceptan. Se escriben cuando se toma la decisión,
no después, y no se editan: si una decisión se revierte, se escribe un ADR nuevo que
sustituye al anterior.

Se numeran de forma consecutiva y no se reutilizan números. Usa
[`0000-plantilla.md`](0000-plantilla.md) como punto de partida.

| N.º | Decisión | Estado |
| --- | --- | --- |
| — | _(pendiente de escribir el primero)_ | — |

Decisiones que ya están sobre la mesa y merecen un ADR:

- Serverless frente a una máquina virtual encendida 24/7
- DynamoDB frente a Postgres
- Lambda Function URL frente a API Gateway
- Terraform frente a SAM o CDK
