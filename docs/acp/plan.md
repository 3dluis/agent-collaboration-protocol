# Plan de implementación ACP

> Estado: en ejecución. Fuente: especificación del usuario, 1 de diciembre de 2026.

## Índice

| Fase | Sección | Dependencias | Entregable y aceptación | Skill aplicable |
|---|---|---|---|---|
| 1 | Diseño | ninguna | Arquitectura y límites documentados | writing-plans |
| 2 | Contratos | 1 | Esquemas versionados y layout | writing-plans |
| 3 | CLI y almacenamiento | 2 | Publicación atómica y doctor | test-driven-development |
| 4 | Registro | 3 | Identidades y heartbeats | test-driven-development |
| 5 | Mensajería | 3,4 | Entrega persistente, ACK e idempotencia | test-driven-development |
| 6 | Tareas | 3,4 | Reclamación única y transiciones | test-driven-development |
| 7 | Reservas | 3,4 | Lease y fencing verificables | test-driven-development |
| 8 | Contexto | 3 | Índice incremental y decisiones | test-driven-development |
| 9 | Git | 3,7 | Worktrees y comprobaciones seguras | using-git-worktrees |
| 10 | Revisión y conflictos | 5,6,9 | Revisión ligada a hash y negociación | test-driven-development |
| 11 | Recuperación | 4-10 | Checkpoint y reanudación | test-driven-development |
| 12 | Watch y dashboard | 4-11 | Polling y vista sin LLM | test-driven-development |
| 13 | Adaptadores | 3-12 | Instrucciones comunes por proveedor | verification-before-completion |
| 14 | Seguridad y auditoría | 3-13 | Control de acceso y verificación | test-driven-development |
| 15 | Pruebas y benchmark | 3-14 | Suite y medidas 2/5/10/25/50/100 | verification-before-completion |
| 16 | Documentación | todas | Manuales, matrices, evidencia y riesgos | verification-before-completion |
| 17 | Identidad y sesiones | 3-5 | Identidad OS, ID estable, instancias, enrutamiento | test-driven-development |
| 18 | ACCC: aislamiento e intención | 3,4,9,17 | Worktrees por sesión y manifiestos de impacto | test-driven-development |
| 19 | ACCC: concurrencia | 7,18 | Jerarquía, matriz de modos, fencing y CAS | test-driven-development |
| 20 | ACCC: semántica y negociación | 5,8,10,19 | Analizadores, conflictos y propuestas acotadas | test-driven-development |
| 21 | ACCC: integración | 9,10,18-20 | Cola persistente y quality gate sobre Git | test-driven-development |
| 22 | ACCC: recuperación y cumplimiento | 11,18-21 | Checkpoints, hooks Git y pruebas de fallos | verification-before-completion |
| 23 | Gobernanza: política y autoridad | 4,17 | Configuración, jerarquía y resolución determinista | test-driven-development |
| 24 | Gobernanza: decisiones y delegación | 5,6,23 | Solicitudes persistentes, delegaciones y aprobaciones | test-driven-development |
| 25 | Gobernanza: espera y escalamiento | 11,12,24 | Watcher, timeout sin aprobación y recuperación | test-driven-development |
| 26 | Gobernanza: seguridad y prueba | 14,23-25 | Pruebas concurrentes, auditoría y límites de autoridad | verification-before-completion |
| 27 | Multi-Eyes: artefactos y riesgo | 23 | Manifiestos hash y riesgo no reducible por agente | test-driven-development |
| 28 | Multi-Eyes: quórum y ejecución | 24,27 | Votos independientes y execution gate fail-closed | test-driven-development |
| 29 | Multi-Eyes: integración | 21,25,28 | Quality gate, OpenSpec detectado y watcher | verification-before-completion |
| 30 | Roles y autorización | 17,28 | Roles efectivos, rutas y acciones verificadas en Python | test-driven-development |
| 31 | QA y defectos | 5,6,30 | Ejecución detectada, resultados y defectos persistentes | test-driven-development |
| 32 | Calidad y trazabilidad | 21,28,31 | Ready/Done, certificación y vínculos verificables | test-driven-development |
| 33 | AI Resources as Code | 18,28,30 | Declaraciones `.ai`, registro e índice | test-driven-development |
| 34 | Publicación y distribución IA | 21,28,33 | Dependencias, aprobación y adaptadores verificados | verification-before-completion |
| 35 | Branch Guardian | 18,21,22 | Rama fijada, detección y cuarentena sin reset | test-driven-development |
| 36 | Git Gateway y recuperación | 21,22,35 | Fetch y sync con checkpoint y preflight | test-driven-development |
| 37 | Bootstrap y guardrails | 3,14,30,33,35 | Init idempotente y catálogo declarativo | test-driven-development |
| 38 | Cambios de emergencia | 6,21,28,35 | Clasificación, preemption, fast gate y trazabilidad | test-driven-development |
| 39 | Comunicación persistente | 5,11,17 | Rutas para destinatarios ausentes, reclamos y ACK por etapa | test-driven-development |
| 40 | Presencia y fallos | 11,12,39 | Estado multidimensional, heartbeat ligado a runtime e incidentes | test-driven-development |
| 41 | Watchers por sesión y proyecto | 39,40 | Supervisor independiente, exclusión y recuperación sin LLM | test-driven-development |

