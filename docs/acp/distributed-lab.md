# Laboratorio local y validación distribuida

`ACP_HOME` es una ruta absoluta configurable mediante variable de entorno. Los scripts no fijan nombres de cuenta, ruta, servidor ni proveedor Git. En el laboratorio, cada proceso debe ejecutarse bajo la cuenta OS real; modificar `USER` o `LOGNAME` no constituye otra identidad.

## Linux local, dos usuarios reales

En un host de pruebas aislado, un administrador ejecuta:

```sh
sudo bash lab/provision-linux.sh /srv/acp-lab acp-lab acp-lab-a acp-lab-b
```

El script crea las cuentas indicadas si faltan, un grupo compartido y el estado ACP. Revise previamente la ruta: el script aplica permisos al directorio indicado. No use cuentas ni datos de producción. Use el GID que imprime el script:

```sh
export ACP_HOME=/srv/acp-lab
export ACP_SHARED_GID=<gid-impreso>
sudo -u acp-lab-a -E python3 -m lab.multiuser_probe --agent-type CODEX --recipient-principal uid:<uid-de-acp-lab-b>
sudo -u acp-lab-b -E python3 -m lab.multiuser_probe --agent-type CLAUDE --expect-sender-principal uid:<uid-de-acp-lab-a>
sudo -u acp-lab-b -E python3 -m lab.multiuser_probe --agent-type COPILOT
```

Ejecute los procesos desde la raíz del repositorio, accesible en lectura a ambas cuentas. Obtenga los UID con `id -u CUENTA`. Compruebe que los JSON contienen principales distintos, IDs de sesión distintos y el mismo `sent_message_id` / `received_message_id`. Para probar concurrencia real, lance las sondas simultáneamente en terminales de ambas cuentas. Guarde la salida y el resultado de `acp doctor` como evidencia, junto a UID, GID, kernel, tipo de sistema de archivos y versión Git. El script no crea un agente Claude, Codex o Copilot real: sus etiquetas representan proveedores simulados.

## Windows Server

`lab/provision-windows.ps1` crea dos cuentas locales y un grupo, y establece una ACL sobre `ACP_HOME`. Requiere una consola elevada y contraseñas introducidas interactivamente. Ejemplo:

```powershell
.\lab\provision-windows.ps1 -AcpHome C:\acp-lab -Group acp-lab -UserA acp-lab-a -UserB acp-lab-b
```

Abra dos sesiones con esas cuentas, configure `$env:ACP_HOME`, ejecute `acp init` y `acp doctor`, y luego `python -m lab.multiuser_probe` con los parámetros equivalentes. El contrato de identidad Windows, las ACL y la atomicidad de archivos requieren prueba real en Windows; el laboratorio actual no la aporta.

## NFS y SMB / entorno compartido futuro

Monte el volumen mediante los procedimientos del administrador, configure el mismo `ACP_HOME` en cada equipo y ejecute `acp doctor` desde cada cuenta y host. ACP bloquea escrituras críticas en sistemas de archivos de red no verificados. Por ello, las pruebas de comunicación y concurrencia con NFS/SMB quedan pendientes hasta disponer de un servicio escritor autorizado o de garantías verificadas que permitan habilitarlo de forma segura. No fuerce `safe_writes` ni edite archivos de estado para pasar las pruebas.

## Git

Para proyectos nuevos, cree o seleccione `develop` antes de `acp init --target-branch develop`; la inicialización no cambia de rama. Cada caso `OT-<n>` tiene una rama oficial `feature/OT-<n>` o `hotfix/OT-<n>` creada mediante un procedimiento autorizado. Los worktrees de sesiones parten del commit de esa rama y usan ramas internas `acp/OT-<n>/<sesión>/<tarea>` (`acp workspace create --branch-kind hotfix`). Git no permite mantener a la vez una referencia `feature/OT-<n>` y otra `feature/OT-<n>/...`; por eso la rama interna usa el prefijo separado `acp/`. La configuración existente de este repositorio todavía apunta a `main`; ACP exige una decisión administrativa para cambiarla y la implementación no la ha alterado.

Azure DevOps es el proveedor remoto de referencia inicial. `acp merge submit-pr` crea una solicitud de integración tras validar la cola y comprobar que las [referencias remotas](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/refs/list?view=azure-devops-rest-7.1) coinciden con los commits examinados. Busca primero una [PR activa](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/pull-requests/get-pull-requests?view=azure-devops-rest-7.1) con el identificador de cola para recuperar reintentos y usa la [API de creación](https://learn.microsoft.com/en-us/rest/api/azure/devops/git/pull-requests/create?view=azure-devops-rest-7.1). No completa la PR ni actualiza referencias remotas; requiere las políticas de rama del servidor. Su contrato HTTP pasó pruebas con transporte simulado, pero no se ha probado contra Azure DevOps real. Otros proveedores siguen pendientes de adaptadores y pruebas específicas.

La CLI requiere `ACP_AZURE_DEVOPS_TOKEN` en el entorno de ejecución, sin escribirlo en `.acp` ni en el repositorio. Ejemplo: `acp merge submit-pr ID --agent AGENT_ID --organization ORG --project PROYECTO --repository REPO`. La rama origen debe estar publicada antes y los commits remotos deben coincidir exactamente con los de la cola. No habilite auto-complete para esta ruta hasta que exista revalidación remota del candidato y las políticas de servidor estén probadas.

## Evidencia y límites actuales

| Capacidad | Evidencia actual | Estado |
| --- | --- | --- |
| Mensaje persistente entre procesos y etiquetas Codex/Claude | `tests/test_multiuser_lab.py` | Simulación local, un usuario OS |
| Identidad resistente a `USER`/`LOGNAME` falsos | `tests/test_multiuser_lab.py` | Validado en el host local |
| Rama OT de hotfix aislada | `tests/test_development_cases.py` | Git local real |
| Dos cuentas OS independientes | Sonda y aprovisionamiento preparados | Pendiente de ejecución |
| Linux/Windows Server, NFS/SMB, equipos separados | Procedimiento preparado | Pendiente de entorno |
| Creación de PR Azure DevOps | `tests/test_azure_devops.py`, transporte simulado | Adaptador implementado; prueba real pendiente |
| Políticas y actualización remota Azure DevOps | Ninguna | Pendiente de pruebas reales; la CLI no completa PR |

La ACL de grupo del laboratorio permite modificar directamente archivos compartidos. No es una frontera de seguridad frente a un usuario malicioso con acceso de escritura al volumen. Un despliegue estricto deberá mediar las escrituras mediante un servicio con identidad propia y probar los controles del servidor Git y CI/CD. La ejecución de la sonda no demuestra aislamiento obligatorio entre usuarios.
