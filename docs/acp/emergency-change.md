# Cambios urgentes

El motor `acp/emergency` separa riesgo de urgencia, exige referencia base verificada para `HOTFIX`, `SECURITY_PATCH` y `ROLLBACK`, y crea un worktree independiente desde el commit afectado. `acp change` registra el cambio y su estado. La suspensión de una tarea crea un checkpoint del worktree, conserva sus modificaciones locales y marca la tarea `SUSPENDED`; la reanudación comprueba commit, dependencias y checkpoint. La cola de integración admite prioridad sin descartar elementos ordinarios.

La barrera rápida requiere pruebas focalizadas. Riesgo MEDIUM o superior requiere revisión independiente; HIGH o CRITICAL requiere certificación QA, aprobación Multi-Eyes y plan de rollback. Las pruebas diferidas se registran como obligaciones, nunca como superadas. `break glass` está deshabilitado de forma predeterminada y no exceptúa guardrails CORE.

`tests/test_emergency.py` cubre clasificación, worktree de hotfix, preemption y quality gate mediante simulación local. Aprobaciones humanas reales, propagación entre ramas remotas, fallos de almacenamiento y despliegues siguen pendientes de integración verificable.
