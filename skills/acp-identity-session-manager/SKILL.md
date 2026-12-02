---
name: acp-identity-session-manager
description: Bind ACP sessions to authenticated OS principals and runtime instances.
---
# ACP Identity Session Manager
Use `acp whoami` and `acp identity validate`; create a session once with `acp session create --agent-type TYPE`. Persist its full ID in `ACP_SESSION_ID`, never regenerate it per CLI call. Use `acp session checkpoint`, `suspend`, `resume` and `terminate` for lifecycle changes. Full UUID entropy is required; abbreviated IDs are display only. Account sharing weakens isolation.
