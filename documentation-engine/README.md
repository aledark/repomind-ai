# RepoMind Documentation Engine

Mantiene automáticamente los archivos `README.md` de la raíz de los repositorios
de GitHub configurados explícitamente mediante Amazon Bedrock. El mismo Markdown
se replica en S3 privado, con puntos de control de sincronización en DynamoDB.

**Estado:** desplegado en `us-east-1` con el programador deshabilitado. Se validaron
en el entorno real la generación inicial del README, la igualdad del contenido en
GitHub/S3, el estado en DynamoDB y una repetición sin cambios para ambos repositorios
configurados. Un cambio de código del usuario en `order-service` también actualizó
su README, seguido de una repetición exitosa sin cambios.
Este proyecto implementa Documentation Engine; los servicios de ejemplo de pagos
y pedidos son entradas para la documentación y nunca se ejecutan aquí.
La configuración desplegada ahora apunta a un bucket existente administrado
externamente. La publicación del README en este nuevo destino queda pendiente de
un cambio relevante en el repositorio y una posterior invocación de Lambda.

## Arquitectura

```mermaid
flowchart LR
    Schedule[EventBridge Scheduler] --> Processor[Lambda Documentation Engine]
    Manual[Invocación manual] --> Processor
    Secret[Secrets Manager] -->|GitHub PAT| Processor
    Processor <-->|Commits y README| GitHub[GitHub REST API]
    Processor <-->|Contexto acotado y Markdown| Bedrock[Bedrock Converse]
    Processor <-->|Estado de sincronización| State[DynamoDB]
    Processor -->|README.md| Bucket[S3 privado con versionamiento]
    Processor --> Logs[CloudWatch Logs]
    Bucket -->|Eventos de objetos| Events[Bus predeterminado de EventBridge]
```

Una Lambda con Python 3.12 procesa los repositorios secuencialmente: 512 MB, tiempo
de espera de 300 segundos, concurrencia no reservada de la cuenta, sin VPC y
retención de logs de siete días. DynamoDB utiliza facturación bajo demanda. El
bucket S3 y el secreto de GitHub se importan; el stack no los crea. El propietario
del bucket administra SSE-S3, el versionamiento, el bloqueo de acceso público,
el acceso exclusivo por HTTPS y las notificaciones de EventBridge.

## Requisitos previos

- Python 3.12, Node.js 22 y AWS CDK CLI >= 2.1149.0.
- Para el despliegue y la demostración: AWS CLI v2 y un perfil de AWS autenticado
  con permisos para desplegar el stack CDK, pasar sus roles e inspeccionar e invocar
  sus recursos.
- Acceso al modelo de Bedrock Converse configurado en la región seleccionada.
- Un bucket S3 existente en la misma cuenta y región, configurado con SSE-S3,
  versionamiento, bloqueo de acceso público, acceso exclusivo por HTTPS y eventos
  de EventBridge. Este stack referencia el bucket sin cambiar su configuración ni
  su política.
- Una organización de GitHub y una lista explícita de repositorios. El PAT de
  permisos detallados debe cubrir esos repositorios con lectura/escritura en
  Contents y solo lectura en Metadata; las reglas de rama deben permitir la
  actualización del README.
- Crear manualmente el secreto `repomind/github` en Secrets Manager, en la región
  seleccionada, como JSON con la clave `GITHUB_TOKEN`. Introducir su valor
  directamente en Secrets Manager, nunca en este repositorio, comandos, logs ni
  variables de entorno.

El acceso de despliegue no concede automáticamente permisos de invocación manual
ni de inspección. El operador necesita `lambda:InvokeFunction` sobre la función
desplegada y permisos de lectura para los recursos inspeccionados durante la
demostración.

## Configuración local

