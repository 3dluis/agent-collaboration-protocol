# ACCC: concurrencia colaborativa

ACCC combina aislamiento físico, coordinación lógica, validación semántica e integración controlada. Su estado vive en `ACP_HOME`; `config/acp/integration.json` es política versionada en Git. El motor conserva trabajo staged, unstaged y untracked, y no usa `reset --hard`, `clean` ni force push.

```mermaid
flowchart LR
  S[Sesión OS] --> W[Worktree o clon]
  W --> M[Change Intent]
  M --> L[Lease jerárquico]
  L --> C[CAS SHA-256]
  C --> Q[Quality Gate]
  Q --> R[Merge Queue]
  R --> G[Git update-ref CAS]
```

`acp workspace create --session ID --task ID --repo RUTA` crea rama y worktree únicos. Cuando hay principales OS diferentes, `auto` elige clon independiente. `acp changeset propose --impact JSON` declara recursos; `acp concurrency write` exige declaración, worktree validado, hash esperado y fencing token. Un mismatch preserva el contenido, registra conflicto y envía notificación ACP.

Los locks admiten READ, INTENT_WRITE, SHARED_WRITE, EXCLUSIVE_WRITE, INTEGRATION y MAINTENANCE. La matriz por defecto permite READ/READ, READ/INTENT_WRITE e INTENT_WRITE/INTENT_WRITE; el resto se rechaza. Los recursos `dir:src` y `file:src/x.py` se solapan. Un mutex OS serializa adquisiciones múltiples; no hay espera circular porque la adquisición no bloquea y el conjunto se procesa ordenado. El reloj local es autoridad solo para sesiones en el mismo host. Otros hosts son rechazados hasta disponer de servicio de tiempo confiable.

Python AST y JSON reciben comparación semántica de tres vías. Otros lenguajes producen UNKNOWN y bloquean el quality gate local. Esto no detecta todas las regresiones funcionales. La cola local solo ejecuta fast-forward sobre una rama no protegida y no abierta en otro worktree. Revalida OIDs y usa `git update-ref` con OID esperado. Ramas protegidas requieren PR y controles del servidor Git; no hay adaptador nativo GitHub/Azure/GitLab/Bitbucket verificado.

Los hooks `.githooks/` se instalan mediante `acp git install-hooks`. Bloquean commits fuera de un workspace ACP, en ramas protegidas, sin declaración o lease. Son cooperativos: `--no-verify`, Git externo o un escritor directo puede omitirlos. El servidor Git y CI deben imponer la política obligatoria.

Los checkpoints guardan patches binarios Git y archivos untracked pequeños en `ACP_HOME` privado. Rechazan patrones obvios de secretos y raíces legibles por grupo; ese filtro no sustituye una solución de secretos. La restauración exige hash válido, HEAD original y worktree limpio; `acp checkpoint restore` hace dry-run salvo `--apply`.
