# Concurrencia y consistencia

Publicación: serializar JSON, escribir en `tmp`, `fsync`, crear hard link exclusivo al destino, sincronizar directorio. Una segunda publicación con el mismo nombre falla. Actualización mutable: `flock`/`msvcrt` por clave, reemplazo atómico y aumento de `revision`. El mutex no se borra al salir para evitar carreras por recreación del inode. Enlaces simbólicos en rutas ACP se rechazan.

`doctor` comprueba hard links exclusivos y mutex y rechaza NFS/SMB/CIFS/FUSE; no certifica todos los detalles de semántica del filesystem. La recuperación de temporales está disponible mediante `Storage.recover_tmp`. La expiración de un lease permite nueva adquisición con generación mayor; el propietario antiguo debe revalidar su fencing token antes de escribir.

La adquisición múltiple ordena recursos para evitar espera circular. No hay transacción distribuida entre archivos. Si un proceso cae entre publicar mensaje y marcador de idempotencia, puede quedar un mensaje publicado sin marcador; la recuperación automática de esa ventana está pendiente.
