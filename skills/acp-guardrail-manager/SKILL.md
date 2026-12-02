---
name: acp-guardrail-manager
description: Consulta el catálogo versionado y modos de cumplimiento.
---
# acp-guardrail-manager

Responsabilidad: Consulta el catálogo versionado y modos de cumplimiento.

Activación: al preparar el proyecto o una operación Git relacionada. Use `acp init`, `acp guardrail`, `acp git branch`, `acp git integrity`, `acp git incident`, `acp git sync` y `acp checkpoint` según la operación. Todas las mutaciones del protocolo pasan por el motor Python.

Entradas: sesión, worktree, política y referencia Git. Salidas: JSON estructurado y evidencia persistente. Errores: rama desviada, permiso ausente, almacenamiento inseguro o checkpoint inválido. Dependencias: identidad ACP, WorkspaceManager, Git y auditoría. Finalización: preflight verificado o incidente registrado. No ejecute reset, clean, checkout correctivo ni force push; los hooks locales son cooperativos.
