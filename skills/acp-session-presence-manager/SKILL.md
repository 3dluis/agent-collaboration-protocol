---
name: acp-session-presence-manager
description: Consulta y supervisa presencia, disponibilidad y recuperación de sesiones ACP.
---
# acp-session-presence-manager

- Responsabilidad: distinguir conexión, ciclo de vida, actividad, disponibilidad, salud y capacidad; registrar incidentes sin descartar trabajo.
- Activación: al iniciar o recuperar sesión, antes de asignar trabajo y cuando falten heartbeats.
- Comandos: `acp presence list`, `acp presence reconcile`, `acp availability set`, `acp heartbeat send`, `acp notification inbox`.
- Entradas: sesión ACP, runtime vigente, identidad OS, política de umbrales.
- Salidas: registro autoritativo de presencia, incidentes y tareas que requieren recuperación.
- Errores: runtime obsoleto, identidad ajena, almacenamiento inseguro o política inválida.
- Dependencias: sesiones, tareas, eventos, almacenamiento y ACP Python Engine.
- Finalización: estado registrado y obligaciones pendientes notificadas.

El heartbeat del watcher no prueba disponibilidad de un modelo. Un lease no se libera solo por pérdida de contacto.
