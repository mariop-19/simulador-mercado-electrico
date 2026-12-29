# ADR-0009 · La infraestructura va en Terraform, y los permisos no los puede cambiar el despliegue

- **Fecha:** 2026-12-29
- **Estado:** aceptada
- **Fase del proyecto:** 4

## Contexto

La fase 4 crea en AWS una tabla, un bucket, una función, horarios, alarmas y permisos. Hay que
decidir cómo se crean, quién puede cambiarlos y cómo entra GitHub en la cuenta para desplegar.

Hechos y restricciones que aplican:

- El repositorio es **público**, y los registros de GitHub Actions también.
- El diseño exige que no haya ninguna clave en el repositorio.
- GitHub puede identificarse ante AWS con **OIDC**: cada ejecución presenta una credencial firmada
  que dura minutos, y AWS decide qué rol le da según de qué repositorio y entorno viene.
- Los repositorios creados después del 15 de julio de 2026, como este,
  [usan un formato de identidad nuevo](https://docs.github.com/en/actions/reference/security/oidc),
  con los identificadores numéricos del dueño y del repositorio.
- Terraform apunta lo que ha creado en un fichero de **estado**, y ahí quedan **en claro** los
  valores de los secretos que gestione.
- Hay un problema de orden: el despliegue necesita un rol y un sitio para el estado, y esos no los
  puede crear el propio despliegue.

## Decisión

La infraestructura se describe en **Terraform**, en dos carpetas con estados separados:

| Carpeta | Qué crea | Quién la aplica |
| --- | --- | --- |
| `infra/terraform/arranque/` | El bucket del estado, el presupuesto, la confianza con GitHub y **todos los roles y permisos** | Una persona, a mano |
| `infra/terraform/ingesta/` | La tabla, el bucket de brutos, la función, los horarios y las alarmas | GitHub Actions, con aprobación |

GitHub entra con **OIDC** y dos roles: uno que solo lee, para calcular el plan, y otro que
despliega, que solo se concede al entorno protegido `aws`. Al fusionar en `main`, el flujo enseña
el plan, **espera la aprobación** y aplica.

El rol que despliega **no puede crear roles ni ampliar permisos**: solo asignar a la función el rol
que ya existe. Los secretos no pasan por Terraform; se guardan a mano en Parameter Store.

## Alternativas consideradas

| Alternativa | A favor | En contra | Por qué se descarta |
| --- | --- | --- | --- |
| Crear todo con clics en la consola | Lo más rápido la primera vez | No se revisa, no se repite y nadie recuerda qué se tocó | Es lo contrario de lo que la fase quiere enseñar |
| AWS SAM | Hecho para Lambda; menos líneas y pruebas en local | Solo AWS, y centrado en funciones | Terraform sirve para cualquier proveedor y es lo que más se pide |
| AWS CDK | Infraestructura en Python, como el resto | Genera CloudFormation por debajo: dos capas que entender cuando algo falla | Más difícil de leer para quien revisa |
| OpenTofu | Compatible con Terraform y con licencia libre | Menos documentación y ejemplos | Es una salida fácil si la licencia de Terraform llegara a molestar |
| Una sola carpeta que lo aplique todo desde GitHub | Un solo estado y nada que hacer a mano | El rol de despliegue tendría que poder crear permisos, y quien puede crear permisos puede darse todos | Un cambio colado en el repositorio daría el control de la cuenta |
| Claves de acceso guardadas como secretos de GitHub | Más fácil de configurar que OIDC | No caducan: si se filtran, valen hasta que alguien las anule | OIDC no deja nada que robar |
| Desplegar en cada fusión, sin aprobación | Más rápido | Un plan que borra una tabla se aplicaría sin que nadie lo mirase | Hay una persona y pocos despliegues: mirar es barato |

## Consecuencias

- La infraestructura se revisa en un PR como el código, se puede rehacer desde cero y se borra
  entera con `terraform destroy`.
- **Cada permiso nuevo es un paso a mano.** Si la fase 5 necesita otro rol, alguien tiene que
  aplicar `arranque` antes de desplegar. Es más lento a propósito.
- **No protege de todo.** Quien consiga que se apruebe un despliegue puede cambiar el código de la
  función, y la función lee el token de ESIOS y escribe en la tabla. Lo que no puede es salir de ahí.
- La identidad de GitHub se comprueba con el formato nuevo. Renombrar el repositorio o cambiar de
  entorno obliga a tocar la condición en `arranque`.
- El estado va en un bucket privado con versiones y con el
  [bloqueo nativo de S3](https://developer.hashicorp.com/terraform/language/backend/s3). El primer
  `apply` de `arranque` guarda el estado en local y después se mueve al bucket que acaba de crear.
- Como los registros son públicos, los datos personales van como secretos y marcados como
  sensibles, y el plan no se publica como fichero. El `apply` vuelve a calcularlo, así que entre la
  revisión y la aplicación no debe haber otro cambio en marcha.
