"""Generate phase line ranges without parsing the full plan into agent context."""
import json
from pathlib import Path
import re

path = Path(__file__).with_name("plan.md")
lines = path.read_text().splitlines()
heads = [(i + 1, line[4:]) for i, line in enumerate(lines) if re.match(r"^### Fase \d+\.", line)]
index = [{"section": title, "path": "docs/acp/plan.md", "start_line": start,
          "end_line": heads[n + 1][0] - 1 if n + 1 < len(heads) else len(lines)}
         for n, (start, title) in enumerate(heads)]
path.with_name("plan-index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n")
