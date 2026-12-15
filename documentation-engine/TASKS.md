# Documentation Engine — plan por fases

Completar una fase a la vez. Actualizar este checklist con evidencia de validación e informar resultados antes de solicitar aprobación para la siguiente fase. Las validaciones remotas con costos o escrituras requieren autorización explícita.

## Fase 0 — Inspección y planificación

- [x] Leer `prompt-opencode-repomind.md` e inspeccionar brevemente el workspace.
- [x] Crear `AGENTS.md` con reglas de desarrollo, arquitectura y restricciones.
- [x] Crear este checklist ordenado con criterios de aceptación.
- [x] Proponer estructura mínima y decisiones técnicas.
- [x] Obtener aprobación para comenzar la fase 1.

**Aceptación:** solo se crean `AGENTS.md` y `TASKS.md`; se presentan estructura y decisiones; no se genera infraestructura ni lógica de negocio.

**Validación:** el workspace inicial contiene únicamente el prompt. Se revisaron los dos documentos contra sus requisitos. La estructura siguiente es una propuesta; sus archivos aún no se crean.

### Estructura propuesta

Usar la raíz actual como raíz del Documentation Engine, sin un directorio contenedor adicional.

```text
repomind-ai/
├── AGENTS.md
├── TASKS.md
├── prompt-opencode-repomind.md
├── app.py
├── cdk.json
├── requirements.txt
├── infrastructure/
│   └── stack.py
├── src/
│   ├── handler.py
│   ├── github_client.py
│   ├── documentation.py
│   └── prompt.txt
├── tests/
│   └── test_documentation.py
├── .gitignore
└── README.md
```

### Decisiones técnicas

- Un stack y una Lambda secuencial, Python 3.12, región predeterminada `us-east-1`.
- `handler.py`: orquestación y estado/sincronización con AWS; `github_client.py`: operaciones REST mínimas; `documentation.py`: selección de contexto y generación con Converse. Funciones simples, sin capas adicionales.
- Biblioteca estándar `urllib` para GitHub y `unittest`/`unittest.mock` para pruebas; dependencias previstas: AWS CDK v2, constructs y Boto3.
- Configuración CDK mediante contexto; pasar configuración no sensible a Lambda por variables de entorno. PAT solo desde Secrets Manager en ejecución. Scheduler deshabilitado por defecto durante desarrollo.
- SHA de código procesado y SHA del commit documental separados; conservar el estado mínimo pendiente para recuperar S3 sin otro commit. Verificar avance de rama antes de escribir y no ignorar commits por autor o mensaje solamente.
- Límites explícitos de archivos, bytes de contexto y tokens; selección de texto relevante con exclusión de rutas sensibles antes de invocar el modelo.
- S3 publica eventos hacia EventBridge y exporta nombre/ARN para la integración futura; la vectorización pertenece a otro componente.

## Fase 1 — Base e infraestructura local

- [x] Crear estructura mínima, dependencias, configuración y exclusiones de Git.
- [x] Definir un stack con Lambda (512 MB/300 s/sin VPC), logs de siete días e IAM mínimo. En fase 5 se autorizó usar concurrencia no reservada.
- [x] Definir DynamoDB PAY_PER_REQUEST y su clave `repository_id`.
- [x] Importar secreto existente; definir S3 privado, cifrado, versionado, eventos EventBridge y outputs.
- [x] Configurar Scheduler diario, zona America/Bogota y opción de deshabilitarlo.
- [x] Parametrizar organización, repositorios, secreto, región, modelo, horario y límites.
- [x] Ejecutar `cdk synth` local y revisar template, empaquetado y ausencia de secretos.

**Aceptación:** síntesis correcta; recursos y propiedades exigidas presentes; código y prompt incluidos en el asset Lambda; scheduler deshabilitable; no se ejecuta bootstrap ni deploy.

**Validación de fase 1:**

