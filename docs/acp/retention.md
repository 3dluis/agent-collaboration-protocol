# Retención

No hay borrado automático. Mensajes y eventos se conservan para recuperación y trazabilidad; ACK de procesamiento afecta la vista pendiente, no elimina el original. `acp watch` marca expirados en dead-letter. Para archivar, verificar que todos los destinatarios procesaron o expiraron, crear snapshot con hashes y anclarlo externamente antes de mover archivos. Esta política requiere automatización y validación operativa antes de aplicarse en producción.
