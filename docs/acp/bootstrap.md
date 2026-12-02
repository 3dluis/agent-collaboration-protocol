# Bootstrap y guardrails iniciales

`acp init --dry-run` inventaría el repositorio y presenta un plan sin escribir. `acp init --profile standalone|collaborative|enterprise|strict|custom` crea los directorios operativos bajo `ACP_HOME`, directorios declarativos `.ai/`, `config/acp/project.json` y `.ai/guardrails/catalog.json` mediante creación exclusiva. Una segunda ejecución conserva los archivos existentes. `--repair` vuelve a crear sólo elementos faltantes. `--upgrade` añade manifiestos faltantes y actualiza únicamente los defaults generados que coinciden exactamente con su versión previa. `--adopt-existing` conserva los archivos de proveedores y los señala en el reporte. `--interactive` solicita perfil, proyecto, rama y ruta ACP en una terminal; sin TTY devuelve error explícito. Las respuestas pasan por las mismas validaciones que los flags.

`acp init --config project.yaml` acepta YAML o JSON con `apiVersion: acp.project/v1`, `kind: ACPProject` y los campos opcionales `profile`, `project`, `target_branch` y `acp_home`. Rechaza claves desconocidas, duplicadas, tags YAML ejecutables, archivos enlazados y documentos mayores de 64 KiB. La variable `ACP_HOME` prevalece sobre `acp_home` del archivo; los flags explícitos prevalecen sobre los demás campos. La rama destino se valida como nombre Git y no se hace `switch`. Ejemplo:

El contrato está en [acp-project-bootstrap-v1.schema.json](../../schemas/acp-project-bootstrap-v1.schema.json). El validador Python también exige que `acp_home` sea absoluto y usa `git check-ref-format` para la rama.

```yaml
apiVersion: acp.project/v1
kind: ACPProject
profile: collaborative
project: ejemplo
target_branch: develop
acp_home: /ruta/absoluta/compartida
```

El inventario registra rama, HEAD, presencia de configuraciones y hash del estado Git; no copia contenido del repositorio. El snapshot de bootstrap es metadato y **no** reemplaza un checkpoint recuperable o backup externo. Ninguna etapa hace switch, reset, clean ni sobrescribe configuraciones previas. Las etapas se serializan con mutex de ACP. Si se interrumpe, otra invocación puede crear los elementos faltantes.

El catálogo actual contiene 210 declaraciones en las familias GIT, COL, SEC, QA, GOV, AI, DATA, CHG, COM, PRE, TSK, INS, SUP y CAS. Se consultan con `acp guardrail list/inspect/effective`. Los registros declaran `COOPERATIVE` o `DETECT`; no se marca `ENFORCE` para controles que sólo operan dentro de ACP o dependen de hooks. `acp init --upgrade` añade identificadores ausentes sin sustituir los existentes. La cobertura técnica se detalla en [guardrail-coverage.md](guardrail-coverage.md).
