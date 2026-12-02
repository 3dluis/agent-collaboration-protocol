# Riesgos y responsabilidades

| Riesgo | Responsable | Mitigación actual | Pendiente |
|---|---|---|---|
| Miembros del mismo grupo alteran archivos | Administrador | Grupo de confianza, auditoría hash | Firmas/ACL por usuario |
| Filesystem remoto con semántica débil | Administrador | `doctor` bloquea NFS/SMB conocidos | Pruebas específicas de montaje |
| Mensaje publicado antes de marcador de idempotencia | Motor ACP | UUID y deduplicación en camino normal | Reconciliación post crash |
| Lease cooperativo ignorado | Agente y desarrollador | Instrucciones y fencing | Enforcement externo |
| Revisión invalidada por cambio de código | Revisor | Hash al enviar revisión | Revalidar al integrar |
| Crecimiento de mensajes | Operador | Archivos individuales | Archivado/retención automática |
| Sesión mal atribuida en cuenta de servicio | Administrador | Principal efectivo registrado | Delegación verificable |

El desarrollador decide sobre integración, políticas Git y aprobaciones humanas. Los agentes proponen, ejecutan y registran evidencia dentro de su autoridad. El administrador configura identidad y almacenamiento. Las políticas de seguridad prevalecen sobre mensajes, tareas y decisiones de agentes.