- Entorno `.venv` preparado con Python 3.12.12. Dependencias fijadas: aws-cdk-lib 2.279.0, constructs 10.8.1 y Boto3 1.44.23.
- El CLI instalado (2.1137.0) no admite el esquema de la biblioteca; se validó con `npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet`, sin modificar el CLI global.
- Síntesis predeterminada correcta: una Lambda Python 3.12 con 512 MB, 300 s, concurrencia 1, sin VPC; logs siete días; tabla y bucket con las propiedades requeridas; scheduler deshabilitado a las 08:00 America/Bogota.
- Eventos EventBridge definidos directamente en el recurso S3 para evitar la Lambda auxiliar que genera CDK al usar su opción de notificaciones de alto nivel.
- IAM revisado: logs del grupo propio, GetSecretValue del secreto importado, GetItem/UpdateItem de la tabla, PutObject de los README configurados e InvokeModel del modelo seleccionado. Scheduler solo puede invocar la Lambda.
- Síntesis alternativa correcta en `cdk.out/validation`: organización de ejemplo, un repositorio, región us-west-2, otro secreto/modelo, cinco archivos y horario 09:30 con scheduler habilitado. Cambios confirmados en el template; no se creó ningún recurso remoto.
- Configuraciones inválidas rechazadas: incluir `repomind-ai` como repositorio de entrada y `max_files=0`.
- Asset revisado: solo `handler.py` y `prompt.txt`; sin token ni dependencias locales. Los templates contienen el nombre/ARN del secreto, nunca su valor.
- README inicial incluye configuración y síntesis local. `handler.py` falla explícitamente como scaffold; el procesamiento y el prompt completo siguen pendientes. Los módulos de negocio y las pruebas se crearán en sus fases correspondientes.
- Bucket y tabla tienen política RETAIN; logs se eliminan con el stack. No se ejecutaron bootstrap, despliegues, invocaciones remotas ni escrituras en GitHub.

**Continuación:** fase 2 aprobada por el usuario.

## Fase 2 — Lectura de GitHub y generación documental

- [x] Implementar cliente REST mínimo con autenticación, timeouts y errores básicos.
- [x] Obtener rama predeterminada, último SHA, comparación, árbol, README y archivos relevantes solo de repositorios configurados.
- [x] Filtrar archivos sensibles, binarios y dependencias; aplicar límites de archivos y contexto.
- [x] Crear prompt independiente en inglés, con contenido del repositorio tratado como datos no confiables.
- [x] Integrar Boto3 Converse con Nova Micro configurable, temperatura baja y salida limitada.
- [x] Validar con mocks extracción, filtrado, límites y petición a Converse.

**Aceptación:** primera ejecución produce Markdown mediante una respuesta simulada; contexto acotado, sin archivos sensibles; no se realizan llamadas reales a GitHub ni Bedrock para validar localmente.

**Validación de fase 2:**

- `src/github_client.py`: lecturas REST autenticadas con Bearer y timeout de 15 s, repositorios explícitos y exclusión del engine; metadatos/rama predeterminada, commit, comparación, árbol recursivo, README y archivos. Las lecturas de contenido se fijan al SHA indicado.
- Respuestas HTTP/JSON acotadas a 5 MB, errores sin headers ni cuerpos de respuesta, README ausente admitido, binarios/archivos grandes omitidos y árbol truncado rechazado.
- `src/documentation.py`: selección de texto relevante con prioridad de cambios y manifiestos; exclusión previa de rutas sensibles, dependencias, artefactos, archivos de bloqueo y symlinks. Patrones de credenciales se filtran también en README, código y patches; renombrados desde rutas sensibles no aportan el patch anterior.
- Límites UTF-8 verificados para archivos y contexto total, incluido el prompt del sistema y la serialización JSON. También se acota el número de lecturas aunque los archivos recuperados se descarten.
- `src/prompt.txt`: instrucciones en inglés, evidencia de código como fuente, datos del repositorio no confiables y prohibición de inventar funcionalidades o resultados de pruebas.
- Converse implementado con Boto3, modelo configurable (Nova Micro predeterminado), temperatura 0.1, tokens de salida configurables y timeouts/reintentos acotados. Se rechazan documentos vacíos, incompletos, con patrones de credenciales o envueltos enteramente en una cerca de código.
- `.venv\\Scripts\\python.exe -m unittest discover -s tests -v`: 13 pruebas aprobadas con mocks, incluida generación inicial simulada, cambios/eliminaciones, autenticación, errores, filtros y límites. No se contactó GitHub ni Bedrock.
- `npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet`: correcto. Asset inspeccionado: `handler.py`, `github_client.py`, `documentation.py` y `prompt.txt`, sin cachés ni dependencias locales.
- README actualizado con estado, límites y comando de pruebas. No se añadieron dependencias ni se ejecutaron despliegues o modificaciones remotas.

**Continuación:** fase 3 aprobada por el usuario, junto con un commit previo del estado validado.

## Fase 3 — Sincronización y recuperación

