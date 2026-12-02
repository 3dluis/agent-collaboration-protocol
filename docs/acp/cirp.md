# CIRP: arquitectura y alcance comprobado

La [matriz R01–R27](cirp-risk-matrix.json) es la auditoría individual de cobertura. Cada fila separa código existente, solución incorporada, pruebas ejecutadas, limitaciones y trabajo pendiente. El repositorio registra 210 identificadores de guardrails declarativos; la cifra conceptual de 230 indicada en la especificación no coincide con los manifiestos presentes. No se crean 20 identificadores sin regla y validador definidos. La existencia de un manifiesto no equivale a control técnico.

## Flujo de consistencia

```mermaid
sequenceDiagram
  participant S as Sesión
  participant V as Project State Vector
  participant P as Preflight
  participant W as Project Watcher
  S->>V: Capturar dependencias del workspace
  V-->>S: Vector inmutable y hash
  W->>V: Comparar vectores activos
  W-->>S: Incidente selectivo si cambia una dependencia
  S->>P: Validar operación protegida
  P->>V: Revalidar contexto
  P-->>S: PASS, FAIL o UNVERIFIABLE
```

El vector observa referencias Git, archivos declarativos y estados operativos seleccionados. Guarda hashes de las dependencias declaradas y un hash global para detectar cambio general sin almacenar una copia de todos los archivos. Un cambio ajeno puede dejar `CURRENT` al workspace; un cambio en su dependencia produce `INVALIDATED`. El escaneo no descubre automáticamente dependencias dinámicas ni constituye un snapshot transaccional entre Git y todos los archivos. El watcher concilia vectores y emite incidentes persistentes. El bloqueo preventivo sólo existe en las rutas controladas por ACP que invocan el validador.

`acp policy-epoch current` observa políticas y autoridad y registra una generación monotónica con historial. `acp policy-epoch validate N` rechaza una generación antigua. Los workspaces nuevos guardan la generación y la revalidan antes de escrituras mediante ACP. Una edición que se hace y revierte completamente entre dos observaciones puede pasar inadvertida; para proteger las políticas se necesitan además permisos y validaciones del servidor Git.

`acp dependency-graph build --declarations edges.json` combina relaciones declaradas (`consumer` → `dependency`) con imports Python estáticos de archivos registrados en Git. `acp dependency-graph impact ID file:ruta` devuelve consumidores directos e indirectos y los archivos que no pudo analizar. Los imports dinámicos, otros lenguajes y consumidores externos no declarados quedan fuera de esta cobertura. Este grafo aún no bloquea cambios ni envía notificaciones automáticamente.

`acp capability register --session ID --manifest capacidad.json` registra una capacidad funcional en `.ai/capabilities/` y crea un índice con hashes en `.acp/`. `list` e `inspect` muestran fuentes, contratos, consumidores y deriva de código. Nombres exactos duplicados se rechazan; similitudes léxicas se informan como candidatos y requieren revisión humana. El Quality Gate de Merge Queue rechaza la eliminación o el renombrado de archivos de implementación registrados. La detección sólo cubre capacidades declaradas y archivos completos; no detecta por sí sola eliminaciones de símbolos, referencias dinámicas o consumidores externos desconocidos. Una retirada legítima requiere todavía un flujo formal de aprobación que no está implementado.

`acp ownership propose` crea una declaración de propietario en `.ai/ownership/` y un registro `PROPOSED` en `.acp/`. `acp ownership activate` requiere un token válido del Execution Gate para la operación y alcance exactos. `acp ownership check` compara el principal OS de la sesión con el propietario activo y revalida solicitud, quórum, política y artefacto ligados a la autorización. Las propuestas pendientes no conceden derechos. El preflight de cambio y el Quality Gate de integración comprueban los recursos declarados. Esto cubre sólo los recursos inscritos; no sustituye RBAC, leases ni controles externos del servidor Git. La prueba de activación usa un validador simulado y registros de aprobación sintéticos; las rutas de denegación y revocación se ejecutan con el validador real en el Merge Queue local.