## Diseño

Las fases 38 a 40 amplían el diseño: el mensaje nuevo se publica una vez en `messages/records`, con punteros de ruta e índice de entrega mutable por consumidor. La presencia tiene un registro autoritativo por sesión en `presence/sessions`; la salud no equivale a disponibilidad efectiva. Los monitores no liberan leases ni declaran `CRASHED` solo por falta de heartbeat.

Paquete Python de biblioteca estándar `acp`, ejecutable por `python -m acp`. La raíz operativa se fija mediante `ACP_HOME` absoluto y compartido; el CLI no infiere una raíz distinta en cada worktree. Contratos e instrucciones viven en Git; el estado operativo vive bajo `ACP_HOME` fuera de Git. Cada objeto se publica por archivo temporal, `fsync`, y enlace exclusivo de publicación. Los registros mutables usan un bloqueo del sistema operativo (`flock` o `msvcrt`) y versión; doctor prueba las primitivas y bloquea escrituras si fallan. Se asumen agentes cooperativos, sin prometer aislamiento entre procesos bajo el mismo UID ni atomicidad universal de NFS/SMB.

## Interfaces y pasos

1. `Storage(root).init(), publish(path,obj), read(path), mutate(path,fn)`; probar publicación concurrente, no sobrescritura, fallo de escritura y doctor.
2. `Registry.register/heartbeat/unregister/list`; probar sesiones simultáneas y suplantación.
3. `Messenger.send/inbox/ack`; probar deduplicación, desconexión, expiración, retry y concurrencia.
4. `Tasks.create/claim/transition`; probar reclamos simultáneos, dependencias y estados inválidos.
5. `Locks.acquire/renew/release`; probar exclusión, lease vencido, fencing y orden múltiple.
6. `Context.publish/search`, `GitCoordinator`, `Reviews`, `Conflicts`, `Sessions`, `Audit`; probar hashes, cambios posteriores y recuperación.
7. CLI completo y adaptadores; probar códigos de salida y JSON.
8. Benchmark y documentación; registrar fallos observados y correcciones.

En cada componente: test que falle, implementación mínima, test que pase, revisión de riesgo. Los commits quedan a cargo de la política Git del proyecto; no existe aún una rama base con commit.

## Seguimiento por fases

### Fase 1. Análisis y diseño
Inspeccionar repositorio, elegir raíz física común y límites de confianza. Entrega: `specification.md` y ADR. Aceptación: decisiones y riesgos explícitos. Skill: writing-plans.

### Fase 2. Contratos y estructura
Definir esquema JSON v1 y directorios. Depende de fase 1. Aceptación: schema parseable y layout creado. Skill: test-driven-development.