Ejecutar desde la raíz del proyecto. Los siguientes comandos usan PowerShell y
CDK CLI 2.1150.0. Las versiones de las dependencias están fijadas en
`requirements.txt`: AWS CDK v2/constructs para la infraestructura y Boto3 para las
API de AWS. Las peticiones HTTP a GitHub y las pruebas usan la biblioteca estándar
de Python.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$documentationBucket = "YOUR_DOCUMENTATION_BUCKET" # Sustituir localmente por el bucket existente.
npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet -c "documentation_bucket_name=$documentationBucket"
```

Un CLI `cdk` compatible instalado puede sustituir a `npx --yes aws-cdk@2.1150.0`.
En otros sistemas operativos, crear el entorno con `python3.12 -m venv .venv`
y activarlo con `source .venv/bin/activate`. La síntesis escribe artefactos locales
en `cdk.out/`, excluido de Git; no despliega recursos ni invoca Bedrock.

## Configuración

Configurar valores no sensibles en `cdk.json` o sobrescribirlos mediante el contexto de CDK:

```powershell
npx --yes aws-cdk@2.1150.0 synth --no-lookups -c "documentation_bucket_name=$documentationBucket" -c organization=YOUR_ORGANIZATION -c repositories=payment-service,order-service
```

| Clave de contexto | Valor predeterminado | Propósito |
| --- | --- | --- |
| `organization` | `repomind-ai-lab` | Organización que contiene los repositorios configurados. |
| `repositories` | `["payment-service", "order-service"]` | Lista explícita; al sobrescribirla por CLI se usan nombres separados por comas. |
| `engine_repository` | `repomind-ai` | Repositorio excluido del procesamiento; indicar su nombre real. |
| `secret_name` | `repomind/github` | Secreto existente en la región de despliegue. |
| `documentation_bucket_name` | `YOUR_DOCUMENTATION_BUCKET` | Sustitución obligatoria: bucket de destino existente en la misma cuenta y región. |
| `model_id` | `amazon.nova-micro-v1:0` | Modelo de Converse; los permisos IAM se limitan a este modelo. |
| `region` | `us-east-1` | Región de despliegue en AWS. |
| `schedule_expression` | `cron(0 8 * * ? *)` | Todos los días a las 08:00 en la zona horaria configurada. |
| `schedule_timezone` | `America/Bogota` | Zona horaria del programador. |
| `schedule_enabled` | `false` | Mantener deshabilitado durante el desarrollo y la demostración manual. |
| `max_files` | `20` | Máximo de rutas seleccionadas y lecturas de archivos fuente. |
| `max_file_bytes` | `20000` | Máximo de bytes por archivo fuente; los archivos mayores se omiten. |
| `max_context_bytes` | `100000` | Tamaño combinado del prompt del sistema y el contexto serializado del repositorio. |
| `max_output_tokens` | `4096` | Máximo de tokens generados; se rechaza la salida incompleta. |

Mantener el nombre real del bucket fuera de los archivos versionados. Definir
`$documentationBucket` localmente y pasar
`-c "documentation_bucket_name=$documentationBucket"` en cada comando synth, diff,
deploy o destroy. La síntesis rechaza el marcador de ejemplo y los valores ausentes
o vacíos. Las sustituciones de contexto por CLI no se guardan; repetir también
cualquier otro parámetro `-c` en los comandos posteriores. Lambda recibe la
configuración no sensible mediante variables de entorno y recupera el PAT durante
la ejecución. La región proviene del entorno de CDK. Existe un único stack,
`RepoMindDocumentation`; la tabla DynamoDB y la programación diaria tienen nombres
fijos, por lo que debe usarse una instalación por cuenta y región.

Los tamaños del contexto y de los archivos se miden en bytes UTF-8. Se priorizan
los archivos modificados, seguidos de los manifiestos y otros archivos de texto
compatibles de código y configuración. Se excluyen rutas sensibles, patrones de
credenciales, contenido binario, enlaces simbólicos, artefactos de compilación y
dependencias descargadas. Las lecturas usan un SHA de commit fijo para que el
contexto represente una única instantánea del repositorio.

Bedrock utiliza Converse con temperatura 0.1. Se rechazan respuestas incompletas,
vacías, con credenciales o con todo el documento encerrado en un bloque de código.
Las instrucciones independientes de generación están en `src/prompt.txt`.

## Pruebas locales

```powershell
python -m unittest discover -s tests -v
```

Las pruebas simulan GitHub HTTPS y Bedrock Converse; no contactan servicios remotos.

El entorno de ejecución de Lambda incluye Boto3; el paquete contiene únicamente
archivos de `src/`.

## Despliegue autorizado

El bootstrap, el despliegue, las invocaciones de Lambda y las escrituras en
repositorios remotos requieren autorización explícita y pueden generar cargos de
AWS. Estos comandos son instrucciones; la síntesis local y las pruebas unitarias
no ejecutan despliegues ni invocaciones reales.

Después de configurar la organización y los repositorios reales en `cdk.json`,
seleccionar el perfil de AWS y verificar la cuenta de destino. Ejecutar bootstrap
solo si esa cuenta y región todavía no tienen un stack de bootstrap CDK compatible.

```powershell
$env:AWS_PROFILE = "YOUR_AWS_PROFILE"
$region = "us-east-1" # Debe coincidir con cdk.json.
$documentationBucket = "YOUR_DOCUMENTATION_BUCKET" # Sustituir por el bucket existente.
aws sts get-caller-identity
# Solo si se necesita bootstrap y cuenta con autorización independiente:
npx --yes aws-cdk@2.1150.0 bootstrap "aws://YOUR_ACCOUNT_ID/$region"
npx --yes aws-cdk@2.1150.0 deploy RepoMindDocumentation -c "documentation_bucket_name=$documentationBucket" -c schedule_enabled=false
```

Mantener el programador deshabilitado hasta completar correctamente la demostración
manual. Para habilitarlo, volver a desplegar con `-c schedule_enabled=true`; usar
`false` para deshabilitarlo de nuevo. Para cambiar el horario, editar
`schedule_expression`/`schedule_timezone` y volver a desplegar. El despliegue
requiere la aprobación habitual de CDK para cambios IAM; no se pasa el valor del
PAT a CDK.

Cambiar `documentation_bucket_name` actualiza el destino de Lambda, sus permisos
de escritura limitados y las salidas del bucket. El bucket creado anteriormente
por el stack se conserva al desplegar esta actualización. Los objetos README
existentes no se copian y se preservan los puntos de control de DynamoDB. Para
poblar el nuevo bucket, realizar un cambio relevante en cada repositorio e invocar
Lambda manualmente; un push por sí solo no la activa. Los repositorios sin cambios
siguen omitiéndose. El programador permanece deshabilitado.

## Sincronización

Las invocaciones manuales y programadas procesan la misma lista explícita de
repositorios; el contenido del evento no puede agregar repositorios. El PAT se
recupera de Secrets Manager una vez por invocación. Cada repositorio se procesa de
forma aislada para que un error no detenga el siguiente. Los resultados informan
`synced`, `skipped`, `recovered`, `deferred` o `error` por repositorio.

El motor compara el último commit de la rama actual con DynamoDB. Las instantáneas
sin cambios y las comparaciones completas que solo contienen archivos excluidos
omiten Bedrock. Las ediciones humanas del README siguen siendo relevantes sin
importar el autor o el mensaje del commit. Si el README generado no cambia, se
replica en S3 sin crear un commit en GitHub.

Antes de publicar, DynamoDB guarda `pending_source_sha` y `pending_readme_hash`.
La actualización del README comprueba el último commit de la rama y el SHA del
blob del README existente. El padre del commit devuelto y las comprobaciones
posteriores del último commit detectan cambios concurrentes. Si la rama avanza,
se aplaza la sincronización en lugar de registrar la instantánea obsoleta como
sincronizada.

S3 recibe exactamente el README en UTF-8 publicado en GitHub. Solo después de que
la escritura en S3 tenga éxito y se vuelva a comprobar el último commit, DynamoDB
registra `status=synced`, `last_sync_at` y `last_processed_commit_sha` (el último
commit sincronizado, incluido el commit automático del README si se creó).
`documentation_commit_sha` registra el último commit de documentación confirmado
del motor. Usar el último commit sincronizado como base de la siguiente comparación
evita ciclos de automatización sin ignorar cambios humanos.

Si la publicación tiene éxito pero falla S3 o la escritura final del estado, la
siguiente invocación reconoce el README esperado por su hash y reintenta la réplica
sin regenerarlo. Una respuesta perdida de GitHub se recupera de la misma manera.
El nuevo código humano sigue procesándose y un README modificado por una persona
se convierte en entrada para una nueva generación. Los campos pendientes solo se
eliminan después de una sincronización exitosa.

## Demostración autorizada

Los siguientes pasos contactan AWS y pueden actualizar los repositorios de GitHub
configurados. Ejecutarlos únicamente con autorización para el despliegue, los
costos y las escrituras en repositorios. No es necesario ejecutar código de los
servicios. Pausar las ediciones de los repositorios al comparar instantáneas.

### 1. Obtener las salidas del stack e invocar manualmente

```powershell
$region = "us-east-1" # Debe coincidir con la región desplegada.
$organization = "YOUR_ORGANIZATION"
$repository = "payment-service"
$outputs = aws cloudformation describe-stacks --stack-name RepoMindDocumentation --region $region --query "Stacks[0].Outputs" --output json | ConvertFrom-Json
$functionName = ($outputs | Where-Object OutputKey -eq "ProcessorFunctionName").OutputValue
$bucketName = ($outputs | Where-Object OutputKey -eq "DocumentationBucketName").OutputValue
aws lambda invoke --function-name $functionName --region $region --invocation-type RequestResponse --cli-binary-format raw-in-base64-out --payload '{}' --cli-read-timeout 310 "cdk.out/demo-result.json"
Get-Content -LiteralPath "cdk.out/demo-result.json"
```

El estado HTTP del CLI por sí solo no demuestra el éxito: inspeccionar el contenido
de la respuesta y cualquier `FunctionError`. La sincronización inicial debe informar
`synced` por repositorio. GitHub recibe `docs(repomind): automated README update`
solo si cambió el Markdown.

### 2. Verificar el estado y la igualdad del Markdown

```powershell
aws dynamodb get-item --table-name repomind-repositories --key "repository_id={S=$organization/$repository}" --consistent-read --region $region
aws s3 cp "s3://$bucketName/repositories/$organization/$repository/README.md" "cdk.out/README.s3.md" --region $region
$logGroup = aws lambda get-function-configuration --function-name $functionName --region $region --query "LoggingConfig.LogGroup" --output text
aws logs tail $logGroup --since 10m --region $region
```

Comprobar `status=synced`, `last_processed_commit_sha`, `documentation_commit_sha`
y `last_sync_at`; no deben existir campos pendientes. Desde la interfaz web de
GitHub con una sesión autenticada, descargar el README raíz en formato sin procesar
del commit `last_processed_commit_sha` y guardarlo sin cambios como
`cdk.out/README.github.md`. Comparar sus bytes con la copia de S3:

```powershell
(Get-FileHash "cdk.out/README.github.md" -Algorithm SHA256).Hash -eq (Get-FileHash "cdk.out/README.s3.md" -Algorithm SHA256).Hash
```

El resultado debe ser `True`. Repetir para `order-service` cambiando `$repository`.

### 3. Repetir sin cambios y demostrar una actualización

Repetir la invocación de Lambda del paso 1 sin editar ninguno de los repositorios.
Los resultados deben ser `skipped`, sin un nuevo commit de documentación. Durante
un intervalo aislado de demostración, la métrica `Invocations` de Bedrock para el
modelo seleccionado no debe aumentar; las pruebas unitarias comprueban por separado
que no se llama a la generación para instantáneas sin cambios.

Con autorización de escritura en el repositorio, realizar un pequeño cambio de
código o configuración visible para el usuario en uno de los repositorios de
ejemplo mediante la interfaz de GitHub. Invocar Lambda de nuevo, contrastar el
README con el código nuevo y repetir las comprobaciones de GitHub, S3 y estado.
Si el README generado cambia, se crea un commit de documentación; una salida
idéntica no crea ninguno. Invocar una vez más para confirmar `skipped` y la ausencia
de un ciclo de automatización.

La recuperación ante fallos de S3, respuestas perdidas de GitHub y fallos de
escritura del estado se prueba con simulaciones locales. Un experimento de inyección
de fallos en el entorno real requiere autorización independiente; no es necesario
para realizar la demostración normal.

### Demostración verificada

Validación en el entorno real en `us-east-1` el 2026-12-13:

| Invocación | payment-service | order-service |
| --- | --- | --- |
| Generación inicial | `synced` | `synced` |
| Sin cambios | `skipped` | `skipped` |
| El usuario añadió seguimiento de envíos | `skipped` | `synced` |
| Repetición final sin cambios | `skipped` | `skipped` |

El usuario añadió seguimiento de envíos; la actualización automática del README
documentó `GET` y `PATCH /orders/{order_id}/tracking`. Los hashes de los blobs del
README de GitHub coincidieron con los bytes de S3 para ambos repositorios y
DynamoDB no tenía puntos de control pendientes. Bedrock registró tres invocaciones
del modelo: dos generaciones iniciales y una actualización. El programador
permanece deshabilitado; los resultados de aceptación de las fases están en
`TASKS.md`.

## Entrega en S3 a Knowledge Engine

| Salida | Uso |
| --- | --- |
| `DocumentationBucketName` | Leer los objetos Markdown replicados. |
| `DocumentationBucketArn` | Limitar los permisos IAM del componente consumidor. |
| `ProcessorFunctionName` | Invocar e inspeccionar Documentation Engine. |
| `ScheduleArn` | Identificar la programación diaria. |

Clave del objeto: `repositories/{organization}/{repository}/README.md`. Cada
actualización sobrescribe el objeto actual y crea una versión en S3 cuando el
versionamiento del bucket está habilitado. El tipo de contenido es
`text/markdown; charset=utf-8`. El propietario del bucket debe habilitar las
notificaciones de EventBridge para publicar en el bus predeterminado de la misma
cuenta y región. Un consumidor puede buscar coincidencias con `source=aws.s3`,
`detail-type=Object Created` y `detail.bucket.name` igual a la salida del bucket,
y luego filtrar `detail.object.key` por el prefijo `repositories/` y el sufijo
`/README.md`.

El equipo consumidor es responsable de las reglas de eventos, los permisos de
lectura, la indexación y la vectorización. Aquí no se crean reglas de consumo,
Knowledge Base, almacenes vectoriales ni Query Engine.

## Solución de problemas

| Resultado o síntoma | Qué revisar |
| --- | --- |
| `deferred` | La rama cambió durante el procesamiento. Reintentar cuando terminen las ediciones. |
| `error` con `GitHubError` | Alcance del PAT, nombres de repositorios, límites de GitHub y reglas de escritura de la rama. |
| `error` con `ClientError` | IAM de AWS, disponibilidad del modelo, región, bucket/tabla y secreto existente. |
| Fallo de inicialización | Configuración obligatoria y clave `GITHUB_TOKEN` del JSON del secreto. |
| Generación incompleta o entrada demasiado grande | Límites de contexto/salida y tamaño del repositorio; se rechazan árboles truncados. |

Los logs incluyen el repositorio, el estado y la clase de excepción, pero no el
contenido de las excepciones ni del código fuente. Los fallos por repositorio se
informan en el contenido de la respuesta; reintentar manualmente o en la siguiente
ejecución diaria. Dos repositorios comparten los 300 segundos disponibles de
Lambda; mantener reducidos la lista explícita y el contexto para este MVP.

## Eliminación autorizada de recursos

Registrar el nombre y ARN del bucket y el nombre de la función antes de destruir
el stack. Deshabilitar la programación y esperar a que termine cualquier invocación
en curso. Con autorización explícita de eliminación, destruir únicamente el stack
de Documentation Engine:

```powershell
npx --yes aws-cdk@2.1150.0 deploy RepoMindDocumentation -c "documentation_bucket_name=$documentationBucket" -c schedule_enabled=false
npx --yes aws-cdk@2.1150.0 destroy RepoMindDocumentation -c "documentation_bucket_name=$documentationBucket"
```

Se eliminan Lambda, sus roles IAM, Scheduler y el grupo de logs. La tabla
`repomind-repositories` utiliza **RETAIN** y sigue existiendo después de eliminar
el stack. El bucket de destino importado se administra externamente y no se
elimina. El bucket creado anteriormente por el stack también permanece retenido
después del cambio de bucket. Cualquier limpieza de tablas o buckets requiere
autorización independiente y coordinación con su propietario y Knowledge Engine,
incluida la conservación de datos compartidos y el tratamiento de **todas las
versiones de objetos y los marcadores de eliminación**.

El secreto importado de GitHub no se elimina. Los recursos de bootstrap CDK son
independientes y pueden ser compartidos; el comando destroy de este stack no los
elimina. Los commits del README en GitHub permanecen en los repositorios de prueba.
Los recursos retenidos pueden seguir generando costos de almacenamiento y debe
resolverse el conflicto con el nombre fijo de la tabla antes de una instalación nueva.

## Estructura del proyecto

```text
app.py                       Punto de entrada de CDK
cdk.json                     Valores predeterminados de contexto no sensibles
infrastructure/stack.py      Único stack de AWS
src/handler.py               Sincronización secuencial y puntos de control
src/github_client.py         Operaciones REST mínimas de GitHub
src/documentation.py         Selección de contexto y generación con Converse
src/prompt.txt               Instrucciones independientes de generación
tests/test_documentation.py  Pruebas unitarias de HTTP, contexto y modelo
tests/test_handler.py        Pruebas unitarias de sincronización y recuperación
AGENTS.md / TASKS.md          Reglas de desarrollo y evidencia de aceptación por fase
```
