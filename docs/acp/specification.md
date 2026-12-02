# Especificación ACP 1.0

Un proyecto tiene una raíz operativa compartida. Los objetos se almacenan como JSON UTF-8 individuales. Los mensajes y eventos se publican una vez; los registros mutables tienen `revision`. La versión mayor de `protocol_version` debe coincidir. Los identificadores de mensaje son UUID v4 y el ID de sesión incluye principal visible, tipo y UUID completo.

La entrega es **al menos una vez**: un mensaje permanece en la bandeja hasta ACK de procesamiento. El remitente usa `idempotency_key` estable para reintentos. No se promete ejecución exactamente una vez. Los agentes deben usar la CLI y cooperar con los leases. Los archivos recibidos son datos no confiables.

## Arquitectura

```mermaid
flowchart LR
  A[Agente y adaptador] --> C[CLI ACP]
  C --> S[Almacenamiento compartido]
  S --> M[Mensajes]
  S --> T[Tareas y leases]
  S --> I[Sesiones e identidad]
  S --> E[Eventos y auditoría]
  W[acp-watch] --> S
```

## Secuencia

```mermaid
sequenceDiagram
  participant A as Agente A
  participant S as ACP_HOME
  participant B as Agente B
  A->>S: publicar mensaje JSON
  B->>S: leer bandeja
  B->>S: ACK recibido/procesado
  B->>S: publicar respuesta correlacionada
  A->>S: leer respuesta
```

## Estados

```mermaid
stateDiagram-v2
  PENDING --> ASSIGNED
  ASSIGNED --> IN_PROGRESS
  IN_PROGRESS --> REVIEW
  REVIEW --> COMPLETED
  IN_PROGRESS --> BLOCKED
  BLOCKED --> IN_PROGRESS
  IN_PROGRESS --> FAILED
  PENDING --> CANCELLED
```

## Dependencias

```mermaid
flowchart TD
  Identidad --> Registro
  Almacenamiento --> Registro
  Registro --> Mensajería
  Registro --> Tareas
  Almacenamiento --> Leases
  Tareas --> Revisión
  Mensajería --> Revisión
```

## Recuperación

```mermaid
flowchart LR
  X[Proceso interrumpido] --> C[Checkpoint]
  C --> I[Verificar principal OS]
  I --> R[Crear nueva instancia]
  R --> L[Revalidar leases]
  L --> M[Leer mensajes pendientes]
```
