# R09: procedencia de artefactos binarios

`acp generated-artifact validate BASE SOURCE TARGET --session SESSION --repo REPO` inspecciona cambios que Git clasifica como binarios. Sin cambios binarios devuelve `NOT_APPLICABLE`. Si los hay, exige un registro para el candidato exacto, con hashes antes y después, generador, versión, propietario, hash de parámetros y hashes de las fuentes declaradas. Cuando el binario ya existía, exige un checkpoint verificable de la sesión con HEAD en `BASE`.

`acp generated-artifact record BASE SOURCE TARGET --session SESSION --repo REPO --generator NAME --generator-version VERSION --owner OWNER --parameters-sha256 HASH [--source-file PATH] [--checkpoint ID]` crea el registro. La Merge Queue comprueba el registro y exige revisión independiente del candidato binario, incluso si la política general de revisión está desactivada. La aprobación de la revisión sigue siendo un control separado.

Este control sólo cubre la ruta de integración mediada por ACP. Git puede tratar formatos binarios personalizados como texto. Los datos del generador y el hash de parámetros son declaraciones del autor; no prueban ejecución ni reproducibilidad. El checkpoint se verifica por integridad y referencia base, pero el motor todavía no demuestra que se creó antes de la modificación. No impide escrituras directas fuera del gateway ni sustituye ACL o protecciones del servidor Git.

Las pruebas locales cubren un binario nuevo, ausencia y alteración de procedencia, cambio de candidato y bloqueo de sobreescritura sin checkpoint. No se han probado todavía NFS/SMB, revisores de usuarios OS independientes ni generadores reales como Oracle Forms.
