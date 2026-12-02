# Inventario verificable de entregables

Estados: Pendiente, Implementado sin probar, Probado mediante simulación, Probado mediante integración real, Validado. Ninguna fila se marca como integración real sin sesión nativa observada.

| Entregable | Estado | Evidencia o límite |
|---|---|---|
| Plan, índice de líneas, ADR y manuales | Implementado sin probar | Archivos en `docs/acp/`; revisión editorial externa pendiente |
| Layout `.acp`, publicación exclusiva y mutex | Probado mediante simulación | Suite local APFS, hilos y procesos |
| `doctor` en APFS | Probado mediante integración real | Ejecutado en APFS local; NFS/SMB bloqueados por tipo |
| Identidad OS Unix, agentes y sesiones | Probado mediante simulación | Suite y CLI; NSS/LDAP/AD no probados |
| SID Windows y PowerShell launcher | Implementado sin probar | Host Windows no disponible |
| Mensajes, ACK, correlación, selección y rate limit | Probado mediante simulación | Suite CLI y concurrencia |
| Cola dead-letter de expirados | Implementado sin probar | `sweep_expired`; falta prueba dedicada |
| Tareas, reclamo, dependencias y estados | Probado mediante simulación | Reclamo entre procesos |
| Leases, fencing y adquisición múltiple | Probado mediante simulación | Exclusión y expiración |
| Contexto indexado | Probado mediante simulación | Publicación y búsqueda por título |
| Git worktree y conflictos | Probado mediante simulación | Conflicto en repositorio temporal; política CI no probada |
| Revisión ligada a hash | Probado mediante simulación | Hash cambiante inválido |
| Negociación de conflictos | Implementado sin probar | Clase `Conflicts` |
| Checkpoint y recuperación | Probado mediante simulación | Suite y hook simulado |
| Dashboard JSON y watch polling | Implementado sin probar | CLI responde; carga/recuperación de watch pendiente |
| Hook Claude Code | Probado mediante simulación | Eventos JSON simulados; falta sesión autenticada |
| Codex y Copilot reales | Implementado sin probar | Instrucciones y hook Copilot CLI; falta sesión nativa |
| Hook Copilot CLI | Probado mediante simulación | `tests/test_provider_hooks.py` inicia, reutiliza y suspende sesión |
| Auditoría hash | Probado mediante simulación | Corrupción detectada en suite |
| Retención automática, firmas externas, ACL por usuario | Pendiente | Requieren diseño y entorno de despliegue |
| Benchmarks 2 a 100 simulados | Probado mediante simulación | `benchmark-results.json` |
| ACCC worktrees y clone explícito | Probado mediante simulación | Repositorios temporales en `tests/test_accc.py` |
| Manifiesto de impacto y CAS de archivo | Probado mediante simulación | Hash stale preserva contenido y crea conflicto |
| Locks jerárquicos y autoridad por heartbeat | Probado mediante simulación | Directorio/archivo, READ compartido, sesión stale |
| Detección semántica Python/JSON | Probado mediante simulación | AST y comparación de unidades; otros lenguajes UNKNOWN |
| Merge queue local fast-forward CAS | Probado mediante simulación | `update-ref` en rama temporal; OID destino cambiado bloqueado |
| Checkpoint de parches y untracked | Probado mediante simulación | Round trip en worktree temporal |
| Hooks Git | Probado mediante simulación | Hook guard invocado por tests; instalación nativa pendiente |
| Gobernanza por ámbitos y decisiones persistentes | Probado mediante simulación | `tests/test_governance.py`; config real por defecto DISABLED |
| Multi-Eyes por principal OS y piso de riesgo | Probado mediante simulación | `tests/test_approvals.py`; usuarios OS múltiples no disponibles |
| Aprobación humana verificable | Pendiente | Sin proveedor de atestación externa |
| OpenSpec | Implementado sin probar | Detector disponible; no hay OpenSpec en este repositorio |
| Adaptadores Git remotos y CI | Pendiente | Sin servidor/política de proveedor disponible |
| Roles QA y permisos en escritura CAS | Probado mediante simulación | `tests/test_roles_ai_qa.py`; sesión QA sólo escribe test |
| Runner unittest QA y defectos | Probado mediante simulación | Suite temporal ejecutada; defecto persistente |
| Barreras Ready/Done configurables | Probado mediante simulación | Reclamo sin aceptación bloqueado |
| Agent Resources as Code básico | Probado mediante simulación | Reserva concurrente, índice, hash y dependencias |
| Publicación IA vinculada a artefacto | Implementado sin probar | Requiere aprobación real de otro principal OS |
| Playwright y otros adaptadores QA | Pendiente | Detección de configuración solamente |
| Certificación QA, trazabilidad integral, compilador IA y evaluaciones | Pendiente | No hay implementación verificada |
| Vínculos explícitos de trazabilidad y handoff aceptado | Probado mediante simulación | `tests/test_roles_ai_qa.py`; sin integración OpenSpec automática |
| Certificación QA ligada a commit | Probado mediante simulación | Rechazo de autocertificación; certificación positiva multiusuario pendiente |
| Branch Guardian y cuarentena | Probado mediante simulación | Detached HEAD externo detectado; untracked preservado |
| Git sync de preflight | Probado mediante simulación | Remoto Git local, checkpoint y HEAD intacto |
| Bootstrap y 210 declaraciones de guardrails | Probado mediante simulación local | `tests/test_cli.py`, `tests/test_guardrail_registry.py`; sólo 3 validadores del registro disponibles |
| Cambio urgente, hotfix y suspensión con checkpoint | Probado mediante simulación | `tests/test_emergency.py`; aprobaciones humanas reales pendientes |
| Comunicación persistente por usuario, claim ONE y ACK | Probado mediante simulación | `tests/test_communication_presence.py`; retry y DLQ pendientes |
| Presencia multidimensional y fallo progresivo | Probado mediante simulación | `tests/test_communication_presence.py`; redes NFS/SMB y usuarios reales pendientes |
| Project Watcher y Session Watcher independientes | Probado mediante simulación | `tests/test_watchers.py`; dos procesos locales, sin servicio real desplegado |
| Benchmark local de comunicación y Project Watcher | Probado mediante simulación | `docs/acp/benchmark-report-2026-12-01.md`; una corrida por tamaño, APFS |
| Integración nativa de Codex, Claude y Copilot para presencia | Pendiente | No se ejecutaron sesiones reales de estos proveedores |

La aceptación de producción queda pendiente por integración real de proveedores, políticas Git/CI del proyecto, montaje compartido objetivo, validación entre usuarios OS distintos, aprobación humana verificable y pruebas Windows/Linux/NFS/SMB.
