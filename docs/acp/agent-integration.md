# Integración de agentes

La fuente común es [AGENTS.md](../../AGENTS.md) y [agent-loop.md](agent-loop.md). Claude referencia `CLAUDE.md`; Copilot referencia `.github/copilot-instructions.md`; agentes personalizados usan el CLI. El adaptador declara tipo, sesión nativa opcional y capacidades, y ejecuta `acp session create` una vez, seguido de `acp session resume` cuando corresponda. El ID ACP estable se conserva fuera del contexto compactado, por ejemplo en el entorno de la terminal.

Claude Code documenta `SessionStart` y `SessionEnd` con JSON por stdin; `.claude/settings.json` y `bin/acp-claude-hook.py` usan esos eventos para vincular el ID nativo al ACP, conservarlo tras compactación y suspenderlo al cerrar. El hook pasó una prueba simulada de ciclo de vida, aún no una sesión real de Claude Code. Codex y Copilot usan el launcher explícito; no se verificó un hook de inicio equivalente en este entorno.

Fuentes de capacidad: [Codex y AGENTS.md](https://developers.openai.com/cookbook/examples/gpt-5/codex_prompting_guide), [Claude Code CLAUDE.md](https://code.claude.com/docs/en/how-claude-code-works), [hooks Claude Code](https://code.claude.com/docs/en/hooks), [instrucciones Copilot](https://docs.github.com/en/copilot/how-tos/copilot-in-your-ide/customize-copilot/configure-custom-instructions/add-repository-instructions-in-your-ide).
