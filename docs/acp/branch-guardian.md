# Branch Guardian y prevención de pérdida

Al crear un worktree, ACP registra rama de trabajo, rama destino, commit base, directorio Git común y hash de política. `WorkspaceManager.validate` comprueba esos valores antes de escrituras controladas y operaciones Git mediadas. `acp git integrity audit --workspace ID` detecta desviaciones, crea un incidente y marca el worktree `QUARANTINED`; no cambia HEAD ni borra archivos. La prueba `test_external_branch_change_is_quarantined_without_reset` cambia a detached HEAD desde Git externo y verifica la cuarentena y preservación de un archivo untracked.

`acp watch` inspecciona periódicamente los worktrees activos del principal OS actual y registra incidentes de desviación; no atribuye operaciones de otros usuarios a la sesión del watcher. La detección posterior no reemplaza controles de servidor.

`acp git sync --workspace ID --session ID --remote REMOTE` valida la rama, crea un checkpoint privado, hace fetch de la rama destino y simula el merge. Devuelve `PREFLIGHT_ONLY`; la aplicación del cambio requiere una operación posterior autorizada de Merge Queue. El gateway elimina variables `GIT_*` heredadas para sus subprocesos. `safe-commit` y `safe-push` consultan hooks y worktree, pero Git externo y `--no-verify` pueden eludir hooks locales. Se necesitan permisos OS o servicio Git mediado y protección del servidor para cumplimiento obligatorio.

Los checkpoints actuales preservan parches staged/unstaged y archivos untracked autorizados, incluidos binarios, y permiten dry-run y restauración sobre worktree limpio con el mismo HEAD. No incluyen archivos ignorados ni constituyen un respaldo externo. No se implementaron aún RPO/RTO, restauración de desastres ni cifrado verificable; no se promete pérdida cero.
