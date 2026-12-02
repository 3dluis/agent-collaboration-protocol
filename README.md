# Agent Collaboration Protocol (ACP)

Implementación de referencia en Python 3.10+ para agentes cooperativos que comparten un sistema de archivos.

```sh
python3 -m acp init
python3 -m acp doctor
python3 -m acp session create --agent-type CODEX --project PROJECT01
python3 -m acp status
```

Configure `ACP_HOME` con una ruta absoluta igual para todos los procesos y worktrees. Sin esa variable se usa `.acp` junto al directorio Git común. En un servidor, configure permisos y, si varios usuarios de confianza comparten el directorio, `ACP_SHARED_GID`. Consulte [instalación](docs/acp/installation.md), [seguridad](docs/acp/security.md) y [estado real](docs/acp/compatibility.md).

ACCC añade [worktrees, Change Intent, leases jerárquicos, CAS y Merge Queue](docs/acp/accc.md). [Gobernanza](docs/acp/governance.md) y [Multi-Eyes](docs/acp/multi-eyes.md) son opcionales y fallan cerrados ante ausencia de autoridad o quórum.

[Roles y QA](docs/acp/role-qa.md) incorporan autorización por sesión, ejecución de suites detectadas y defectos persistentes. [Agent Resources as Code](docs/acp/ai-resources.md) separa las declaraciones versionadas `.ai/` del estado operativo `.acp/`.

[Bootstrap](docs/acp/bootstrap.md) describe `acp init` idempotente y el catálogo inicial de guardrails. [Branch Guardian](docs/acp/branch-guardian.md) documenta rama fijada, incidentes y sincronización con preflight no destructivo.

[Casos de desarrollo](docs/acp/development-cases.md) registra membresía, sesión activa, dependencias y conflictos. [Cobertura de guardrails](docs/acp/guardrail-coverage.md) distingue los 210 manifiestos declarados de los 9 validadores actualmente disponibles en el registro.

[Laboratorio local y validación distribuida](docs/acp/distributed-lab.md) contiene los scripts de aprovisionamiento Linux y Windows, la sonda de identidad y mensajería, y los criterios de evidencia para NFS/SMB y Azure DevOps. Las pruebas locales actuales no demuestran operación segura entre cuentas o equipos reales.

`acp merge submit-pr` dispone de un adaptador Azure DevOps 7.1 que valida los OID remotos y crea una PR activa para revisión; su transporte se ha probado con respuestas simuladas. No completa PR ni ha sido validado contra un servidor Azure DevOps real.
