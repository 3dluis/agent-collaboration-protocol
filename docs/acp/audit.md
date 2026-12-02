# Auditoría y gobierno

Cada evento de auditoría individual incluye agente, principal OS, desarrollador asociado, sesión, instancia, operación, fecha UTC, resultado y detalles. `acp audit verify` recalcula SHA-256 de cada registro. El registro es append-only a nivel de aplicación; administradores con escritura pueden alterarlo y recalcular hashes. Anclajes externos aún no implementados.

Jerarquía de autoridad: política de seguridad → desarrollador autorizado → decisión aprobada → asignación → propuesta. El motor no acepta `human_approved=true` sin atestación externa. Las decisiones arquitectónicas pueden publicarse como contexto; un flujo completo de aprobación humana aún está pendiente.
