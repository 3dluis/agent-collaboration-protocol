---
name: acp-session-watcher
description: Observa una sesión ACP y registra la salud del watcher por separado.
---
# acp-session-watcher

- Responsabilidad: conciliar una sesión sin suplantar el heartbeat del agente.
- Activación: launcher de sesión con principal OS y runtime vigentes.
- Comandos: `acp watch --scope session --session SESSION_ID --runtime-id RUNTIME_ID`.
- Entradas: sesión, runtime y `ACP_HOME` compartido.
- Salidas: `watchers/sessions/SESSION_ID.json` y eventos de observación.
- Errores: runtime obsoleto, identidad ajena o segundo watcher de la misma sesión.
- Dependencias: identidad, sesiones, presencia y Storage.
- Finalización: al terminar la sesión o el proceso supervisor.

El proceso watcher no demuestra por sí solo que el modelo esté disponible.
