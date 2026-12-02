---
name: acp-git-command-gateway
description: Usa la pasarela Python para lecturas y fetch mediado.
---
# acp-git-command-gateway

Responsabilidad: Usa la pasarela Python para lecturas y fetch mediado.

Activación: al preparar el proyecto o una operación Git relacionada. Use `acp init`, `acp guardrail`, `acp git branch`, `acp git integrity`, `acp git incident`, `acp git sync` y `acp checkpoint` según la operación. Todas las mutaciones del protocolo pasan por el motor Python.

Entradas: sesión, worktree, política y referencia Git. Salidas: JSON estructurado y evidencia persistente. Errores: rama desviada, permiso ausente, almacenamiento inseguro o checkpoint inválido. Dependencias: identidad ACP, WorkspaceManager, Git y auditoría. Finalización: preflight verificado o incidente registrado. No ejecute reset, clean, checkout correctivo ni force push; los hooks locales son cooperativos.
