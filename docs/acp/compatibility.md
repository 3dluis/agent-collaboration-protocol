# Compatibilidad y estado

| Componente | Estado | Evidencia |
|---|---|---|
| Python CLI en macOS/APFS | Probado mediante simulación | `unittest` y benchmark local |
| Dos agentes simulados concurrentes | Probado mediante simulación | Reclamo, lease y mensajes |
| 5/10/25/50/100 agentes simulados | Probado mediante simulación | `bench/benchmark.py` |
| Codex real | Implementado sin probar | `AGENTS.md`, launcher explícito |
| Hook Claude Code | Probado mediante simulación | `SessionStart`/`SessionEnd` con JSON de prueba; sin sesión real |
| Claude Code real | Implementado sin probar | `CLAUDE.md`, hook; sin ejecución nativa observada |
| Hook GitHub Copilot CLI | Probado mediante simulación | `sessionStart`/`sessionEnd` con JSON de prueba; sin CLI nativa |
| GitHub Copilot real | Implementado sin probar | Instrucciones y hook CLI; sin ejecución nativa observada |
| Windows/PowerShell | Implementado sin probar | SID y launcher; sin CI Windows |
| Linux/ext4 | Implementado sin probar | Código `fcntl`; sin CI Linux |
| NFS/SMB | Pendiente | `doctor` bloquea escrituras |
| Azure DevOps PR API 7.1 | Contrato probado con transporte simulado | `tests/test_azure_devops.py`; falta servidor, credenciales y políticas reales |
| Integración Git/CI real | Pendiente | Merge Queue local y creación de PR; sin validación de servidor/CI |
| Aislamiento entre usuarios hostiles | Pendiente | Se requiere broker/firmas |
| ACCC local en macOS/APFS | Probado mediante simulación | Worktrees/clones temporales, CAS y cola local |
| Gobernanza opcional | Probado mediante simulación | Matriz por ámbito, solicitudes y watcher de plazos |
| Four-Eyes entre usuarios reales | Pendiente | Solo se probó la función de quórum con principales simulados |
| Aprobación humana | Pendiente | El motor rechaza votos HUMAN sin atestación externa |
| OpenSpec | Implementado sin probar | Detector informa ausencia en este repositorio |
| QA `unittest` local | Probado mediante simulación | Ejecución real de suite temporal; agente QA simulado |
| QA `pytest` | Implementado sin probar | Adaptador disponible si el proyecto lo declara |
| Playwright | Pendiente | Se detecta configuración; runner bloqueado |
| Agent Resources as Code | Probado mediante simulación | Declaraciones JSON, IDs y hashes en repo temporal |
| Compilación nativa Codex/Claude/Copilot | Pendiente | No se generan configuraciones nativas desde `.ai` |
| Branch Guardian en macOS/APFS | Probado mediante simulación | Cambio externo de HEAD en worktree temporal |
| Bootstrap macOS/APFS | Probado mediante simulación | Dry-run y adopción de repo temporal |
| Backup externo y desastre | Pendiente | No hay destino externo ni restauración probada |

No hay evidencia de sesiones reales de proveedores en esta ejecución. Las pruebas simulan agentes mediante procesos/hilos Python y no deben citarse como integración real.

Referencias de capacidad: [hooks de Copilot CLI](https://docs.github.com/en/copilot/reference/hooks-reference) documenta `sessionStart`, `sessionEnd` y diferencias con Copilot cloud; [hooks de Claude Code](https://code.claude.com/docs/en/hooks) documenta su ciclo de vida. Los hooks de repositorio no constituyen una barrera de seguridad obligatoria: el proveedor puede deshabilitarlos o no ejecutarlos en ciertas superficies. Las políticas administradas, permisos OS y validación del servidor Git deben cerrar esa brecha en un despliegue real.
