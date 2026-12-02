---
name: acp-test-integrity-guardian
description: Revisa cambios de pruebas y evidencias para detectar manipulación.
---
# acp-test-integrity-guardian

Responsabilidad: Revisa cambios de pruebas y evidencias para detectar manipulación.

Activación: cuando la tarea requiera esta capacidad. Consulte el estado con `acp role check`, `acp qa`, `acp defect` o `acp ai-resource` según corresponda. Use exclusivamente el ACP Python Engine para mutar estado compartido.

Entradas: sesión, recurso, tarea y política aplicable. Salidas: JSON de la CLI y evidencia auditable. Errores: denegación de rol, conflicto de versión o falta de aprobación. Dependencias: identidad ACP, almacenamiento y, para publicación, execution gate. Finalización: estado verificado y registrado; no atribuya a este skill controles externos que no estén instalados.