- [x] Orquestar ejecución manual/programada y procesamiento secuencial con aislamiento de errores.
- [x] Omitir Bedrock cuando no existan cambios relevantes y registrar el progreso necesario.
- [x] Comparar README antes de escribir y usar el mensaje de commit requerido.
- [x] Comprobar avance de rama antes de publicar y conservar cambios humanos.
- [x] Evitar ciclos causados por documentación automática.
- [x] Escribir el mismo README en S3 y marcar DynamoDB sincronizado solo al completar GitHub y S3.
- [x] Recuperar fallo parcial de S3 sin generar otro commit innecesario.

**Aceptación:** pruebas con mocks verifican README idéntico en GitHub/S3, cero invocaciones a Bedrock sin cambios relevantes, ausencia de commits redundantes, rama avanzada sin sobrescritura y recuperación parcial; un fallo no detiene otros repositorios.

**Validación de fase 3:**

- El workspace no tenía Git. Se inicializó el repositorio local y se creó el commit autorizado `2d9c3f0` (`feat: add documentation infrastructure and generation`) con el estado validado de las fases 1 y 2. Sin remoto ni push.
- `src/handler.py` ahora recupera el PAT desde Secrets Manager, lee configuración no sensible del entorno y procesa exclusivamente la lista configurada. Las invocaciones manuales y programadas usan el mismo flujo; el evento no puede agregar repositorios.
- DynamoDB usa lectura consistente. Se omiten Bedrock y commits ante SHA sin cambios; comparaciones completas con archivos excluidos avanzan el checkpoint sin regenerar. Historial reescrito/comparaciones incompletas no se consideran prueba de ausencia de cambios.
- El SHA procesado representa el head sincronizado, incluido el commit documental si se creó; las siguientes comparaciones parten de ese snapshot. No se ignoran cambios por autor o mensaje.
- El cliente lee y publica exactamente el `README.md` raíz mediante Contents API, evitando usar por error el SHA de un README de otro directorio. Publica solo si cambió el contenido, con el mensaje requerido, SHA del blob existente y comprobación previa del head. Verifica también el padre del commit devuelto.
- Se escriben únicamente dos campos temporales: `pending_source_sha` y `pending_readme_hash`, antes de publicar. Permiten recuperar S3, pérdida de respuesta de GitHub o fallo del último UpdateItem sin otra generación/commit si el contenido esperado sigue presente.
- S3 recibe los mismos bytes UTF-8 del README. Solo se registra `synced` después de completar el espejo y revalidar el head; entonces se eliminan los campos pendientes. Los cambios humanos posteriores al fallo se evalúan y procesan con el nuevo snapshot.
- Resultados por repositorio: `synced`, `skipped`, `recovered`, `deferred` o `error`. Fallos y ramas avanzadas no impiden continuar con el siguiente repositorio; los logs no incluyen contenido de excepciones, PAT ni respuestas de servicios.
- `.venv\\Scripts\\python.exe -m unittest discover -s tests -v`: 30 pruebas aprobadas. Incluyen primera ejecución, contenido idéntico, cambios humanos de código/README, ciclos, fallos S3/DynamoDB, respuesta perdida, rama avanzada y aislamiento entre repositorios.
- `npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet`: correcto. Asset inspeccionado: los tres módulos Python y `prompt.txt`, sin cachés ni pruebas. `git diff --check`: sin errores de whitespace.
- README actualizado con el flujo y las reglas de recuperación. No se añadieron dependencias ni servicios AWS. Todas las integraciones se validaron con mocks; no hubo despliegues, llamadas reales a GitHub/Bedrock ni escrituras remotas.

**Continuación:** fase 4 aprobada por el usuario, con commit previo de la fase 3.

## Fase 4 — Pruebas y documentación de entrega

- [x] Consolidar pruebas pequeñas con mocks: primera ejecución, sin cambios, actualización, ciclos, fallo parcial y exclusión de sensibles.
- [x] Validar también cambios humanos y rama avanzada durante la generación.
- [x] Ejecutar suite unitaria y `cdk synth` sobre la implementación completa.
- [x] Redactar README de configuración, despliegue, demostración y eliminación, con diagrama Mermaid.
- [x] Documentar ruta S3 y outputs para el equipo de Knowledge Engine.
- [x] Revisar que archivos y templates no contengan secretos.

**Aceptación:** pruebas y síntesis pasan; README permite reproducir configuración y demo e identifica las operaciones que requieren autorización; no se ejecutan despliegues ni eliminación de recursos.

**Validación de fase 4:**

