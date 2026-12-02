# Supervisión independiente de ACP

```mermaid
flowchart LR
  A[Agente temporal] -->|heartbeat de runtime| P[Presencia de sesión]
  SW[Session Watcher] -->|estado propio| W[Watchers]
  PW[Project Watcher en servidor] -->|conciliación| P
  PW -->|rutas y leases vencidos| M[Mensajes persistentes]
  PW -->|tareas afectadas| T[Tareas e incidentes]
  PW -->|heartbeat propio| W
  M --> FS[(ACP_HOME compartido)]
  P --> FS
  T --> FS
```

`acp-watch` inicia el **Project Watcher** por defecto. También puede ejecutarse con `acp watch --scope project` o `bin/acp-project-watch`. El proceso debe permanecer en el servidor compartido mediante un gestor de servicios del sistema operativo. `ACP_HOME` debe ser absoluto y compartido por los worktrees. La instalación del paquete Python y el directorio de trabajo deben estar disponibles para la cuenta de servicio. El proceso no utiliza LLM ni servicios de mensajería externos.

`acp watch --scope session --session SESSION_ID --runtime-id RUNTIME_ID` supervisa una sesión concreta. Exige el principal OS dueño y el runtime vigente. Registra su propio heartbeat bajo `watchers/sessions/`; **no** emite heartbeat del agente. La sesión o su launcher debe proporcionar el heartbeat del runtime por separado. `bin/acp-session-watch SESSION_ID RUNTIME_ID` es un lanzador Bash. Para pruebas, `--once` ejecuta una conciliación y `--duration SEGUNDOS` acota el proceso.

El Project Watcher usa un lock no bloqueante del sistema operativo para impedir dos líderes locales. Publica `WATCHER_STARTED` y `WATCHER_RECOVERED`, actualiza `watchers/project.json`, concilia salud de sesiones, rutas de mensajes, leases de procesamiento vencidos, expiraciones del mensajero anterior y tareas que requieren recuperación. Observa las solicitudes de decisión pendientes sin aprobarlas. Si un Session Watcher deja de latir durante 90 segundos, lo marca `UNREACHABLE` sin alterar por ese hecho la salud del agente. Cuando todos los agentes están desconectados, los mensajes, decisiones, incidentes y tareas permanecen en `ACP_HOME` y el Project Watcher sigue trabajando mientras el servidor y el almacenamiento funcionen.

Ejemplo de unidad systemd, ajustando las rutas a la instalación real:

```ini
[Unit]
Description=ACP Project Watcher
After=network-online.target

[Service]
Type=simple
User=acp-service
WorkingDirectory=/srv/project
Environment=ACP_HOME=/srv/acp-state/project
ExecStart=/usr/bin/python3 -m acp watch --scope project --interval 5
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

La cuenta `acp-service` requiere permisos controlados sobre `ACP_HOME`. El lock `flock` o `msvcrt` solo es una garantía cuando `acp doctor` y pruebas reales sobre el sistema de archivos compartido confirman las primitivas; no se ha validado NFS/SMB. Un fallo de red puede hacer que una sesión parezca inaccesible, por lo que `LOST` no equivale a `CRASHED`. Los tiempos de 60/120/300 segundos para presencia y 90 segundos para Session Watcher son valores iniciales; deben medirse en el servidor objetivo. Las pruebas actuales usan procesos locales y tiempo acelerado, sin integración real con proveedores ni con un gestor de servicios.
