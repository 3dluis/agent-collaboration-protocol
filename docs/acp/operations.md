# Operación, dashboard y recuperación

`acp dashboard` o `acp status` devuelve JSON con agentes, desarrolladores, sesiones, tareas, dependencias, mensajes pendientes, leases, conflictos, revisiones, estado Git, sesiones stale y últimos eventos. `acp watch` hace polling de eventos sin LLM e imprime líneas JSON. No despierta automáticamente sesiones de proveedores.

En una interrupción: `acp session inspect ID`; verificar el principal OS, Git, mensajes y leases; `acp session resume ID` solo si está suspendida/stale/desconectada; reacquirir leases vencidos; seguir desde checkpoint. `acp session checkpoint ID --data '{...}'` guarda estado resumido. No confiar exclusivamente en historial conversacional.

Los mensajes y auditoría crecen sin purga automática. Para retención, exportar un snapshot verificable y archivar bajo política humana; no eliminar archivos operativos mientras haya consumidores pendientes. Revisar `acp audit verify` regularmente y anclar hashes fuera del directorio si se necesita evidencia frente a administradores.