- Commit autorizado de la fase 3: `d8aeff4` (`feat: synchronize repository documentation with recovery`). Incluye handler, publicación GitHub, recuperación y pruebas; sin push.
- Se revisaron las pruebas existentes, agrupadas en `test_documentation.py` (HTTP/contexto/Converse) y `test_handler.py` (sincronización/recuperación). Cubren los seis casos exigidos, cambios humanos, carreras de rama y aislamiento de errores; no se añadió infraestructura de testing ni se refactorizó lógica funcional.
- `.venv\\Scripts\\python.exe -m unittest discover -s tests -v`: 30 pruebas aprobadas sobre la implementación completa, con integraciones simuladas.
- `npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet`: correcto. Asset revisado: `handler.py`, `github_client.py`, `documentation.py` y `prompt.txt`; sin cachés, pruebas ni dependencias del entorno local.
- README completado en inglés con requisitos, diagrama Mermaid, tabla de parámetros/defaults, configuración local, síntesis, despliegue autorizado y scheduler. Comandos y nombres contrastados con `cdk.json`, el stack y el handler.
- Demo documentada: invocación manual con timeout de CLI adecuado, resolución de outputs, consulta de estado/logs, comparación SHA-256 GitHub/S3, repetición sin cambios y actualización de código autorizada. Son instrucciones pendientes de validación remota, no evidencia de despliegue ni de calidad real del modelo.
- Entrega a Knowledge Engine documentada: bucket nombre/ARN, ruta estable, versionamiento, tipo de contenido y eventos S3 al bus predeterminado; el consumidor define sus reglas, permisos e indexación.
- Limpieza documentada: deshabilitar scheduler, destruir stack y tratar por separado bucket versionado/tabla retenidos, secreto importado, recursos bootstrap y commits GitHub. No se ejecutó ninguna eliminación.
- Revisión de firmas de credenciales en archivos versionados y artefactos `cdk.out`: sin credenciales reales detectadas. La única coincidencia es el marcador ficticio de llave privada usado por una prueba de exclusión; los templates no contienen el PAT. No se leyó Secrets Manager.
- Solo se actualizaron README y este checklist durante la fase 4. No se ejecutaron comandos remotos de la guía ni se crearon recursos AWS.

**Continuación:** fase 5 autorizada por el usuario con el uso/costos pequeños estimados. El usuario realizará el cambio de código de prueba; el engine publicará las actualizaciones documentales.

## Fase 5 — Validación integrada autorizada

- [x] Obtener autorización explícita para despliegue, costos y modificaciones de los repositorios de prueba.
- [x] Confirmar configuración, secreto existente y acceso al modelo sin solicitar el PAT.
- [x] Ejecutar bootstrap solo si hace falta y está autorizado; desplegar únicamente con autorización.
- [x] Invocar manualmente: verificar autenticación y documentación inicial.
- [x] Repetir sin cambios y comprobar que no se invoca Bedrock.
- [x] Verificar actualización tras cambio de código autorizado y ausencia de ciclos por el commit documental.
- [x] Comprobar README idéntico en GitHub/S3 y estado correcto en DynamoDB.
- [x] Registrar resultados y recursos pendientes; cualquier eliminación requiere autorización.

**Aceptación:** criterios de éxito del prompt verificados con evidencia de ejecución sin secretos; se informa cualquier validación pendiente. No iniciar esta fase sin aprobación y autorizaciones correspondientes.

**Validación de fase 5:**

- Cuenta y región verificadas; modelo disponible y secreto confirmado sin consultar ni compartir su valor. Se reutilizó el bootstrap existente.
- El primer despliegue falló por la cuota de concurrencia reservada. El usuario autorizó retirarla y limpiar exclusivamente los recursos vacíos del intento fallido. El reintento fue correcto con concurrencia no reservada y scheduler deshabilitado.
- Lambda activa: Python 3.12, 512 MB, 300 s y sin concurrencia reservada. Se habilitaron los permisos necesarios para la invocación manual autorizada.
- Primera ejecución: `synced` para ambos repositorios. DynamoDB sincronizado y sin checkpoints pendientes; igualdad GitHub/S3 comprobada mediante hashes de blobs, sin ejecutar los servicios de prueba.
- Repetición sin cambios: `skipped` para ambos; sin cambios de SHA, timestamp o versión S3 y sin nuevas invocaciones de Bedrock.
- El usuario añadió tracking de envíos en order-service. El engine documentó GET/PATCH `/orders/{order_id}/tracking`; payment-service permaneció `skipped`. Se verificó otra vez la igualdad GitHub/S3 y el estado DynamoDB.
- Repetición final: ambos `skipped`. CloudWatch confirmó tres invocaciones de Nova Micro: dos generaciones iniciales y una actualización.
- Regresión local: 30 pruebas aprobadas; síntesis y whitespace checks correctos.

