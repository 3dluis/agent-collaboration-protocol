---
name: acp-development-case-manager
description: Registrar y consultar casos de desarrollo ACP, su membresía, dependencias y recursos compartidos.
---
# Casos de desarrollo

Comprueba `acp doctor` y la sesión OS antes de crear un caso. Usa `acp case create --agent AGENT_ID --name NOMBRE --acceptance CRITERIO` o `acp case register --agent AGENT_ID --manifest caso.json` para una declaración versionada. Consulta `acp case list`, `inspect`, `member list`, `dependencies`, `report` y `conflicts` antes de asignar trabajo.

Inicia una sesión con `acp session start --agent-type TIPO --project PROYECTO --role ROL --case ID`. Una tarea distribuida del caso se crea con `acp task create --distributed --creator AGENT_ID --title TITULO --acceptance CRITERIO --case ID`. El motor valida membresía, rol y contexto activo. Las dependencias entre casos se añaden mediante `acp case dependencies ID --agent AGENT_ID --add OTRO_ID` y rechazan ciclos.

No infieras autoridad de la membresía. El alta de usuarios distintos exige una política administrativa protegida. La aprobación del plan requiere un token Multi-Eyes vinculado al hash del caso. Certificación QA, integración y cierre siguen bloqueados. Para ampliar el alcance en planificación usa `acp case expand`; revisa los conflictos persistentes y conserva el trabajo. Consulta [estado y límites](../../docs/acp/development-cases.md).
