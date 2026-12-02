# Comunicación y presencia de sesiones

## Estado implementado

`acp session start` registra sesión, agente y presencia; `acp session context SESSION --resume` produce un resumen operativo; `acp session end` crea checkpoints de workspaces activos, termina la sesión y marca la presencia `OFFLINE`. `acp communication send --sender AGENT --to-user PRINCIPAL --type QUERY --payload '{}'` conserva mensajes dirigidos a un usuario ausente. `acp communication inbox|claim|ack` ofrece reclamos con lease y ACK por etapa. `acp communication reconcile` restaura punteros de ruta ausentes.

El documento de mensaje es inmutable. La entrega `ALL` mantiene estado por agente; `ONE` usa un único estado de procesamiento. El ACK de procesamiento requiere un lease vigente. Tras cinco leases agotados se registra dead letter; no se borra el mensaje original. `acp event replay SESSION --advance` conserva un cursor para eventos de esa sesión. Se garantiza entrega al menos una vez dentro de las primitivas verificadas por `acp doctor`; los consumidores deben hacer idempotentes sus efectos.

`acp presence list`, `acp availability set`, `acp heartbeat send` y `acp presence reconcile` exponen conexión, ciclo de vida, actividad, disponibilidad, salud y capacidad por separado. `acp human-availability set` registra una declaración humana explícita, independiente de los procesos; sin declaración retorna `UNKNOWN`. `SUSPECTED`, `UNREACHABLE` y `LOST` se derivan de umbrales; un heartbeat perdido no prueba que el agente haya muerto. Cuando se marca `LOST`, ACP conserva worktree, mensajes y leases, registra incidente y marca tareas activas con `recovery_state=RECOVERY_REQUIRED`.

## Límites operativos

El PID de una invocación corta de CLI no identifica un proceso LLM persistente. El watcher ejecuta conciliación, pero no convierte su propio latido en disponibilidad del agente. El runtime UUID se compara con la sesión vigente, aunque procesos con el mismo UID y acceso de escritura a `.acp` no están criptográficamente aislados. NFS, SMB, Windows, Linux y macOS distintos del host de prueba requieren ensayos propios de las primitivas. Las rutas nuevas de comunicación aún no están integradas con todos los productores del Messenger heredado; no se debe tratar las dos bandejas como una única cola autoritativa. No hay backoff ni jitter para reintentos, recuperación manual de DLQ, suscripciones generales ni notificaciones dirigidas completas. La detección de tareas huérfanas no reasigna trabajo automáticamente. `GR-COM` y `GR-PRE` son catálogo cooperativo, no garantía externa de cumplimiento.

## Evidencia

`tests/test_communication_presence.py` verifica entrega a una sesión nueva tras cerrar la anterior, idempotencia de envío, claim exclusivo entre dos procesos, ACK, agotamiento en dead letter, replay incremental, detección de alteración de mensaje, rechazo de runtime obsoleto, disponibilidad diferenciada, incidente `LOST`, tarea marcada para recuperación y notificación persistente. Pruebas de integración reales con proveedores, múltiples usuarios y almacenamiento de red: pendientes.
