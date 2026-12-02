# Identidad y ciclo de sesiones

Jerarquía lógica: organización → proyecto → equipo → principal OS → agente → sesión → instancia de ejecución. El ID de sesión se genera una vez como `<OS_USER>-<AGENT_TYPE>-<UUID4_HEX>`; el sufijo completo tiene 128 bits. Las abreviaturas sirven solo para búsqueda inequívoca. Un proceso nuevo que reanuda una sesión conserva el ID y recibe nuevo `instance_id`.

El principal OS se deriva de UID efectivo y NSS en Unix o SID de token en Windows. El origen humano de una cuenta de servicio no es verificable sin delegación externa; `responsible_developer_verified=false`. La identidad de proveedor es metadato. Sesiones del mismo UID pueden operar unas sobre otras; el ID de sesión no es un secreto ni una credencial.

Estados: INITIALIZING, REGISTERED, AVAILABLE, BUSY, WAITING, BLOCKED, REVIEWING, SUSPENDED, STALE, DISCONNECTED, RECOVERING, TERMINATED. La CLI permite crear, listar, inspeccionar, marcar estado, suspender, reanudar, terminar, checkpoint y heartbeat. La reanudación rechaza una sesión activa reciente. El checkpoint privado se omite al listar sesiones de otro principal.