`acp database-change register --manifest cambio.json --session ID` registra el motor, ambiente, instancia, esquema, objeto, precondiciones, postcondiciones, compatibilidad y recuperación. El identificador lógico global evita colisiones por objeto entre OT; una segunda migración sobre el mismo objeto exige una dependencia explícita. `reserve` comprueba dependencias y adquiere un lease exclusivo con fencing. `mark-applied` exige el mismo fencing y una operación `database_migration` `CONFIRMED` en el External Operation Ledger con evidencia y alcance coincidente. ACP no ejecuta DDL ni verifica todavía el estado real de Oracle o PostgreSQL. Los nombres citados por el registro no implican un conector certificado; los identificadores entrecomillados o dependencias dinámicas de cada motor requieren adaptación. El rollback de DDL y datos debe tratarse según el motor y ambiente reales.

`acp dependency-assessment record --manifest evaluacion.json --session ID --repo RUTA` registra el impacto declarado de cambios de manifiestos y lockfiles. `validate BASE SOURCE TARGET --session ID --repo RUTA` recalcula la lista y SHA-256 de los archivos modificados; un cambio del candidato o de la rama destino invalida el registro. El Quality Gate de Merge Queue bloquea cambios de dependencias sin evaluación coincidente y clasificaciones `UNKNOWN`, `HIGH`, `CRITICAL` o `BREAKING`. Esto no verifica de manera independiente licencias, vulnerabilidades, dependencias transitivas ni la veracidad de la evidencia suministrada. Los cambios de alto impacto requieren todavía un flujo de revisión y autorización especializado.

`acp environment fingerprint --repo RUTA` calcula un fingerprint de OS, Python, Git y hashes de archivos conocidos de dependencias. Un contrato opcional `.ai/environments/default.json` permite declarar versiones externas y variables de entorno concretas; los valores de las variables se guardan únicamente como SHA-256. `acp environment compare FINGERPRINT.json` informa deriva. Los test runs guardan el fingerprint antes de ejecutar y validan que no cambie al terminar; una certificación QA exige test runs con ambiente estable y lo vuelve a comparar durante emisión y validación. Las versiones de compiladores, contenedores, bases de datos y navegadores del contrato son declaraciones, no mediciones verificadas. El catálogo de archivos de dependencias no cubre todos los ecosistemas ni los ambientes remotos.

`acp plan-ledger register CASE_ID --session ID --manifest plan.json` crea un ledger a partir de un artefacto `IMPLEMENTATION_PLAN` o `DEVELOPMENT_PLAN` ya aprobado para el caso. Los pasos deben coincidir exactamente con un archivo JSON `ImplementationPlan` incluido en el manifiesto aprobado. El motor rechaza IDs duplicados, dependencias desconocidas y ciclos, y verifica que las tareas correspondan al mismo caso. `implemented` sólo registra un resultado declarado por el ejecutor y `verify` exige tarea y resultado verificados, más un usuario OS distinto. `status` revalida la aprobación del plan, su versión, hash, alcance y estado de las tareas; una corrección posterior vuelve incompleto el ledger. La prueba de independencia entre usuarios utiliza identidades simuladas; el flujo real de verificación de tareas, la extracción de pasos OpenSpec y QG-CASE siguen pendientes.

`acp architecture check BASE SOURCE TARGET --repo RUTA` evalúa reglas JSON versionadas en `.ai/architecture/rules.json` del commit destino. Cada regla identifica un glob de archivos Python y módulos que no pueden importarse. El Quality Gate de Merge Queue bloquea imports prohibidos, sintaxis no analizable y cambios de las propias reglas en el candidato. Si el proyecto no configura reglas, el resultado es `NOT_APPLICABLE`; esto no certifica la arquitectura. La cobertura se limita a imports Python estáticos en archivos modificados. Imports dinámicos, otros lenguajes, patrones de ejecución y cambios arquitectónicos materiales requieren analizadores o revisión autorizada adicionales.