### Fase 3. CLI y almacenamiento
Implementar CLI JSON, publicación exclusiva, mutex y doctor. Depende de fase 2. Aceptación: pruebas de concurrencia y fallo de publicación. Skill: test-driven-development.

### Fase 4. Registro
Registrar principales OS, agentes, sesiones e instancias. Depende de fase 3. Aceptación: varios agentes simultáneos y rechazo de suplantación declarativa. Skill: test-driven-development.

### Fase 5. Mensajería
Implementar entrega, ACK, correlación, idempotencia y enrutamiento. Depende de fase 4. Aceptación: mensajes persistentes y deduplicados. Skill: test-driven-development.

### Fase 6. Tareas
Implementar creación, reclamación atómica, transiciones y dependencias. Depende de fase 4. Aceptación: un solo reclamante entre procesos. Skill: test-driven-development.

### Fase 7. Reservas
Implementar leases exclusivos/compartidos con fencing y ordenación. Depende de fase 3. Aceptación: exclusión y rechazo de lease vencido. Skill: test-driven-development.

### Fase 8. Contexto y decisiones
Publicar entradas indexadas y decisiones gobernadas. Depende de fase 3. Aceptación: búsqueda incremental y aprobación protegida. Skill: test-driven-development.

### Fase 9. Git
Registrar worktree y rama, detectar conflicto y preflight de integración. Depende de fases 3 y 7. Aceptación: conflicto real detectado sin operación destructiva. Skill: using-git-worktrees.

### Fase 10. Revisión y conflictos
Revisiones ligadas a hash y negociación entre partes. Depende de fases 5, 6 y 9. Aceptación: aprobación inválida tras cambio de hash. Skill: test-driven-development.

### Fase 11. Recuperación
Checkpoint, reanudación y nueva instancia. Depende de fase 4. Aceptación: ID de sesión persistente. Skill: test-driven-development.

### Fase 12. Watch y dashboard
Polling incremental, heartbeat y vista de dependencias/eventos. Depende de fases 4 a 11. Aceptación: funcionamiento sin LLM. Skill: test-driven-development.

### Fase 13. Adaptadores
Instrucciones comunes y hooks verificados. Depende de fase 12. Aceptación: prueba nativa de cada proveedor disponible. Skill: verification-before-completion.

### Fase 14. Seguridad y auditoría
Validar principal, roles, rutas, tamaño y hashes. Depende de fases 3 a 13. Aceptación: pruebas de suplantación y tampering. Skill: test-driven-development.

### Fase 15. Pruebas y benchmark
Ejecutar suite y cargas 2/5/10/25/50/100. Depende de todas las fases de código. Aceptación: métricas persistidas y limitaciones de simulación. Skill: verification-before-completion.

### Fase 16. Documentación
Publicar manuales, matrices, resultados negativos y riesgos. Depende de todas las fases. Aceptación: cada afirmación de compatibilidad tiene evidencia. Skill: verification-before-completion.

### Fase 17. Identidad y sesiones
Identidad OS, ID estable, jerarquía, enrutamiento y hook nativo cuando exista. Depende de fases 3 a 5. Aceptación: misma sesión después de compactación, recuperación y nueva instancia. Skill: test-driven-development.

### Fase 18. ACCC aislamiento e intención
Registrar worktree por sesión y tarea; prohibir rama protegida. Publicar manifiesto y comparar solapamientos. Criterio: dos sesiones nunca comparten worktree editable. Skill: test-driven-development.

### Fase 19. ACCC concurrencia
Canonicalizar recursos, aplicar matriz y locks jerárquicos bajo mutex global; validar fencing en escritura CAS. Criterio: reservas incompatibles y escritura stale rechazadas entre procesos. Skill: test-driven-development.

### Fase 20. ACCC semántica y negociación
Analizar Python AST y contratos JSON; elevar idiomas ambiguos a granularidad conservadora; comunicar conflictos por ACP. Criterio: cambios incompatibles detectados y propuestas trazables. Skill: test-driven-development.

