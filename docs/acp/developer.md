# Manual del desarrollador

Instale el paquete, establezca `ACP_HOME` absoluto y ejecute `acp doctor`. Cree una sesión por agente/terminal, conserve el ID completo en `ACP_SESSION_ID`, y consulte `acp status`. Use un worktree y rama independientes para cambios. Reclame tarea, adquiera lease, implemente, pruebe, publique contexto, solicite revisión y registre evidencia. Libere lease y checkpoint al terminar. Las tareas y locks se inspeccionan con `acp task list` y `acp lock list`.

Errores CLI: 0 éxito, 2 argumento o contrato inválido, 3 conflicto o no encontrado, 4 almacenamiento incompatible, 5 autorización. Todas las respuestas son JSON `{"ok":..., "data"|"error":...}`. `acp watch` emite líneas JSON.