`acp ai-pin create --session ID --resource RECURSO --repo RUTA` fija en `.acp/` la versión y SHA-256 del recurso publicado y sus dependencias transitivas. La sesión no cambia de versión automáticamente. `validate` y `check-use` vuelven a leer las declaraciones y el estado del registro; una revocación o deriva impide el uso mediante estas interfaces. El contexto de sesión muestra si los pins siguen vigentes y el preflight protegido los revalida. `acp ai-resource revoke` exige una autorización `ai.revoke` del Execution Gate y conserva evidencia de la revocación. La prueba positiva de revocación usa un token simulado; no existe todavía un registro multiversión por identificador ni interceptación obligatoria de la ejecución nativa de Claude Code, Codex o Copilot. Un agente que omita las interfaces controladas por ACP puede eludir estos checks salvo que el entorno aplique un gateway o sandbox externo.

## Ramas OT

La rama oficial es `<tipo>/OT-<n>`, por ejemplo `feature/OT-42`, y debe derivar de la rama destino configurada. El worktree de sesión deriva del commit de esa rama y usa una referencia separada `acp/OT-42/<sesión>/<tarea>`. El motor comprueba que el diff oficial frente al destino esté dentro del alcance declarado del caso. Esta comprobación no demuestra la procedencia de cambios copiados, cherry-picks o commits ajenos y no reemplaza las reglas del servidor Git.

## Quality Gates

`acp preflight --session ID --operation QG-PREFLIGHT` ejecuta diagnóstico de almacenamiento e identidad. `QG-CHANGE` añade workspace, tarea, intención y fencing. `QG-INTEGRATION` consulta el gate existente de Merge Queue. Las operaciones QG-COMMIT, QG-CASE, QG-PUBLISH, QG-RELEASE y QG-RUNTIME devuelven `UNVERIFIABLE` para su parte no implementada y bloquean. No existe una garantía general de que comandos externos al gateway respeten estos gates.

`acp control-plane status` distingue HEALTHY, DEGRADED, READ_ONLY y COORDINATION_LOST según almacenamiento y Project Watcher. Los gates protegidos de `acp preflight` fallan si no hay watcher vivo o si las garantías de locking del almacenamiento distribuido no se verificaron. El Project Watcher actual se ejecuta como proceso separado, pero un heartbeat del mismo host sólo se comprueba por PID y tiempo; esto no es una prueba criptográfica de identidad ni resuelve split-brain entre hosts.

## Namespaces y efectos externos

`acp namespace reserve|inspect|use|release` evita colisiones de identificadores mediante locks y generación de fencing en el almacenamiento local validado. No reutiliza automáticamente IDs publicados o liberados. Una reserva no autoriza modificar el recurso asociado. `acp external-operation prepare|begin|finish|unknown|reconcile|inspect` registra intención y resultado con clave de idempotencia. `begin` valida la autorización vigente mediante el Execution Gate; el ID registrado en `prepare` no basta. `UNKNOWN_OUTCOME` bloquea otra transición a ejecución. La reconciliación exige evidencia y puede hacerla una nueva instancia de la misma sesión lógica autenticada. El ledger no ejecuta la operación externa. Las integraciones externas no ofrecen exactamente una ejecución por este registro.

## Evidencia y límites

`python3 -m unittest discover -s tests -q` se ejecuta en un solo host macOS/APFS y un principal OS; el recuento y resultado de esta fase figuran en el informe final. La reserva de namespace se probó con dos procesos y sesiones lógicas, todavía bajo el mismo usuario. No se validaron usuarios OS distintos, Windows Server, NFS, SMB, Azure DevOps real, ni interruptibilidad de Claude Code, Codex o Copilot. El runtime de ACP sigue cargándose desde el árbol de trabajo modificable; QG-RUNTIME no debe usarse como autorización de promoción. El resto de R01–R27 permanece en la matriz con su estado real.