### Fase 21. ACCC integración
Encolar cambiosets por rama destino, verificar commit destino/revisión/impacto y ejecutar compare-and-swap de referencia Git solo con autorización. Criterio: destino cambiado invalida candidato. Skill: test-driven-development.

### Fase 22. ACCC recuperación y cumplimiento
Crear checkpoint antes de operación crítica, restaurar solo con dry-run y autorización, instalar hooks Git de validación donde sea posible. Criterio: trabajo previo preservado y pruebas de fallo. Skill: verification-before-completion.

### Fase 23. Gobernanza: política y autoridad
Leer configuración versionada, verificar ciclos y calcular autoridad por ámbito/riesgo sin herencia implícita. Criterio: deny-by-default y modo DISABLED funcional. Skill: test-driven-development.

### Fase 24. Gobernanza: decisiones y delegación
Persistir solicitudes, reclamar, delegar solo autoridad efectiva y votar por principal OS distinto. Criterio: resoluciones contradictorias rechazadas entre procesos. Skill: test-driven-development.

### Fase 25. Gobernanza: espera y escalamiento
Watcher sin LLM, timeout sin aprobación, checkpoint de tareas y enrutamiento a ausentes. Criterio: solicitud recuperable tras reinicio. Skill: test-driven-development.

### Fase 26. Gobernanza: seguridad y prueba
Auditar cambios, impedir autoaprobación y exigir atestación humana externa para políticas HUMAN_REQUIRED. Criterio: pruebas de suplantación y revocación. Skill: verification-before-completion.

### Fase 27. Multi-Eyes: artefactos y riesgo
Crear manifiesto canónico SHA-256, detectar OpenSpec real y clasificar riesgo con piso de política. Criterio: cambio material invalida hash. Skill: test-driven-development.

### Fase 28. Multi-Eyes: quórum y ejecución
Contar principales OS distintos, maker-checker, votos y autorización limitada por alcance. Criterio: dos sesiones de un usuario no satisfacen Four-Eyes. Skill: test-driven-development.

### Fase 29. Multi-Eyes: integración
Vincular execution gate a tareas y merge queue, documentar límites de hooks y proveedor. Criterio: operación protegida falla cerrada con hash/candidato obsoleto. Skill: verification-before-completion.

### Fase 30. Roles y autorización
Vincular rol efectivo al principal OS al crear sesión y comprobar acciones/rutas en escritura CAS. Criterio: QA autorizada para test y denegada para producción. Skill: test-driven-development.

### Fase 31. QA y defectos
Detectar frameworks reales, ejecutar suites permitidas y persistir defectos con retesting. Criterio: resultados y estados recuperables. Skill: test-driven-development.

### Fase 32. Calidad y trazabilidad
Definir barreras Ready/Done y certificación sobre commit exacto; relacionar requisitos, tareas, tests y defectos. Criterio: integración bloqueada sin evidencia exigida. Skill: test-driven-development.

### Fase 33. Agent Resources as Code
Validar declaraciones por kind, reservar identificadores, mantener índices y verificar hashes. Criterio: concurrencia y duplicados rechazados. Skill: test-driven-development.

### Fase 34. Publicación y distribución IA
Vincular publicación al artefacto aprobado, verificar dependencias y compilar sólo adaptadores comprobados. Criterio: recurso no aprobado permanece inactivo. Skill: verification-before-completion.

### Fase 35. Branch Guardian
Fijar política y rama por worktree; detectar cambios externos y cuarentenar sin restauración automática. Criterio: un detached HEAD invalida operaciones controladas. Skill: test-driven-development.

### Fase 36. Git Gateway y recuperación
Mediar fetch y sync con checkpoint y simulación, dejando aplicación a Merge Queue. Criterio: HEAD y archivos locales permanecen tras preflight. Skill: test-driven-development.