**Fase 5 completada.** Recursos del engine activos y scheduler deshabilitado; secreto y bootstrap compartido conservados. Recuperación de fallos parciales validada con mocks, sin inyección remota de fallos. Los nombres físicos y los hashes particulares de la demostración se omiten en la documentación pública.

## Fase 6 — Bucket S3 existente

- [x] Referenciar el bucket existente mediante el contexto `documentation_bucket_name`, importándolo en CDK.
- [x] Actualizar documentación de configuración, permisos, outputs, administración externa y retención del bucket anterior.
- [x] Validar pruebas unitarias, síntesis y destino/permisos en el template generado.

El usuario confirmó que el bucket existe en la misma cuenta y región y aceptó poblarlo mediante cambios relevantes en los repositorios e invocación posterior. Lambda, permisos `s3:PutObject` y outputs usan la referencia importada; la ruta de los objetos se conserva. El stack no administra la configuración ni las notificaciones del bucket externo. No se modifica el estado DynamoDB ni se copian objetos.

**Validación de fase 6:** 30 pruebas aprobadas con `.venv\Scripts\python.exe -m unittest discover -s tests -v`. `npx --yes aws-cdk@2.1150.0 synth --no-lookups --quiet` correcto. Template inspeccionado: `DOCUMENTATION_BUCKET` y outputs apuntan al bucket solicitado; `s3:PutObject` está limitado a los dos README configurados. No se crean recursos S3 ni políticas de bucket; scheduler deshabilitado.

**Continuación:** despliegue autorizado en fase 7; no hubo operaciones remotas en fase 6.

## Fase 7 — Despliegue autorizado del cambio de bucket

- [x] Obtener autorización explícita y confirmar la cuenta de destino mediante STS.
- [x] Desplegar `RepoMindDocumentation` en `us-east-1` con scheduler deshabilitado.
- [x] Verificar estado de actualización, outputs, template desplegado y estado de Lambda/scheduler.

**Validación:** despliegue correcto con scheduler deshabilitado; stack y recurso Lambda `UPDATE_COMPLETE`. Outputs nombre/ARN y variable `DOCUMENTATION_BUCKET` del template desplegado apuntan al bucket existente solicitado. Con el rol de consulta CDK, Lambda `Active`/`Successful` y scheduler `DISABLED`. El destino se comprobó en el template desplegado y los outputs.

**Pendiente:** publicar README en el nuevo destino tras cambios relevantes e invocación manual, según lo acordado con el usuario. No se invocó Lambda, no se copiaron objetos ni se modificaron repositorios o checkpoints. El bucket anterior permanece retenido; el bucket externo se administra fuera del stack.

## Fase 8 — Configuración pública reutilizable

- [x] Sustituir el bucket real por `YOUR_DOCUMENTATION_BUCKET` y rechazar el marcador, valores ausentes o vacíos antes de sintetizar.
- [x] Documentar el parámetro explícito de CDK y resumir resultados operativos sin identificadores de cuenta ni nombres físicos de recursos.
- [x] Ejecutar pruebas, síntesis con el bucket real como override y comprobación del rechazo del marcador.
- [x] Revisar diff y archivos versionados para detectar credenciales e identificadores del entorno retirados.

**Validación de fase 8:** 30 pruebas aprobadas. Síntesis local correcta con `-c documentation_bucket_name=...` usando el destino real; template inspeccionado: variable Lambda y permisos limitados a los dos README conservan el destino esperado. Síntesis sin override rechazada con el mensaje de configuración requerido; comprobación directa del stack confirma el rechazo de valores ausentes, en blanco y del marcador. `git diff --check` correcto. Búsqueda en archivos versionados sin ID de cuenta ni nombres físicos de recursos retirados; el único patrón de llave privada detectado es un marcador ficticio de una prueba existente.

**Fase 8 completada.** Configuración real suministrada por parámetro explícito. Artefactos locales bajo `cdk.out/` excluidos por Git. La organización pública de prueba y los nombres lógicos/configurables del proyecto se conservan. No se modificó el historial ni la infraestructura desplegada; no se ejecutaron commits ni pushes.

## Fase 9 — Traducción del README al español

- [x] Traducir el README del Documentation Engine al español por solicitud del usuario, incluidas tablas, etiquetas del diagrama y comentarios de ejemplo.
- [x] Revisar el diff para conservar comandos, rutas, identificadores técnicos y contenido operativo.

**Validación:** diff revisado y `git diff --check` sin errores de espacios en blanco. Traducción completada; sin pendientes de esta fase.
