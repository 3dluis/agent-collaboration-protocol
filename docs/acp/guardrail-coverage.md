# Cobertura del registro maestro

El catálogo contiene 210 identificadores: los 190 anteriores y GR-CAS-001..020. `.ai/guardrails/` contiene un manifiesto YAML por identificador. El registro conserva las declaraciones existentes y `acp init --upgrade` agrega las ausentes. La CLI expone `acp guardrail coverage`, `drift`, `evaluate` y solicitudes de excepción pendientes.

La presencia de un manifiesto indica declaración, no cumplimiento. A la fecha hay 9 validadores Python asociados al registro, incluidos membresía, rol y conflicto de casos, estado del almacenamiento, rama fijada y fencing; 201 entradas se clasifican `DECLARED_ONLY`. Sus resultados son `UNVERIFIABLE` ante evaluación. Un validador invocable por la CLI no demuestra cumplimiento frente a escrituras externas.

No existe una matriz completa de validadores técnicos, pruebas de evasión por guardrail, integración verificada con proveedores o políticas administrativas protegidas en todos los sistemas operativos. El informe operativo se genera durante `acp init` en `.acp/guardrails/coverage/latest.json`. El comando devuelve error si el proyecto no ha sido inicializado.
