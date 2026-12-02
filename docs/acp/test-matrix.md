# Matriz de pruebas

| Caso | Estado | Evidencia |
|---|---|---|
| Reclamo de tarea simultáneo, hilos y procesos | Probado mediante simulación | `tests/test_acp.py`, `tests/test_edge_cases.py` |
| Reserva simultánea y fencing vencido | Probado mediante simulación | `tests/test_acp.py`, `tests/test_edge_cases.py` |
| Publicación concurrente, deduplicación, desconexión | Probado mediante simulación | 50 mensajes y bandeja persistente |
| Expiración, versión incompatible, payload malformado | Probado mediante simulación | `tests/test_edge_cases.py` |
| Traversal y symlink | Probado mediante simulación | `tests/test_acp.py`, `tests/test_edge_cases.py` |
| Revisión con hash cambiado y recuperación | Probado mediante simulación | `tests/test_acp.py` |
| Suplantación de desarrollador | Probado mediante simulación | `tests/test_acp.py` |
| Hook Claude start/compact/end/resume | Probado mediante simulación | `tests/test_cli.py` |
| Hook Copilot start/end y reutilización | Probado mediante simulación | `tests/test_provider_hooks.py` |
| NFS/SMB/Windows/Linux | Pendiente | No hubo montaje ni host correspondiente |
| Conflicto Git en repositorio temporal | Probado mediante simulación | `tests/test_git.py` crea dos commits divergentes y detecta archivo U |
| CI, integración Git protegida y proveedor real | Pendiente | No hubo política CI ni sesiones externas autenticadas |
| Prompt injection, fallo de almacenamiento, saturación | Pendiente | Requieren pruebas adicionales |
| Worktree por sesión, clon, manifiesto y CAS | Probado mediante simulación | `tests/test_accc.py` |
| Locks jerárquicos, heartbeat vencido y conflicto | Probado mediante simulación | `tests/test_accc.py` |
| Negociación, semántica Python y merge CAS | Probado mediante simulación | `tests/test_accc.py` |
| Checkpoint y recuperación de untracked | Probado mediante simulación | `tests/test_accc.py` |
| Gobernanza deshabilitada, ámbito, ausencia y timeout | Probado mediante simulación | `tests/test_governance.py` |
| Multi-Eyes, autoaprobación, riesgo y hash | Probado mediante simulación | `tests/test_approvals.py` |
| Aprobación ligada a operación y alcance | Probado mediante simulación | `tests/test_approvals.py` |
| Usuarios OS independientes, aprobación humana, OpenSpec real | Pendiente | Entornos o mecanismos no disponibles |
| Rol QA, rutas protegidas y symlink | Probado mediante simulación | `tests/test_roles_ai_qa.py` |
| Runner unittest y defecto persistente | Probado mediante simulación | `tests/test_roles_ai_qa.py` |
| Ready/Done configurables | Probado mediante simulación | `tests/test_roles_ai_qa.py` |
| Declaración IA, reserva concurrente e integridad | Probado mediante simulación | `tests/test_roles_ai_qa.py` |
| Publicación IA con aprobadores OS independientes | Pendiente | Entorno multiusuario no disponible |
| Grafo de trazabilidad y transferencia aceptada | Probado mediante simulación | `tests/test_roles_ai_qa.py` |
| Autocertificación QA rechazada | Probado mediante simulación | `tests/test_roles_ai_qa.py` |
| Detached HEAD externo y cuarentena | Probado mediante simulación | `tests/test_accc.py` |
| Watcher detecta drift de rama | Probado mediante simulación | `tests/test_accc.py` |
| Fetch/sync con remoto local y checkpoint | Probado mediante simulación | `tests/test_accc.py` |
| Init dry-run e idempotencia, catálogo de 210 guardrails | Probado mediante simulación local | `tests/test_cli.py`, `tests/test_guardrail_registry.py` |

| Casos: membresía, declaración, sesión activa, alcance de tarea, DAG, conflictos y watcher | Probado con almacenamiento local; DAG con dos procesos; Git temporal con aprobación simulada | `tests/test_development_cases.py` |
| Cambio urgente y hotfix | Probado mediante simulación | `tests/test_emergency.py` |
| Mensaje persistente para usuario ausente | Probado mediante simulación | `tests/test_communication_presence.py` |
| Claim ONE entre procesos y ACK | Probado mediante simulación | `tests/test_communication_presence.py` |
| Presencia, heartbeat ligado al runtime y fallo progresivo | Probado mediante simulación | `tests/test_communication_presence.py` |
| Project Watcher sin agentes, liderazgo exclusivo y Session Watcher separado | Probado mediante simulación multiproceso local | `tests/test_watchers.py` |
| Benchmark 2, 5, 10, 25, 50 y 100 agentes simulados | Probado mediante simulación local | `docs/acp/benchmark-report-2026-12-01.md`; hilos y hasta 8 procesos |

Resultados negativos conservados: la primera corrida de `test_storage_security_and_context` detectó aceptación de `../escape`; se corrigió en `Storage.path` y la suite posterior pasó. La primera invocación de `session create` detectó rechazo del principal `uid:501` en `developer_id`; se corrigió para distinguir principal OS de identificadores de ruta. La primera corrida de 38 pruebas detectó que el caso de invalidación solicitaba aprobación después de cambiar el artefacto; el motor lo rechazó y el test se ajustó para solicitar antes del cambio. La primera prueba del guardián de tests no detectó `@pytest.mark.skip` sin paréntesis; se amplió el análisis AST para ese patrón.