### Fase 37. Bootstrap y guardrails
Inventariar proyecto, ofrecer dry-run, crear `.ai` y `.acp` sin sobrescritura y sembrar catálogo veraz. Criterio: segunda ejecución no cambia configuración. Skill: test-driven-development.

### Fase 38. Cambios de emergencia
Clasificar riesgo y urgencia por separado, aislar hotfix, preservar preemption y exigir gate proporcional. Criterio: riesgo alto no evita QA ni Multi-Eyes. Skill: test-driven-development. Estado: probado en simulación parcial; faltan integraciones humanas reales.

### Fase 39. Comunicación persistente
Publicar mensaje canónico, rutas para usuario ausente, claim por consumidor y ACK por etapa. Criterio: un consumidor en entrega ONE; el pendiente sobrevive al cierre de sesión. Skill: test-driven-development. Estado: probado en simulación parcial; faltan retry, DLQ y replay.

### Fase 40. Presencia y fallos
Registrar dimensiones independientes, atar heartbeat al runtime vigente, conciliar por umbrales y preservar trabajo al perder contacto. Criterio: runtime obsoleto rechazado y tarea marcada para recuperación sin liberar leases. Skill: test-driven-development. Estado: probado en simulación parcial; faltan pruebas de red y usuarios reales.

### Fase 41. Watchers por sesión y proyecto
Separar monitor de runtime y monitor de proyecto; ejecutar el segundo como proceso Python del servidor con exclusión OS, heartbeat propio y conciliación después del cierre de todos los agentes. Criterio: pendientes sobreviven sin sesiones, dos Project Watchers no lideran simultáneamente y el watcher no suplanta heartbeat del agente. Skill: test-driven-development. Estado: probado con procesos locales; falta despliegue real en servidor y ensayos NFS/SMB.

### Fase 42. Asignación distribuida y supervisión
Persistir tareas, rutas y aceptación con epoch de ejecución; aplicar autoridad por usuario y sesión. Criterio: una tarea offline reaparece en sesión nueva y dos consumidores no la aceptan. Estado: modalidad USER y SESSION local probada; asignación positiva entre usuarios requiere política administrativa y ensayo multiusuario.

### Fase 43. Instrucciones y directivas
Persistir instrucción, recepción, vigencia, contradicción y revocación; resolver alcance sin permisos implícitos. Criterio: una instrucción revocada desaparece del conjunto efectivo. Estado: ADVISORY y REQUESTED probadas localmente; MANDATORY y directivas protegidas pendientes de Authority Resolver.

### Fase 44. Registro maestro de guardrails
Versionar manifiestos individuales, validar deriva y medir cobertura real por control. Criterio: declarar, validar y evaluar sin atribuir cumplimiento a controles sin validador. Estado: 210 identificadores declarados, 9 validadores disponibles; 201 controles declarativos sin validación técnica individual.

### Fase 45. Casos de desarrollo
Registrar DevelopmentCase, membresía, sesión activa y DAG entre casos. Criterio: rechazo de acceso sin membresía y de ciclos, tareas vinculadas al caso activo. Estado: núcleo local, canal, conflictos, declaración, worktree y changeset probados; inicio de tarea sujeto a aprobación, comunicación transversal, QA y ejecución de integración de casos pendientes.

### Fase 46. Integración y ensayos distribuidos pendientes
Conectar Authority Resolver, Multi-Eyes, QA, Merge Queue y controles del servidor Git con casos, tareas e instrucciones; probar varios usuarios y hosts reales, NFS/SMB y proveedores. Criterio: cada capacidad declarada cuenta con evidencia de integración y evasión en su entorno.

### Fase 47. Laboratorio portable y proveedor Git inicial
Ejecutar sondas bajo cuentas OS independientes en Linux y Windows, comprobar identidad, ACL, comunicación offline y concurrencia. Para casos OT, crear ramas aisladas con prefijo feature u hotfix y destino develop en proyectos configurados para ello. Implementar adaptador Azure DevOps y probar PR y políticas de rama contra una instancia real; mantener interfaces para otros proveedores. Criterio: separar evidencia local de procesos, usuarios OS reales y hosts distribuidos. Estado: sondas y scripts preparados, rama OT validada con Git local, adaptador PR probado con transporte HTTP simulado, 97 pruebas locales superadas; pruebas de cuentas distintas, Windows, NFS/SMB y Azure DevOps real pendientes.

