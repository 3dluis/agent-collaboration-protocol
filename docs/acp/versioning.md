# Versionado y extensiones

`protocol_version` usa `MAJOR.MINOR`. Un receptor de versión 1 ignora campos adicionales y tipos de extensión `X_...` si no los entiende; rechaza otra versión mayor. Los esquemas versionados viven en `schemas/`. Cambios incompatibles exigen nueva versión mayor y migración explícita. Los archivos operativos no se versionan en Git.
