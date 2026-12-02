---
name: acp-project-watcher
description: Supervisa de forma independiente presencia, colas y tareas de un proyecto ACP.
---
# acp-project-watcher

- Responsabilidad: conciliar el estado persistente del proyecto aun sin agentes conectados.
- Activación: servicio continuo en el servidor compartido o inspección `--once`.
- Comandos: `acp-watch`, `acp watch --scope project --once`.
- Entradas: `ACP_HOME` absoluto, política de presencia y almacenamiento validado.
- Salidas: estado `watchers/project.json`, eventos, incidentes y resumen de conciliación.
- Errores: segundo líder, almacenamiento incompatible o interrupción del servidor.
- Dependencias: Storage, Presence, ReliableMessages, Tasks y Event Bus.
- Finalización: el servicio se detiene limpiamente o el gestor lo reinicia después de un fallo.

No simula actividad de agente ni aprueba solicitudes por ausencia. Conserva worktrees y leases hasta su procedimiento autorizado.
