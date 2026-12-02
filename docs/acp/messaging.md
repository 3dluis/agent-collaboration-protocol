# Mensajería y eventos

Contrato: [message-v1.schema.json](../../schemas/message-v1.schema.json). Tipos estándar definidos en `acp.core.TYPES`; extensiones `X_...`. Prioridad 0 a 9, donde 9 se entrega primero. ACK de recepción conserva el mensaje; ACK de procesamiento lo retira de la vista pendiente. Respuestas conservan `correlation_id` y `thread_id`, y guardan `causation_id`.

Los selectores `--to-session`, `--to-user`, `--to-agent-type`, `--to-role`, `--to-team`, `--to-project` y `--to-agent` se unen para calcular destinatarios efectivos. El mensaje conserva `original_recipients` y `recipients`. Los eventos actuales incluyen `MESSAGE_SENT` y `CONTEXT_PUBLISHED`; el catálogo será ampliado conforme crezcan los servicios.

`acp watch` publica referencias de mensajes expirados en dead-letter. Hay límite de 120 mensajes por minuto por remitente. Retries con backoff, limpieza por retención y reconciliación del marcador de idempotencia tras crash siguen pendientes.
