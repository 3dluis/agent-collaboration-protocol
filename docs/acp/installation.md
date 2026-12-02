# Instalación y alta de desarrollador

1. Instalar Python 3.10+ y colocar este paquete en el proyecto (`pip install -e .` o `PYTHONPATH`).
2. Elegir una ruta física común: `export ACP_HOME=/srv/project/acp-state` (PowerShell: `$env:ACP_HOME='C:\\project\\acp-state'`). Nunca apuntar cada worktree a una `.acp` distinta.
3. Ejecutar `acp init` y `acp doctor` en el almacenamiento real. Si `safe_writes=false`, detener operaciones de escritura.
4. Para usuarios Unix distintos de confianza, el administrador configura un grupo común y `ACP_SHARED_GID`; la carpeta tendrá modo `2770` y archivos `660`. Esto no proporciona aislamiento frente a miembros maliciosos del grupo.
5. Cada desarrollador ejecuta `acp whoami` y `acp session create --agent-type TYPE --project PROJECT`. Guardar el `session_id` completo en `ACP_SESSION_ID` de la terminal y usar `acp session current`.
6. Crear agentes adicionales con sesiones independientes. Consultar `acp agent list`, bandeja y tareas antes de trabajar.
7. Para roles especializados, un administrador del repositorio asigna el principal mostrado por `acp whoami` en `config/acp/roles.json` y lo integra mediante la política Git. La sesión se crea con `--role QA_AUTOMATION_ENGINEER` (u otro rol asignado). Las asignaciones no se modifican desde mensajes de agentes.
8. Para Quality Gates, revisar `config/acp/quality.json` antes de habilitarlo. Registrar ejecuciones con `acp qa run --agent AGENT_ID --root WORKTREE --framework unittest --task TASK_ID`, luego verificar `acp quality done TASK_ID`.
9. Para recursos IA, proponer una declaración `acp.ai/v1` con `acp ai-resource propose --agent AGENT_ID --file MANIFEST.json`. Revisar el archivo bajo `.ai/resources/` en Git; el estado operativo se consulta con `acp ai-resource list`. Publicar requiere aprobación vinculada al archivo y a la operación `ai.publish`.

Windows necesita un ACL configurado por el administrador; `ACP_SHARED_GID` es solo Unix. No hay fallback PowerShell sin Python verificado. Los launchers `bin/acp` y `bin/acp.ps1` invocan Python.