El índice de rangos de líneas se genera con `python3 docs/acp/make-plan-index.py` en `plan-index.json`.

### Fase 48. CIRP: auditoría y vectores de contexto
Matriz individual R01–R27 en `cirp-risk-matrix.json`. Vectores de proyecto con dependencias selectivas, generación de políticas y autoridad, revalidación en workspaces y conciliación del Project Watcher. El preflight consulta la salud observada del control plane. Estado: prueba local; dependencias no declaradas, split-brain y almacenamiento distribuido pendientes.

### Fase 49. CIRP: preflight y procedencia OT
`acp preflight` ofrece ocho nombres de Quality Gate; QG-PREFLIGHT, QG-CHANGE y QG-INTEGRATION ejecutan comprobaciones parciales. Las otras operaciones devuelven UNVERIFIABLE y bloquean. La rama oficial OT es `feature/OT-<n>` o `hotfix/OT-<n>` y las ramas de sesión usan `acp/OT-<n>/...`. Estado: prueba local.

### Fase 50. CIRP: identificadores y operaciones externas
Reservas de namespaces con lock y fencing; ledger PREPARED→EXECUTING→CONFIRMED/FAILED/UNKNOWN_OUTCOME→RECONCILED. Un resultado incierto bloquea el reintento automático. Estado: prueba local; gateways externos y NFS/SMB pendientes.

### Fase 51. CIRP: mitigaciones transversales restantes
Implementar R09, R12, R14–R16, R18, R20–R22, R24–R25 y R27 según la matriz, enlazar los validadores al preflight y a los quality gates. R02 ejecuta reglas de imports Python en Merge Queue, sin cobertura para imports dinámicos ni otros lenguajes. R04 tiene un ledger de pasos ligado al plan JSON aprobado y tareas del caso, aún sin extracción OpenSpec ni QG-CASE completo. R05 tiene catálogo manual de capacidades; R06 tiene snapshot declarativo y análisis Python estático; R07 coordina planes de migración y leases sin ejecutar DDL; R08 exige evaluación ligada al candidato para cambios de manifiestos y lockfiles en Merge Queue, sin análisis automático de licencias o vulnerabilidades; R10 captura fingerprints locales y los revalida en certificación QA, sin medir todavía las tecnologías externas declaradas; R11 fija recursos IA publicados por sesión y revalida revocaciones en rutas controladas, sin interceptación nativa de proveedores; R17 bloquea eliminaciones de archivos registrados en Merge Queue; R26 comprueba propiedad declarada en preflight e integración. Faltan rutas de deprecación y cambio de propietario autorizadas, conectores DB, análisis de símbolos y notificaciones automáticas. Cada control requiere prueba de evasión, concurrencia e integración antes de atribuir cumplimiento. Estado: parcial.

### Fase 52. CIRP: validación distribuida
R12 ya registra interpretaciones estructuradas por sesión, compara afirmaciones y persiste discrepancias para revisión. La comparación textual no resuelve equivalencia semántica y aún falta vincular los conflictos a QG-CASE y a decisiones de autoridad. La referencia a R12 en la fase 51 conserva esa brecha de integración.

R09 inspecciona binarios detectados por Git, vincula procedencia a los commits exactos y requiere checkpoint para sobreescrituras y revisión independiente en la Merge Queue. Faltan detección de formatos propios, comprobación de generadores y barrera previa a la escritura. Consultar [R09](generated-artifacts.md).

Ejecutar pruebas con usuarios OS independientes, Linux/Windows, NFS/SMB, Azure DevOps y cada proveedor de agente. Mantener evidencia separada de simulaciones locales. Estado: pendiente de entorno.
